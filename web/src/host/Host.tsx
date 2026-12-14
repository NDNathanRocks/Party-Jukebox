import { useEffect, useState } from "react";
import { ApiError, api, fmtTime, loadHostToken, saveHostToken } from "../shared/api";
import { Garland } from "../shared/Garland";
import { estPosition, useLive } from "../shared/live";
import type { PartyState, TrackLite, TvStatus } from "../shared/types";
import "./host.css";

export default function Host() {
  const [token, setToken] = useState<string | null>(() => loadHostToken());
  const live = useLive({ role: "host", token, enabled: !!token });
  const [msg, setMsg] = useState<{ text: string; bad?: boolean } | null>(null);

  useEffect(() => {
    if (!msg) return;
    const t = setTimeout(() => setMsg(null), 4000);
    return () => clearTimeout(t);
  }, [msg]);

  if (!token) return <Login onToken={setToken} />;
  const st = live.state;

  const call = async (path: string, body: unknown, ok?: string) => {
    try {
      const r = await api(path, { body, host: true });
      if (ok) setMsg({ text: ok });
      return r;
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        saveHostToken(null);
        setToken(null);
      }
      setMsg({ text: e instanceof ApiError ? e.message : "Failed", bad: true });
      return null;
    }
  };

  return (
    <div className="h-app">
      <Garland count={12} />
      <header className="h-head">
        <h1>Host controls</h1>
        <button className="h-link" onClick={() => { saveHostToken(null); setToken(null); }}>
          Lock
        </button>
      </header>
      {!st ? (
        <div className="h-card"><div className="spinner" /></div>
      ) : (
        <>
          <Status st={st} connected={live.connected} />
          <TvPanel st={st} call={call} />
          <Transport st={st} offset={live.offset} call={call} />
          <TvSettings st={st} call={call} />
          <Fallback st={st} call={call} />
          <QueueMod st={st} call={call} />
          <HostAdd call={call} />
          <Guests st={st} call={call} />
          <Rules st={st} call={call} />
          <Filler st={st} call={call} />
          <Announce st={st} call={call} />
        </>
      )}
      {msg && <div className={`h-toast${msg.bad ? " bad" : ""}`}>{msg.text}</div>}
    </div>
  );
}

type Call = (path: string, body: unknown, ok?: string) => Promise<any>;

function Login({ onToken }: { onToken: (t: string) => void }) {
  const [pin, setPin] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      const r = await api<{ token: string }>("/api/host/login", { body: { pin } });
      saveHostToken(r.token);
      onToken(r.token);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "Couldn't log in");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="h-login">
      <Garland count={10} />
      <form onSubmit={submit}>
        <h1>Host controls</h1>
        <input className="h-input" type="password" placeholder="Host PIN" value={pin} onChange={(e) => setPin(e.target.value)} autoFocus autoComplete="current-password" />
        {err && <p className="h-err">{err}</p>}
        <button className="btn" disabled={!pin || busy}>
          Unlock
        </button>
      </form>
    </div>
  );
}

function Dot({ on, label }: { on: boolean; label: string }) {
  return (
    <span className={`h-dot${on ? " on" : ""}`}>
      <i />
      {label}
    </span>
  );
}

function Status({ st, connected }: { st: PartyState; connected: boolean }) {
  const p = st.player;
  return (
    <section className="h-card h-status">
      <Dot on={connected} label="Server" />
      <Dot on={p.agent} label="PC agent" />
      <Dot on={p.player} label={`Player${p.player_kind ? ` (${p.player_kind})` : ""}`} />
      <span className="h-dim">{st.active_guests} active guests · {st.clients?.tv ?? 0} TV screen{st.clients?.tv === 1 ? "" : "s"}</span>
      {p.last_error && <p className="h-err small">{p.last_error}</p>}
      {!p.agent && <p className="h-warn">The agent on your PC isn't connected. Start it with start-agent.cmd.</p>}
      {p.agent && !p.player && <p className="h-warn">Pear isn't reachable. Open Pear and check the API Server plugin is on.</p>}
    </section>
  );
}

const VIDEO_TEXT: Record<TvStatus["video"], string> = {
  video: "Music video playing, in sync",
  starting: "Music video loading (or an ad is playing first)",
  no_video: "No music video found for this song: album art",
  unsynced: "Only a video with a different cut was found: album art, so lips never look out of sync",
  blocked: "YouTube won't let this video play on other sites: album art",
  gave_up: "Couldn't keep the video in sync: album art (try Re-sync)",
  off: "Video off (TV mode)",
  loading: "Getting video and lyrics…",
  idle: "Nothing playing",
};
const LYRICS_TEXT: Record<TvStatus["lyrics"], string> = {
  synced: "timed lyrics",
  plain: "lyrics without timing (they scroll slowly)",
  instrumental: "instrumental",
  none: "no lyrics found",
  loading: "lyrics loading",
  off: "lyrics off",
  idle: "",
};

/** What each TV is showing for the current song, and a button to pull it back in step. */
function TvPanel({ st, call }: { st: PartyState; call: Call }) {
  const tvs = st.tv_status ?? [];
  const count = st.clients?.tv ?? 0;
  const np = st.now_playing;
  return (
    <section className="h-card">
      <h2>What the TV is showing</h2>
      {count === 0 ? (
        <p className="h-warn">No TV is open. Open {location.origin}/tv on the TV.</p>
      ) : !tvs.length ? (
        <p className="h-dim">The TV hasn't reported yet (it may need a refresh to get the latest version).</p>
      ) : (
        <ul className="h-tv-list">
          {tvs.map((t, i) => {
            const stale = np && t.video_id !== np.video_id && t.video !== "idle";
            return (
              <li key={i} className={`h-tv ${t.video === "video" ? "ok" : ""}`}>
                {tvs.length > 1 && <b>Screen {i + 1}: </b>}
                {stale ? "Catching up to the new song…" : VIDEO_TEXT[t.video]}
                {!stale && LYRICS_TEXT[t.lyrics] && <span className="h-dim"> · {LYRICS_TEXT[t.lyrics]}</span>}
              </li>
            );
          })}
        </ul>
      )}
      <div className="h-row">
        <button className="btn ghost h-nowrap" disabled={count === 0} onClick={() => call("/api/host/tv", { action: "resync" }, "TV re-synced")}>
          Re-sync TV
        </button>
        <span className="h-dim">Lines the video and lyrics back up with the music, and retries a video it gave up on.</span>
      </div>
    </section>
  );
}

function Transport({ st, offset, call }: { st: PartyState; offset: number; call: Call }) {
  const np = st.now_playing;
  const [vol, setVol] = useState(70);
  const [, tick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => tick((x) => x + 1), 1000);
    return () => clearInterval(t);
  }, []);
  const paused = !np?.is_playing || st.player.host_paused;
  return (
    <section className="h-card">
      <h2>Now playing</h2>
      {np ? (
        <div className="h-np">
          <div className="art" style={{ backgroundImage: np.thumbnail ? `url(${np.thumbnail})` : undefined }} />
          <div>
            <b>{np.title}</b>
            <div className="h-dim">
              {np.artist} · {np.source === "guest" ? `added by ${np.added_by}` : np.source === "filler" ? "party playlist" : "played on the PC"}
            </div>
            <div className="h-dim">
              {fmtTime(Math.min(estPosition(np, offset), np.duration))} / {fmtTime(np.duration)} · skip votes {np.skip_votes}/{np.skip_needed}
            </div>
          </div>
        </div>
      ) : (
        <p className="h-dim">Nothing playing.</p>
      )}
      <div className="h-row">
        <button className="btn" onClick={() => call("/api/host/player", { action: paused ? "play" : "pause" })}>
          {paused ? "Play" : "Pause"}
        </button>
        <button className="btn ghost" onClick={() => call("/api/host/player", { action: "skip" }, "Skipped")}>
          Skip
        </button>
      </div>
      {st.player.host_paused && <p className="h-dim">Auto-advance is paused while you've paused the music.</p>}
      <label className="h-field">
        <span>Volume {vol}</span>
        <input
          type="range"
          min={0}
          max={100}
          value={vol}
          onChange={(e) => setVol(+e.target.value)}
          onPointerUp={() => call("/api/host/player", { action: "volume", value: vol })}
          onKeyUp={() => call("/api/host/player", { action: "volume", value: vol })}
        />
      </label>
    </section>
  );
}

const MODES = [
  ["video_lyrics", "Video + lyrics"],
  ["lyrics", "Lyrics only"],
  ["video", "Video only"],
  ["info", "Party info"],
] as const;

function TvSettings({ st, call }: { st: PartyState; call: Call }) {
  const set = (patch: object) => call("/api/host/rules", { patch });
  return (
    <section className="h-card">
      <h2>TV screen</h2>
      <div className="h-seg">
        {MODES.map(([k, label]) => (
          <button key={k} className={st.rules.tv_mode === k ? "on" : ""} onClick={() => set({ tv_mode: k })}>
            {label}
          </button>
        ))}
      </div>
      <div className="h-field-row">
        <span>Lyrics size</span>
        <div className="h-seg small">
          {(["s", "m", "l", "xl"] as const).map((k) => (
            <button key={k} className={st.rules.lyrics_size === k ? "on" : ""} onClick={() => set({ lyrics_size: k })}>
              {k.toUpperCase()}
            </button>
          ))}
        </div>
      </div>
      <SpeakerDelay value={st.rules.speaker_delay ?? 0} onChange={(v) => set({ speaker_delay: v })} />
      <SyncNudge label="Lyrics timing" value={st.rules.lyrics_offset ?? 0} onChange={(v) => set({ lyrics_offset: v })} />
      <SyncNudge label="Video timing" value={st.rules.video_offset ?? 0} onChange={(v) => set({ video_offset: v })} />
      <p className="h-hint">
        Start with Speaker delay: if both the lyrics and the video run ahead of the music you hear, press More until
        they line up (Bluetooth speakers and soundbars usually need 0.25–0.5 s). Then fine-tune either one on its own.
      </p>
    </section>
  );
}

function SpeakerDelay({ value, onChange }: { value: number; onChange: (v: number) => void }) {
  const step = (d: number) => onChange(Math.max(0, Math.min(3, Math.round((value + d) * 4) / 4)));
  return (
    <div className="h-field-row">
      <span>Speaker delay</span>
      <div className="h-seg small">
        <button onClick={() => step(-0.25)} disabled={value <= 0} aria-label="Speaker delay: less">Less</button>
        <button className="h-nudge-value" onClick={() => onChange(0)} title="Reset">
          {value === 0 ? "None" : `${value.toFixed(2)} s`}
        </button>
        <button onClick={() => step(0.25)} disabled={value >= 3} aria-label="Speaker delay: more">More</button>
      </div>
    </div>
  );
}

function SyncNudge({ label, value, onChange }: { label: string; value: number; onChange: (v: number) => void }) {
  const step = (d: number) => onChange(Math.max(-5, Math.min(5, Math.round((value + d) * 4) / 4)));
  const shown = value === 0 ? "In sync" : `${Math.abs(value).toFixed(2)} s ${value > 0 ? "later" : "earlier"}`;
  return (
    <div className="h-field-row">
      <span>{label}</span>
      <div className="h-seg small">
        <button onClick={() => step(-0.25)} aria-label={`${label}: earlier`}>Earlier</button>
        <button className="h-nudge-value" onClick={() => onChange(0)} title="Reset">{shown}</button>
        <button onClick={() => step(0.25)} aria-label={`${label}: later`}>Later</button>
      </div>
    </div>
  );
}

function Fallback({ st, call }: { st: PartyState; call: Call }) {
  const [url, setUrl] = useState(st.fallback_url ?? "");
  useEffect(() => setUrl(st.fallback_url ?? ""), [st.fallback_url]);
  const on = st.fallback.show;
  return (
    <section className={`h-card${on ? " h-alert" : ""}`}>
      <h2>Fallback plan</h2>
      <p className="h-dim">If the jukebox breaks, show a QR code for your collaborative YouTube Music playlist on the TV.</p>
      <input className="h-input" placeholder="Collaborative playlist link" value={url} onChange={(e) => setUrl(e.target.value)} />
      <button className={`btn ${on ? "ghost" : "danger"} h-wide`} onClick={() => call("/api/host/fallback", { url, show: !on }, on ? "Fallback hidden" : "Fallback on the TV")}>
        {on ? "Hide fallback QR" : "Show fallback QR on TV"}
      </button>
    </section>
  );
}

function QueueMod({ st, call }: { st: PartyState; call: Call }) {
  return (
    <section className="h-card">
      <h2>Queue ({st.queue.length})</h2>
      {!st.queue.length && <p className="h-dim">Empty. {st.filler_name ? `Playing "${st.filler_name}" as filler.` : ""}</p>}
      <ul className="h-list">
        {st.queue.map((q) => (
          <li key={q.id}>
            <div className="h-li-text">
              <b>{q.title}</b>
              <span className="h-dim">
                {q.artist} · {q.added_by ?? "filler"} · {q.score >= 0 ? `+${q.score}` : q.score}
                {q.pinned ? " · pinned" : ""}
                {q.locked ? " · next" : ""}
              </span>
            </div>
            {!q.locked && !q.filler && (
              <div className="h-li-actions">
                <button onClick={() => call("/api/host/queue", { action: "top", item_id: q.id })}>Top</button>
                <button className="bad" onClick={() => call("/api/host/queue", { action: "remove", item_id: q.id })}>
                  Remove
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function HostAdd({ call }: { call: Call }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<TrackLite[]>([]);
  const [busy, setBusy] = useState(false);
  const search = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!q.trim()) return;
    setBusy(true);
    try {
      const r = await api<any>(`/api/host/search?q=${encodeURIComponent(q)}`, { host: true });
      setRes(r.results ?? r.candidates ?? r.items ?? (r.track ? [r.track] : []));
    } catch (e) {
      setRes([]);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="h-card">
      <h2>Play a song next</h2>
      <form onSubmit={search} className="h-row">
        <input className="h-input" placeholder="Search or paste a link" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="btn ghost" disabled={busy}>
          Find
        </button>
      </form>
      <ul className="h-list">
        {res.slice(0, 8).map((t) => (
          <li key={t.ref}>
            <div className="h-li-text">
              <b>{t.title}</b>
              <span className="h-dim">{t.artist}</span>
            </div>
            <div className="h-li-actions">
              <button onClick={async () => { if (await call("/api/host/add", { ref: t.ref }, "Added to the top")) setRes([]); }}>Add to top</button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Guests({ st, call }: { st: PartyState; call: Call }) {
  const gs = (st.guests ?? []).filter((g) => g.id !== "host");
  return (
    <section className="h-card">
      <h2>Guests ({gs.length})</h2>
      <ul className="h-list">
        {gs.map((g) => (
          <li key={g.id}>
            <div className="h-li-text">
              <b>{g.name}</b>
              <span className="h-dim">
                {g.active ? "active" : "idle"} · {g.waiting} waiting{g.muted ? " · muted" : ""}{g.banned ? " · banned" : ""}
              </span>
            </div>
            <div className="h-li-actions">
              <button onClick={() => call("/api/host/guest", { action: g.muted ? "unmute" : "mute", guest_id: g.id })}>{g.muted ? "Unmute" : "Mute"}</button>
              <button className="bad" onClick={() => (g.banned || confirm(`Ban ${g.name}? Their songs will be removed.`)) && call("/api/host/guest", { action: g.banned ? "unban" : "ban", guest_id: g.id })}>
                {g.banned ? "Unban" : "Ban"}
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Rules({ st, call }: { st: PartyState; call: Call }) {
  const r = st.rules_full ?? {};
  const set = (patch: object) => call("/api/host/rules", { patch }, "Saved");
  const num = (key: string, label: string, scale = 1, suffix = "") => (
    <label className="h-field-row">
      <span>{label}</span>
      <input
        className="h-num"
        type="number"
        inputMode="numeric"
        defaultValue={Math.round(Number(r[key]) / scale)}
        key={String(r[key])}
        onBlur={(e) => {
          const v = Number(e.target.value) * scale;
          if (v !== Number(r[key])) set({ [key]: v });
        }}
      />
      {suffix && <span className="h-dim">{suffix}</span>}
    </label>
  );
  const toggle = (key: string, label: string) => (
    <label className="h-field-row">
      <span>{label}</span>
      <input type="checkbox" className="h-switch" checked={!!r[key]} onChange={(e) => set({ [key]: e.target.checked })} />
    </label>
  );
  return (
    <section className="h-card">
      <h2>Party rules</h2>
      {num("max_waiting_per_guest", "Songs waiting per person")}
      {num("max_song_seconds", "Max song length", 60, "min")}
      {num("recent_played_block_minutes", "Block repeats for", 1, "min")}
      {num("fairness_max_in_window", "Max songs per person in the top 5")}
      <label className="h-field-row">
        <span>Skip when more than</span>
        <input
          className="h-num"
          type="number"
          defaultValue={Math.round(Number(r.skip_threshold) * 100)}
          key={String(r.skip_threshold)}
          onBlur={(e) => set({ skip_threshold: Number(e.target.value) / 100 })}
        />
        <span className="h-dim">% vote</span>
      </label>
      {toggle("christmas_only", "Christmas only (banner)")}
      {toggle("allow_downvotes", "Allow downvotes")}
      {toggle("adds_paused", "Pause new requests")}
    </section>
  );
}

function Filler({ st, call }: { st: PartyState; call: Call }) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <section className="h-card">
      <h2>Filler playlist</h2>
      <p className="h-dim">
        Plays whenever the guest queue is empty. Now: {st.filler?.name ? `"${st.filler.name}" (${st.filler.count} songs ready)` : "none"}
      </p>
      <div className="h-row">
        <input className="h-input" placeholder="Spotify or YouTube playlist link" value={url} onChange={(e) => setUrl(e.target.value)} />
        <button
          className="btn ghost"
          disabled={!url || busy}
          onClick={async () => {
            setBusy(true);
            const r = await call("/api/host/filler", { url });
            if (r) setUrl("");
            setBusy(false);
          }}
        >
          {busy ? <span className="spinner" /> : "Use"}
        </button>
      </div>
    </section>
  );
}

function Announce({ st, call }: { st: PartyState; call: Call }) {
  const [text, setText] = useState(st.announcement);
  return (
    <section className="h-card">
      <h2>Announcement</h2>
      <p className="h-dim">Shown on the TV and on everyone's phone.</p>
      <div className="h-row">
        <input className="h-input" maxLength={140} placeholder="Dinner's ready! 🍽️" value={text} onChange={(e) => setText(e.target.value)} />
        <button className="btn ghost" onClick={() => call("/api/host/announce", { text }, text ? "Announced" : "Cleared")}>
          {text ? "Show" : "Clear"}
        </button>
      </div>
    </section>
  );
}
