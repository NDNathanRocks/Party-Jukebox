// Live party state over WebSocket, with automatic reconnect, clock sync and a
// polling fallback so a phone on a flaky signal never shows a dead page.
import { useEffect, useRef, useState } from "react";
import { api, wsUrl } from "./api";
import type { PartyEvent, PartyState, PosMsg, Media } from "./types";

export interface LiveOptions {
  role: "guest" | "tv" | "host";
  guestId?: string | null;
  token?: string | null;
  onEvent?: (e: PartyEvent) => void;
  onPos?: (p: PosMsg) => void;
  onMedia?: (m: Media) => void;
  /** any other message from the server (reactions, re-sync) */
  onMessage?: (m: any) => void;
  enabled?: boolean;
}

export interface Live {
  state: PartyState | null;
  connected: boolean;
  /** server clock offset in seconds: serverNow ~= Date.now()/1000 + offset */
  offset: number;
  refresh: () => void;
  /** send a message up the socket (dropped while it's down) */
  send: (m: unknown) => void;
}

export function serverNow(offset: number) {
  return Date.now() / 1000 + offset;
}

export function useLive(opts: LiveOptions): Live {
  const [state, setState] = useState<PartyState | null>(null);
  const [connected, setConnected] = useState(false);
  const [offset, setOffset] = useState(0);
  const cbs = useRef(opts);
  cbs.current = opts;
  const refreshRef = useRef<() => void>(() => {});
  const sendRef = useRef<(m: unknown) => void>(() => {});
  const { role, guestId, token, enabled = true } = opts;

  useEffect(() => {
    if (!enabled) return;
    let ws: WebSocket | null = null;
    let closed = false;
    let retry = 0;
    let pingTimer: number | undefined;
    let pollTimer: number | undefined;
    let reconnectTimer: number | undefined;
    let lastMsg = Date.now();
    const offsets: number[] = [];

    const poll = async () => {
      if (role !== "guest") return;
      try {
        const st = await api<PartyState>("/api/state");
        setState(st);
      } catch {
        /* keep last state */
      }
    };
    refreshRef.current = poll;
    sendRef.current = (m) => {
      if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(m));
    };

    const connect = () => {
      // Never leave an older socket alive (a phone or TV waking up can call this while one is still
      // connecting): two live sockets meant every event, like "Ana added …", showed up twice.
      if (ws) {
        const old = ws;
        old.onopen = old.onmessage = old.onclose = old.onerror = null;
        try {
          old.close();
        } catch {
          /* already closed */
        }
      }
      clearTimeout(reconnectTimer);
      const q = new URLSearchParams({ role });
      if (guestId) q.set("guest_id", guestId);
      if (token) q.set("token", token);
      ws = new WebSocket(wsUrl(`/ws?${q}`));
      ws.onopen = () => {
        retry = 0;
        setConnected(true);
        lastMsg = Date.now();
        sendPing();
      };
      ws.onmessage = (ev) => {
        lastMsg = Date.now();
        let m: any;
        try {
          m = JSON.parse(ev.data);
        } catch {
          return;
        }
        if (m.type === "state") setState(m.state);
        else if (m.type === "event") cbs.current.onEvent?.(m);
        else if (m.type === "pos") cbs.current.onPos?.(m);
        else if (m.type === "media") cbs.current.onMedia?.(m.media);
        else if (m.type !== "pong") cbs.current.onMessage?.(m);
        else if (m.type === "pong" && m.t) {
          const now = Date.now() / 1000;
          const rtt = now - m.t;
          offsets.push(m.server_time - (m.t + rtt / 2));
          if (offsets.length > 7) offsets.shift();
          const sorted = [...offsets].sort((a, b) => a - b);
          setOffset(sorted[Math.floor(sorted.length / 2)]);
        }
      };
      const me = ws;
      ws.onclose = (ev) => {
        if (ws !== me) return;
        setConnected(false);
        if (closed) return;
        if (ev.code === 4401) return; // auth problem: caller handles
        retry = Math.min(retry + 1, 6);
        reconnectTimer = window.setTimeout(connect, Math.min(1000 * 2 ** (retry - 1), 15000) + Math.random() * 500);
      };
      ws.onerror = () => me.close();
    };

    const sendPing = () => {
      if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "ping", t: Date.now() / 1000 }));
    };

    connect();
    pingTimer = window.setInterval(() => {
      sendPing();
      // a half-open socket on a phone can look alive; force a reconnect if silent
      if (ws?.readyState === WebSocket.OPEN && Date.now() - lastMsg > 45000) ws.close();
    }, 15000);
    // polling fallback while the socket is down (guests only)
    pollTimer = window.setInterval(() => {
      if (!ws || ws.readyState !== WebSocket.OPEN) poll();
    }, 5000);
    const onVis = () => {
      if (document.visibilityState === "visible") {
        if (!ws || ws.readyState === WebSocket.CLOSING || ws.readyState === WebSocket.CLOSED) {
          retry = 0;
          connect();
        }
        poll();
      }
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      closed = true;
      clearInterval(pingTimer);
      clearInterval(pollTimer);
      clearTimeout(reconnectTimer);
      document.removeEventListener("visibilitychange", onVis);
      ws?.close();
    };
  }, [role, guestId, token, enabled]);

  return { state, connected, offset, refresh: () => refreshRef.current(), send: (m) => sendRef.current(m) };
}

/** Estimated playback position (seconds) right now, from the last report. */
export function estPosition(
  p: { position: number; position_at: number; is_playing: boolean } | null | undefined,
  offset: number,
): number {
  if (!p) return 0;
  if (!p.is_playing) return p.position;
  return p.position + Math.max(0, serverNow(offset) - p.position_at);
}
