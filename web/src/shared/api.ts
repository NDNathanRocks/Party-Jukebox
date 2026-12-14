// Small fetch wrapper: guest identity header, timeouts, one retry on network failure,
// and friendly error messages straight from the server's rule engine.

const GUEST_KEY = "jukebox.guest";
const HOST_KEY = "jukebox.host";

export interface GuestIdentity {
  guest_id: string;
  name: string;
}

export function loadGuest(): GuestIdentity | null {
  try {
    const raw = localStorage.getItem(GUEST_KEY);
    return raw ? (JSON.parse(raw) as GuestIdentity) : null;
  } catch {
    return null;
  }
}

export function saveGuest(g: GuestIdentity | null) {
  if (g) localStorage.setItem(GUEST_KEY, JSON.stringify(g));
  else localStorage.removeItem(GUEST_KEY);
}

export function loadHostToken(): string | null {
  return localStorage.getItem(HOST_KEY);
}

export function saveHostToken(t: string | null) {
  if (t) localStorage.setItem(HOST_KEY, t);
  else localStorage.removeItem(HOST_KEY);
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
}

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
  const attempt = async (): Promise<Response> => {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeout);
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
    // Weak signal: one quiet retry, but only where repeating is harmless. A POST like "add" may have
    // reached the server even though the answer got lost, and sending it again would add it twice.
    if (method !== "GET" && !opts.retry) throw new ApiError(0, "network", "No connection. Check your signal and try again.");
    try {
      await new Promise((r) => setTimeout(r, 700));
      res = await attempt();
    } catch {
      throw new ApiError(0, "network", "No connection. Check your signal and try again.");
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

export function fmtTime(s: number): string {
  if (!isFinite(s) || s < 0) s = 0;
  const m = Math.floor(s / 60);
  const ss = Math.floor(s % 60);
  return `${m}:${ss.toString().padStart(2, "0")}`;
}

export function wsUrl(path: string): string {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.host}${path}`;
}
