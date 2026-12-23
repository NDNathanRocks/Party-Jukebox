// Small fetch wrapper: guest identity header, timeouts, one retry on network failure,
// and friendly error messages straight from the server's rule engine.

import { local } from "./store";

const GUEST_KEY = "jukebox.guest";
const HOST_KEY = "jukebox.host";

export interface GuestIdentity {
  guest_id: string;
  name: string;
}

export function loadGuest(): GuestIdentity | null {
  try {
    const g = JSON.parse(local.get(GUEST_KEY) ?? "null");
    return g && typeof g.guest_id === "string" && typeof g.name === "string" ? g : null;
  } catch {
    return null;
  }
}

export function saveGuest(g: GuestIdentity | null) {
  local.set(GUEST_KEY, g ? JSON.stringify(g) : null);
}

export function loadHostToken(): string | null {
  return local.get(HOST_KEY);
}

export function saveHostToken(t: string | null) {
  local.set(HOST_KEY, t);
}

export class ApiError extends Error {
  code: string;
  status: number;
  data: Record<string, unknown>;
  constructor(status: number, code: string, message: string, data: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.data = data;
  }
}

interface Opts {
  method?: string;
  body?: unknown;
  host?: boolean;
  timeout?: number;
  retry?: boolean;
  /** cancels the request: the caller has moved on */
  signal?: AbortSignal;
}

const OFFLINE = "No connection. Check your signal and try again.";
const SLOW = "That's taking longer than it should. Check the queue before you try again.";

export async function api<T = any>(path: string, opts: Opts = {}): Promise<T> {
  const { method = opts.body !== undefined ? "POST" : "GET", body, host = false, timeout = 15000 } = opts;
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const g = loadGuest();
  if (g) headers["X-Guest-Id"] = g.guest_id;
  if (host) {
    const t = loadHostToken();
    if (t) headers["Authorization"] = `Bearer ${t}`;
  }
  let timedOut = false;
  const attempt = async (): Promise<Response> => {
    const ctl = new AbortController();
    const timer = setTimeout(() => {
      timedOut = true;
      ctl.abort();
    }, timeout);
    opts.signal?.addEventListener("abort", () => ctl.abort(), { once: true });
    if (opts.signal?.aborted) ctl.abort();
    try {
      return await fetch(path, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: ctl.signal,
      });
    } finally {
      clearTimeout(timer);
    }
  };
  let res: Response;
  try {
    res = await attempt();
  } catch {
    if (opts.signal?.aborted) throw new ApiError(0, "cancelled", "");
    // Weak signal: one quiet retry, but only where repeating is harmless. A POST like "add" may have
    // reached the server even though the answer got lost, and sending it again would add it twice.
    if (method !== "GET" && !opts.retry) throw timedOut ? new ApiError(0, "slow", SLOW) : new ApiError(0, "network", OFFLINE);
    try {
      await new Promise((r) => setTimeout(r, 700));
      res = await attempt();
    } catch {
      throw new ApiError(0, opts.signal?.aborted ? "cancelled" : "network", OFFLINE);
    }
  }
  let data: any = null;
  try {
    data = await res.json();
  } catch {
    /* empty */
  }
  if (!res.ok) {
    const d = data?.detail ?? data ?? {};
    throw new ApiError(res.status, d.code ?? "error", d.message ?? "Something went wrong. Try again.", d);
  }
  return data as T;
}

export function wsUrl(path: string): string {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.host}${path}`;
}
