// Live party state over WebSocket, with automatic reconnect, clock sync and a
// polling fallback so a phone on a flaky signal never shows a dead page.
import { useCallback, useEffect, useRef, useState } from "react";
import { api, wsUrl } from "./api";
import { positionAt } from "./logic";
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
  /** the server refused our login (host only) */
  onRefused?: () => void;
  enabled?: boolean;
}

export interface Live {
  state: PartyState | null;
  connected: boolean;
  /** can't get through: time to say so on screen */
  struggling: boolean;
  /** server clock offset in seconds: serverNow ~= Date.now()/1000 + offset */
  offset: number;
  refresh: () => void;
  /** try again right now instead of waiting for the next automatic attempt */
  retry: () => void;
  /** send a message up the socket (dropped while it's down) */
  send: (m: unknown) => void;
}

export function serverNow(offset: number) {
  return Date.now() / 1000 + offset;
}

export function useLive(opts: LiveOptions): Live {
  const [state, setState] = useState<PartyState | null>(null);
  const [connected, setConnected] = useState(false);
  const [struggling, setStruggling] = useState(false);
  const [offset, setOffset] = useState(0);
  const cbs = useRef(opts);
  useEffect(() => {
    cbs.current = opts;
  });
  const refreshRef = useRef<() => void>(() => {});
  const retryRef = useRef<() => void>(() => {});
  const sendRef = useRef<(m: unknown) => void>(() => {});
  const { role, guestId, token, enabled = true } = opts;

  useEffect(() => {
    if (!enabled) return;
    let ws: WebSocket | null = null;
    let closed = false;
    let retry = 0;
    let reconnectTimer: number | undefined;
    let lastMsg = Date.now();
    let gotState = false;
    let pushes = 0;
    const offsets: number[] = [];

    // A server that has just restarted knows nothing until the party PC brings the backup, a second or so later.
    // Until then the party as we last saw it is truer than an empty one.
    const take = (st: PartyState) =>
      setState((was) => (st.restoring && was && (was.queue.length || was.now_playing) ? { ...was, me: st.me, player: st.player } : st));

    const poll = async () => {
      if (role !== "guest") return;
      try {
        const before = pushes;
        const st = await api<PartyState>("/api/state");
        if (closed || pushes !== before) return; // the socket was quicker, and knows more
        gotState = true;
        take(st);
        setStruggling(false);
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
      ws = new WebSocket(wsUrl(`/ws?role=${role}`));
      ws.onopen = () => {
        // who we are goes in the first message, not the address: addresses end up in server logs
        if (role !== "tv") ws?.send(JSON.stringify({ type: "auth", guest_id: guestId, token }));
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
        if (m.type === "state") {
          retry = 0;
          gotState = true;
          pushes++;
          setConnected(true);
          setStruggling(false);
          take(m.state);
        } else if (m.type === "event") cbs.current.onEvent?.(m);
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
        if (ev.code === 4401) {
          cbs.current.onRefused?.();
          return;
        }
        retry = Math.min(retry + 1, 6);
        if (retry > 1) setStruggling(true);
        reconnectTimer = window.setTimeout(connect, Math.min(1000 * 2 ** (retry - 1), 15000) + Math.random() * 500);
      };
      ws.onerror = () => me.close();
    };

    const sendPing = () => {
      if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "ping", t: Date.now() / 1000 }));
    };

    const connectNow = () => {
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
      retry = 0;
      connect();
    };
    retryRef.current = () => {
      connectNow();
      poll();
    };
    // The phone knows its signal is gone long before the socket notices.
    const lost = () => {
      setConnected(false);
      connect();
    };
    window.addEventListener("online", lost);
    window.addEventListener("offline", lost);
    const slow = window.setTimeout(() => !gotState && setStruggling(true), 8000);

    connect();
    const pingTimer = window.setInterval(() => {
      sendPing();
      // a half-open socket on a phone can look alive; force a reconnect if silent
      if (ws?.readyState === WebSocket.OPEN && Date.now() - lastMsg > 45000) lost();
    }, 15000);
    // polling fallback while the socket is down (guests only)
    const pollTimer = window.setInterval(() => {
      if (!ws || ws.readyState !== WebSocket.OPEN) poll();
    }, 5000);
    const onVis = () => {
      if (document.visibilityState === "visible") {
        connectNow();
        poll();
      }
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      closed = true;
      clearInterval(pingTimer);
      clearInterval(pollTimer);
      clearTimeout(reconnectTimer);
      clearTimeout(slow);
      window.removeEventListener("online", lost);
      window.removeEventListener("offline", lost);
      document.removeEventListener("visibilitychange", onVis);
      ws?.close();
    };
  }, [role, guestId, token, enabled]);

  return {
    state,
    connected,
    struggling,
    offset,
    refresh: useCallback(() => refreshRef.current(), []),
    retry: useCallback(() => retryRef.current(), []),
    send: useCallback((m: unknown) => sendRef.current(m), []),
  };
}

/** Estimated playback position (seconds) right now, from the last report. */
export function estPosition(p: Parameters<typeof positionAt>[0], offset: number): number {
  return positionAt(p, serverNow(offset));
}
