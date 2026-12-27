import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, api, loadHostToken, saveHostToken } from "../shared/api";
import { Lights } from "../shared/Lights";
import { useMedia, useTick } from "../shared/hooks";
import { IconMe, IconNote, IconPause, IconPlay, IconSkip, IconTv } from "../shared/icons";
import { estPosition, useLive } from "../shared/live";
import { fmtTime, plural } from "../shared/logic";
import { useFlip } from "../shared/motion";
import type { NowPlaying, PartyState, TrackLite, TvStatus } from "../shared/types";
import { Art, Spinner } from "../shared/ui";
import "./host.css";

/** `ok` is what to say when it worked; a function can look at the answer first. */
type Call = (path: string, body: unknown, ok?: string | ((r: any) => string | undefined)) => Promise<any>;
interface P {
  st: PartyState;
  call: Call;
}

export default function Host() {
  const [token, setToken] = useState<string | null>(() => loadHostToken());
  const [why, setWhy] = useState("");
  const out = useCallback((reason = "") => {
    saveHostToken(null);
    setToken(null);
    setWhy(reason);
  }, []);
  if (!token) return <Login onToken={setToken} why={why} />;
  return <Panel token={token} out={out} />;
}

const EXPIRED = "You've been signed out. Enter the PIN to get back in.";
type Tab = "music" | "tv" | "party";

function Panel({ token, out }: { token: string; out: (why?: string) => void }) {
  const live = useLive({
    role: "host",
    token,
    onRefused: () => out(EXPIRED),
    onEvent: (e) => {
      if (e.kind === "unavailable") setMsg({ text: `"${e.title}" can't be played here, so it was taken out`, bad: true });
      if (e.kind === "skipped") setMsg({ text: `The room voted to skip "${e.title}"` });
    },
  });
  const [msg, setMsg] = useState<{ text: string; bad?: boolean } | null>(null);
  const [tab, setTab] = useState<Tab>("music");
  const wide = useMedia("(min-width: 1000px)");
  useEffect(() => {
    if (!msg) return;
    const t = setTimeout(() => setMsg(null), msg.bad ? 6000 : 3500);
    return () => clearTimeout(t);
  }, [msg]);

  const call: Call = async (path, body, ok) => {
    try {
      const r = await api(path, { body, host: true, timeout: 45000 });
      const text = typeof ok === "function" ? ok(r) : ok;
      if (text) setMsg({ text });
      return r;
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) out(EXPIRED);
      else setMsg({ text: e instanceof ApiError ? e.message : "That didn't work. Try again.", bad: true });
      return null;
    }
  };

  const st = live.state;
  const show = (t: Tab, body: ReactNode) => (wide || tab === t) && <div className="h-col">{body}</div>;
  return (
    <div className="h-app">
      <Lights count={14} />
      <header className="h-head">
        <h1>Host controls</h1>
        <button className="h-link" onClick={() => out()}>
          Lock
        </button>
      </header>
      {!st ? (
        <Waiting struggling={live.struggling} retry={live.retry} />
      ) : (
        <>
          <Status st={st} connected={live.connected} />
          {!wide && (
            <nav className="h-tabs" aria-label="Sections">
              {(
                [
                  ["music", "Music", <IconNote key="i" />],
                  ["tv", "TV", <IconTv key="i" />],
                  ["party", "Party", <IconMe key="i" />],
                ] as const
              ).map(([k, label, icon]) => (
                <button key={k} className={tab === k ? "on" : ""} aria-current={tab === k ? "page" : undefined} onClick={() => setTab(k)}>
                  {icon}
                  {label}
                </button>
              ))}
            </nav>
          )}
          <main className="h-cols">
            {show(
              "music",
              <>
                <Transport st={st} offset={live.offset} call={call} />
                <HostAdd st={st} call={call} />
                <QueueMod st={st} call={call} />
              </>,
            )}
            {show(
              "tv",
              <>
                <JoinCode st={st} call={call} />
                <TvPanel st={st} call={call} />
                <Announce st={st} call={call} />
                <TvSettings st={st} call={call} />
                <Fallback st={st} call={call} />
              </>,
            )}
            {show(
              "party",
              <>
                <Guests st={st} call={call} />
                <Rules st={st} call={call} />
                <Filler st={st} call={call} />
              </>,
            )}
          </main>
        </>
      )}
      <div className="h-toasts" role="status">
        {msg && (
          <div key={msg.text} className={`h-toast${msg.bad ? " bad" : ""}`}>
            {msg.text}
          </div>
        )}
      </div>
    </div>
  );
}

function Waiting({ struggling, retry }: { struggling: boolean; retry: () => void }) {
  if (!struggling)
    return (
      <div className="h-cols" role="status">
        <span className="sr-only">Loading</span>
        {[320, 420, 360].map((h) => (
          <i key={h} className="strip-skeleton" style={{ height: h }} aria-hidden />
        ))}
      </div>
    );
  return (
    <div className="h-card h-center" role="alert">
      <h2>Can't reach the jukebox</h2>
      <p className="h-dim">It may be waking up, which can take a minute. We're still trying.</p>
      <button className="btn" onClick={retry}>
        Try now
      </button>
    </div>
  );
}

function Login({ onToken, why }: { onToken: (t: string) => void; why: string }) {
  const [pin, setPin] = useState("");
  const [err, setErr] = useState(why);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pin || busy) return input.current?.focus();
    setBusy(true);
    setErr("");
    try {
      const r = await api<{ token: string }>("/api/host/login", { body: { pin }, timeout: 60000 });
      saveHostToken(r.token);
      onToken(r.token);
    } catch (x) {
      setErr(x instanceof ApiError ? x.message : "Couldn't sign in. Try again.");
      setBusy(false);
      input.current?.select();
    }
  };
  return (
    <main className="h-login">
      <Lights count={12} />
      <form onSubmit={submit}>
        <h1>Host controls</h1>
        <label>
          <span>Host PIN</span>
          <input
            ref={input}
            className="field"
            type="password"
            value={pin}
            onChange={(e) => setPin(e.target.value)}
            autoFocus
            autoComplete="current-password"
            aria-invalid={!!err}
            aria-describedby="pin-err"
          />
        </label>
        <p id="pin-err" className="h-err" role="alert">
          {err}
        </p>
        <button className="btn" aria-busy={busy}>
          {busy && <Spinner />}
          Unlock
        </button>
      </form>
    </main>
  );
}

function Status({ st, connected }: { st: PartyState; connected: boolean }) {
  const p = st.player;
  const parts: [string, boolean][] = [
    ["Server", connected],
    ["Party PC", !!p.agent],
    ["Player", !!p.player],
  ];
  const tvs = st.clients?.tv ?? 0;
  return (
    <section className="h-status" aria-label="Status">
      <ul>
        {parts.map(([label, on]) => (
          <li key={label} className={on ? "on" : ""}>
            <i aria-hidden />
            {label}
            <span className="sr-only">{on ? " is connected" : " is not connected"}</span>
          </li>
        ))}
      </ul>
      <span className="h-dim">
        {plural(st.active_guests, "active guest")}, {tvs ? plural(tvs, "TV") : "no TV"}
      </span>
      {!connected && <p className="h-warn">Reconnecting. Buttons may not work until this is back.</p>}
      {connected && !p.agent && <p className="h-warn">The party PC isn't connected. Start it with start-agent.cmd.</p>}
      {p.agent && !p.player && <p className="h-warn">Pear isn't answering. Open Pear and check that its API Server plugin is on.</p>}
      {p.last_error && <p className="h-err">{p.last_error}</p>}
      {st.pin_is_published && (
        <p className="h-warn">
          Your host PIN is printed in this project's public code, so anyone can find it. Choose a new HOST_PIN on Render, under Environment.
        </p>
      )}
    </section>
  );
}

function Card({ title, children, alert }: { title: string; children: ReactNode; alert?: boolean }) {
  return (
    <section className={`h-card${alert ? " h-alert" : ""}`}>
      <h2>{title}</h2>
      {children}
    </section>
  );
}

/* ---------------------------------------------------------------- music */

/** Where the song is, and a way to move it: drag, or the arrow keys. */
function Seek({ np, offset, away, call }: { np: NowPlaying; offset: number; away: boolean; call: Call }) {
  useTick(1000);
  const [drag, setDrag] = useState<number | null>(null);
  const sent = useRef(false); // let go of: the slider stays put until the player is there too
  const pos = drag ?? Math.max(0, Math.min(estPosition(np, offset), np.duration));
  useEffect(() => {
    if (sent.current) setDrag(null);
    sent.current = false;
  }, [np.position_at]);
  const go = async () => {
    if (drag === null || sent.current) return;
    sent.current = true;
    if (await call("/api/host/player", { action: "seek", value: drag, video_id: np.video_id })) await new Promise((t) => setTimeout(t, 1500));
    if (sent.current) setDrag(null); // it didn't work, or nothing more was heard
    sent.current = false;
  };
  return (
    <div className="h-seek">
      <input
        type="range"
        aria-label="Place in the song"
        aria-valuetext={`${fmtTime(pos)} of ${fmtTime(np.duration)}`}
        min={0}
        max={np.duration}
        step={1}
        value={Math.floor(pos)}
        disabled={away}
        onChange={(e) => {
          sent.current = false;
          setDrag(+e.target.value);
        }}
        onPointerUp={go}
        onPointerCancel={() => setDrag(null)}
        onKeyUp={go}
        onBlur={go}
      />
      <output className={drag === null ? undefined : "moving"}>{fmtTime(pos)}</output>
      <span>{fmtTime(np.duration)}</span>
    </div>
  );
}

function Transport({ st, offset, call }: P & { offset: number }) {
  const np = st.now_playing;
  const [drag, setDrag] = useState<number | null>(null);
  const known = st.player.volume ?? null;
  const vol = drag ?? known ?? 70;
  const paused = !np?.is_playing || !!st.player.host_paused;
  const away = !st.player.agent || !st.player.player;
  const setVolume = async () => {
    if (drag === null) return;
    await call("/api/host/player", { action: "volume", value: drag });
    setDrag(null);
  };
  return (
    <Card title="Now playing">
      {np ? (
        <div className="h-np">
          <Art src={np.thumbnail} />
          <div>
            <b>{np.title}</b>
            <span className="h-dim">
              {np.artist} · {np.source === "guest" ? `${np.added_by}'s pick` : np.source === "filler" ? "party playlist" : "played on the PC"}
            </span>
            <span className="h-dim">
              {np.skip_votes} of {np.skip_needed} skip votes
            </span>
          </div>
        </div>
      ) : (
        <p className="h-dim">Nothing playing.</p>
      )}
      {np && np.duration > 0 && <Seek key={np.video_id} np={np} offset={offset} away={away} call={call} />}
      <div className="h-row h-even">
        <button className="btn" disabled={away} onClick={() => call("/api/host/player", { action: paused ? "play" : "pause" })}>
          {paused ? <IconPlay /> : <IconPause />}
          {paused ? "Play" : "Pause"}
        </button>
        <button className="btn ghost" disabled={away} onClick={() => call("/api/host/player", { action: "skip" }, "Skipped")}>
          <IconSkip />
          Skip
        </button>
      </div>
      {st.player.host_paused && <p className="h-dim">You paused the music, so the next song waits too.</p>}
      <label className={`h-volume${drag === null && known === null ? " unknown" : ""}`}>
        <span>Volume</span>
        <input
          type="range"
          min={0}
          max={100}
          value={vol}
          disabled={away}
          onChange={(e) => setDrag(+e.target.value)}
          onPointerUp={setVolume}
          onPointerCancel={() => setDrag(null)}
          onKeyUp={setVolume}
          onBlur={setVolume}
        />
        <output>{drag ?? known ?? ""}</output>
      </label>
    </Card>
  );
}

function HostAdd({ st, call }: P) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<TrackLite[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState("");
  const search = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!q.trim()) return;
    setBusy("search");
    setErr("");
    try {
      const r = await api<any>(`/api/host/search?q=${encodeURIComponent(q)}`, { host: true, timeout: 30000 });
      setRes(r.results ?? r.candidates ?? r.items ?? (r.track ? [r.track] : []));
    } catch (x) {
      setRes(null);
      setErr(x instanceof ApiError ? x.message : "The search didn't work. Try again.");
    } finally {
      setBusy(null);
    }
  };
  const add = async (ref?: string) => {
    if (!ref) return;
    setBusy(ref);
    const r = await call("/api/host/add", { ref }, (x) => (x.ok ? `"${x.title}" plays next` : undefined));
    setBusy(null);
    if (r?.kind === "choose") setRes(r.candidates);
    else if (r) {
      setRes(null);
      setQ("");
    }
  };
  const queued = new Set(st.queue.filter((x) => !x.filler).map((x) => `yt:${x.video_id}`));
  const row = (t: TrackLite) => {
    const label = queued.has(t.ref ?? "") ? "In queue" : "Play next";
    return (
      <li key={t.ref}>
        <Art src={t.thumbnail} />
        <Text title={t.title} sub={[t.artist, t.duration ? fmtTime(t.duration) : ""].filter(Boolean).join(" · ")} />
        <button className="h-act" disabled={!!busy || label === "In queue"} onClick={() => add(t.ref)} aria-label={`${label}: ${t.title}`}>
          {busy === t.ref ? <Spinner /> : label}
        </button>
      </li>
    );
  };
  return (
    <Card title="Play a song next">
      <form onSubmit={search} className="h-row">
        <input className="field" type="search" placeholder="Song, artist or link" aria-label="Search for a song, or paste a link" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="btn ghost" aria-busy={busy === "search"}>
          {busy === "search" ? <Spinner /> : "Find"}
        </button>
      </form>
      {err && (
        <p className="h-err" role="alert">
          {err}
        </p>
      )}
      {res && !res.length && <p className="h-dim">No songs found. Check the spelling, or add the artist's name.</p>}
      {!!res?.length && (
        <ul className="h-list">
          {res.slice(0, 8).map(row)}
        </ul>
      )}
      {!res && <HostIdeas playlist={st.filler?.name ?? ""} ready={!!st.filler?.count} row={row} />}
    </Card>
  );
}

/** Like the guests' suggestions: a few songs from the party playlist. */
function HostIdeas({ playlist, ready, row }: { playlist: string; ready: boolean; row: (t: TrackLite) => ReactNode }) {
  const [songs, setSongs] = useState<TrackLite[] | null>(null);
  const [round, setRound] = useState(0);
  useEffect(() => {
    const ctl = new AbortController();
    api<{ results: TrackLite[] }>("/api/host/ideas", { host: true, signal: ctl.signal })
      .then((d) => setSongs(d.results.slice(0, 4)))
      .catch(() => !ctl.signal.aborted && setSongs((s) => s ?? [])); // a nicety: there's still the search
    return () => ctl.abort();
  }, [round, playlist, ready]);
  if (songs && !songs.length) return null;
  return (
    <>
      <div className="h-ideas">
        <h3>Suggestions</h3>
        <button className="h-link" onClick={() => setRound((n) => n + 1)}>
          Show others
        </button>
      </div>
      {songs ? <ul className="h-list">{songs.map(row)}</ul> : <i className="strip-skeleton" aria-hidden />}
    </>
  );
}

function Text({ title, sub }: { title: string; sub: ReactNode }) {
  return (
    <div className="h-text">
      <b>{title}</b>
      <span className="h-dim">{sub}</span>
    </div>
  );
}

function QueueMod({ st, call }: P) {
  const list = useRef<HTMLUListElement>(null);
  useFlip(list, st.queue.map((q) => q.id).join());
  return (
    <Card title={st.queue.length ? `Queue (${st.queue.length})` : "Queue"}>
      {!st.queue.length && <p className="h-dim">No requests waiting. {st.filler_name ? `"${st.filler_name}" plays until there are.` : ""}</p>}
      <ul className="h-list" ref={list}>
        {st.queue.map((q) => (
          <li key={q.id} data-flip={q.id}>
            <Art src={q.thumbnail} />
            <Text
              title={q.title}
              sub={[q.added_by ?? "party playlist", q.locked ? "plays next" : q.filler ? "" : plural(q.score, "vote"), q.pinned && !q.locked ? "moved to top" : "", q.artist].filter(Boolean).join(" · ")}
            />
            {!q.locked && !q.filler && (
              <>
                <button className="h-act" onClick={() => call("/api/host/queue", { action: "top", item_id: q.id })} aria-label={`Move ${q.title} to the top`}>
                  Top
                </button>
                <Sure label="Remove" sure="Sure?" name={q.title} onSure={() => call("/api/host/queue", { action: "remove", item_id: q.id }, `Removed "${q.title}"`)} />
              </>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** A button for things that can't be undone: the first press asks, the second does it. */
function Sure({ label, sure, name, onSure }: { label: string; sure: string; name: string; onSure: () => void }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 4000);
    return () => clearTimeout(t);
  }, [armed]);
  return (
    <button
      className={`h-act bad${armed ? " armed" : ""}`}
      aria-label={armed ? `Yes, ${label.toLowerCase()} ${name}` : `${label} ${name}`}
      onClick={() => {
        if (armed) onSure();
        setArmed(!armed);
      }}
      onBlur={() => setArmed(false)}
    >
      {armed ? sure : label}
    </button>
  );
}

/* ------------------------------------------------------------------- tv */

const VIDEO_TEXT: Record<TvStatus["video"], string> = {
  video: "Music video playing, in sync",
  starting: "Music video loading (or an ad is playing first)",
  no_video: "Album art: no music video found for this song",
  unsynced: "Album art: the only video found is a different cut, and lips would look out of sync",
  blocked: "Album art: YouTube won't let this video play on other sites",
  gave_up: "Album art: the video wouldn't stay in sync (try Re-sync)",
  off: "Video off",
  loading: "Getting the video and lyrics",
  idle: "Nothing playing",
};
const LYRICS_TEXT: Record<TvStatus["lyrics"], string> = {
  synced: "Timed lyrics",
  plain: "Lyrics without timing (they scroll slowly)",
  instrumental: "Instrumental",
  none: "No lyrics found",
  loading: "Lyrics loading",
  off: "Lyrics off",
  idle: "",
};

/** Everyone is in: the code can go, and come back for whoever turns up late. */
function JoinCode({ st, call }: P) {
  const on = st.rules.show_join !== false;
  return (
    <Card title="Join code">
      <p className="h-dim">{on ? "The TV shows the QR code guests scan to join. Once everyone is in, you can hide it." : "Hidden on the TV. Guests who have joined can still add songs and vote."}</p>
      <button
        className="btn ghost h-wide"
        onClick={() => call("/api/host/rules", { patch: { show_join: !on } }, on ? "The join code is off the TV" : "The join code is on the TV")}
      >
        {on ? "Hide the join code" : "Show the join code"}
      </button>
    </Card>
  );
}

/** What each TV is showing for the current song, and a button to pull it back in step. */
function TvPanel({ st, call }: P) {
  const tvs = st.tv_status ?? [];
  const count = st.clients?.tv ?? 0;
  const np = st.now_playing;
  return (
    <Card title="On the TV now">
      {count === 0 ? (
        <p className="h-warn">No TV is open. On the TV, go to {location.host}/tv</p>
      ) : !tvs.length ? (
        <p className="h-dim">The TV hasn't reported yet. If it stays like this, refresh the TV page.</p>
      ) : (
        <ul className="h-tvs">
          {tvs.map((t, i) => {
            const stale = np && t.video_id !== np.video_id && t.video !== "idle";
            return (
              <li key={i}>
                {tvs.length > 1 && <b>Screen {i + 1}</b>}
                <span>{stale ? "Catching up to the new song" : VIDEO_TEXT[t.video]}</span>
                {!stale && LYRICS_TEXT[t.lyrics] && <span className="h-dim">{LYRICS_TEXT[t.lyrics]}</span>}
              </li>
            );
          })}
        </ul>
      )}
      <button className="btn ghost h-wide" disabled={count === 0} onClick={() => call("/api/host/tv", { action: "resync" }, "TV re-synced")}>
        Re-sync TV
      </button>
      <p className="h-dim">Lines the video and lyrics up with the music again, and retries a video it gave up on.</p>
    </Card>
  );
}

const MODES = [
  ["video_lyrics", "Video and lyrics"],
  ["lyrics", "Lyrics only"],
  ["video", "Video only"],
  ["info", "Party info"],
] as const;
const SIZES = [
  ["s", "Small"],
  ["m", "Medium"],
  ["l", "Large"],
  ["xl", "Huge"],
] as const;

function Choice<T extends string>({ label, options, value, onPick }: { label: string; options: readonly (readonly [T, string])[]; value: T; onPick: (v: T) => void }) {
  return (
    <div className="h-choice" role="group" aria-label={label}>
      {options.map(([k, text]) => (
        <button key={k} className={value === k ? "on" : ""} aria-pressed={value === k} onClick={() => onPick(k)}>
          {text}
        </button>
      ))}
    </div>
  );
}

function TvSettings({ st, call }: P) {
  const set = (patch: object) => call("/api/host/rules", { patch });
  const r = st.rules;
  return (
    <Card title="TV screen">
      <Choice label="What the TV shows" options={MODES} value={r.tv_mode} onPick={(tv_mode) => set({ tv_mode })} />
      <h3>Lyrics size</h3>
      <Choice label="Lyrics size" options={SIZES} value={r.lyrics_size} onPick={(lyrics_size) => set({ lyrics_size })} />
      <h3>Timing</h3>
      <p className="h-dim">
        If lyrics and video both run ahead of the music, raise the speaker delay until they line up. Bluetooth speakers usually need 0.25 to 0.5 s. Then
        fine-tune either one.
      </p>
      <Nudge label="Speaker delay" value={r.speaker_delay ?? 0} min={0} max={3} less="Less" more="More" text={(v) => (v ? `${v.toFixed(2)} s` : "None")} onChange={(v) => set({ speaker_delay: v })} />
      <Nudge label="Lyrics" value={r.lyrics_offset ?? 0} min={-5} max={5} less="Earlier" more="Later" text={shift} onChange={(v) => set({ lyrics_offset: v })} />
      <Nudge label="Video" value={r.video_offset ?? 0} min={-5} max={5} less="Earlier" more="Later" text={shift} onChange={(v) => set({ video_offset: v })} />
    </Card>
  );
}
const shift = (v: number) => (v === 0 ? "In step" : `${Math.abs(v).toFixed(2)} s ${v > 0 ? "later" : "earlier"}`);

interface NudgeProps {
  label: string;
  value: number;
  min: number;
  max: number;
  less: string;
  more: string;
  text: (v: number) => string;
  onChange: (v: number) => void;
}
function Nudge({ label, value, min, max, less, more, text, onChange }: NudgeProps) {
  // Quick taps add up: each counts from the last one, not from what the server has said so far.
  const [sent, setSent] = useState<number | null>(null);
  useEffect(() => {
    if (sent === null) return;
    const t = setTimeout(() => setSent(null), value === sent ? 0 : 3000);
    return () => clearTimeout(t);
  }, [sent, value]);
  const now = sent ?? value;
  const put = (v: number) => {
    setSent(v);
    onChange(v);
  };
  const step = (d: number) => put(Math.max(min, Math.min(max, Math.round((now + d) * 4) / 4)));
  return (
    <div className="h-nudge" role="group" aria-label={`${label} timing`}>
      <span>
        {label}
        <output>{text(now)}</output>
      </span>
      {now !== 0 && (
        <button className="h-link" onClick={() => put(0)} aria-label={`Reset ${label.toLowerCase()}`}>
          Reset
        </button>
      )}
      <button className="h-act" onClick={() => step(-0.25)} disabled={now <= min}>
        {less}
      </button>
      <button className="h-act" onClick={() => step(0.25)} disabled={now >= max}>
        {more}
      </button>
    </div>
  );
}

function Announce({ st, call }: P) {
  const [text, setText] = useState(st.announcement);
  const shown = st.announcement;
  return (
    <Card title="Announcement">
      <p className="h-dim">{shown ? `Showing now: "${shown}"` : "Shows on the TV and on everyone's phone until you take it down."}</p>
      <form
        className="h-row"
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim()) void call("/api/host/announce", { text }, "It's on the TV and everyone's phone");
        }}
      >
        <input className="field" maxLength={140} placeholder="Dinner's ready!" aria-label="Announcement" value={text} onChange={(e) => setText(e.target.value)} />
        <button className="btn ghost">Show</button>
      </form>
      {shown && (
        <button
          className="h-link"
          onClick={async () => {
            if (await call("/api/host/announce", { text: "" }, "Announcement taken down")) setText("");
          }}
        >
          Take it down
        </button>
      )}
    </Card>
  );
}

function Fallback({ st, call }: P) {
  const saved = st.fallback_url ?? "";
  const [url, setUrl] = useState(saved);
  const [seen, setSeen] = useState(saved);
  if (seen !== saved) {
    setSeen(saved);
    setUrl(saved);
  }
  const on = st.fallback.show;
  return (
    <Card title="Backup plan" alert={on}>
      <p className="h-dim">If the jukebox breaks, the TV can show a QR code for a shared YouTube Music playlist instead.</p>
      <input className="field" type="url" placeholder="Shared playlist link" aria-label="Shared playlist link" value={url} onChange={(e) => setUrl(e.target.value)} />
      <button
        className={`btn h-wide ${on ? "ghost" : "danger"}`}
        disabled={!on && !url.trim()}
        onClick={() => call("/api/host/fallback", { url, show: !on }, on ? "The TV is back to normal" : "The backup code is on the TV")}
      >
        {on ? "Hide the backup code" : "Show the backup code on the TV"}
      </button>
    </Card>
  );
}

/* ---------------------------------------------------------------- party */

function Guests({ st, call }: P) {
  // two Bens are told apart by when they joined
  const gs = (st.guests ?? []).filter((g) => g.id !== "host");
  const twice = (name: string) => gs.filter((g) => g.name === name).length > 1;
  const [all, setAll] = useState(false);
  const act = (action: string, id: string, ok: string) => call("/api/host/guest", { action, guest_id: id }, ok);
  return (
    <Card title={gs.length ? `Guests (${gs.length})` : "Guests"}>
      {!gs.length && <p className="h-dim">Nobody has joined yet. {st.rules.show_join !== false ? "Guests scan the code on the TV." : "The join code is hidden: show it under TV."}</p>}
      <ul className="h-list">
        {(all ? gs : gs.slice(0, 8)).map((g) => (
          <li key={g.id}>
            <Text title={g.name} sub={[g.banned ? "banned" : g.muted ? "muted" : g.active ? "active" : "idle", g.waiting ? plural(g.waiting, "song") + " waiting" : "", twice(g.name) ? `joined ${new Date(g.joined_at * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : ""].filter(Boolean).join(", ")} />
            {!g.banned && (
              <button className="h-act" onClick={() => act(g.muted ? "unmute" : "mute", g.id, g.muted ? `${g.name} can add songs again` : `${g.name} can't add songs for now`)} aria-label={`${g.muted ? "Unmute" : "Mute"} ${g.name}`}>
                {g.muted ? "Unmute" : "Mute"}
              </button>
            )}
            {g.banned ? (
              <button className="h-act" onClick={() => act("unban", g.id, `${g.name} is back in`)} aria-label={`Unban ${g.name}`}>
                Unban
              </button>
            ) : (
              <Sure label="Ban" sure="Sure?" name={g.name} onSure={() => act("ban", g.id, `${g.name} is out, and so are their songs`)} />
            )}
          </li>
        ))}
      </ul>
      {gs.length > 8 && (
        <button className="h-link" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${gs.length}`}
        </button>
      )}
    </Card>
  );
}

function Rules({ st, call }: P) {
  const r = st.rules_full ?? {};
  const set = (patch: object) => call("/api/host/rules", { patch }, "Saved");
  const num = (key: string, label: string, unit: string, scale: number, min: number, max: number) => (
    <label className="h-rule">
      <span>{label}</span>
      <input
        className="field"
        type="number"
        inputMode="numeric"
        min={min}
        max={max}
        defaultValue={Math.round(Number(r[key]) / scale)}
        key={String(r[key])}
        onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
        onBlur={(e) => {
          const was = Math.round(Number(r[key]) / scale);
          const v = Math.max(min, Math.min(max, Math.round(Number(e.target.value))));
          if (e.target.value.trim() === "" || !Number.isFinite(v)) e.target.value = String(was);
          else {
            e.target.value = String(v);
            if (v !== was) void set({ [key]: v * scale });
          }
        }}
      />
      <span className="h-dim">{unit}</span>
    </label>
  );
  const toggle = (key: string, label: string) => (
    <label className="h-rule">
      <span>{label}</span>
      <input type="checkbox" role="switch" className="h-switch" checked={!!r[key]} onChange={(e) => set({ [key]: e.target.checked })} />
    </label>
  );
  return (
    <Card title="Party rules">
      {toggle("adds_paused", "Pause new requests")}
      {toggle("allow_downvotes", "Allow votes down")}
      <label className="h-rule text">
        <span>Tonight's theme</span>
        <input
          className="field"
          maxLength={40}
          placeholder="None. Try: 80s and 90s"
          defaultValue={String(r.theme ?? "")}
          key={String(r.theme)}
          onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
          onBlur={(e) => {
            const v = e.target.value.trim();
            if (v !== (r.theme ?? "")) void set({ theme: v });
          }}
        />
      </label>
      {num("max_waiting_per_guest", "Songs waiting per person", "songs", 1, 1, 50)}
      {num("fairness_max_in_window", "Per person in the top 5", "songs", 1, 1, 20)}
      {num("max_song_seconds", "Longest song", "min", 60, 1, 60)}
      {num("recent_played_block_minutes", "No repeats within", "min", 1, 0, 1440)}
      {num("skip_threshold", "Skip a song at", "% votes", 0.01, 5, 100)}
    </Card>
  );
}

function Filler({ st, call }: P) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Card title="Party playlist">
      <p className="h-dim">
        Plays when nobody has a song waiting. {st.filler?.name ? `Now: "${st.filler.name}", ${plural(st.filler.count, "song")} ready.` : "None chosen yet."}
      </p>
      <form
        className="h-row"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!url.trim()) return;
          setBusy(true);
          if (await call("/api/host/filler", { url }, "Party playlist changed")) setUrl("");
          setBusy(false);
        }}
      >
        <input className="field" type="url" placeholder="Spotify or YouTube playlist link" aria-label="Playlist link" value={url} onChange={(e) => setUrl(e.target.value)} />
        <button className="btn ghost" aria-busy={busy}>
          {busy ? <Spinner /> : "Use"}
        </button>
      </form>
    </Card>
  );
}
