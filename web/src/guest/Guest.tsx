import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api, fmtTime, loadGuest, saveGuest, type GuestIdentity } from "../shared/api";
import { Garland } from "../shared/Garland";
import { estPosition, useLive } from "../shared/live";
import type { PartyState, QueueItem, RecentSong, TrackLite } from "../shared/types";
import "./guest.css";

type Tab = "queue" | "add" | "mine";

interface Notice {
  id: number;
  text: string;
  tone: "ok" | "warn";
}

export default function Guest() {
  const [me, setMe] = useState<GuestIdentity | null>(() => loadGuest());
  const live = useLive({ role: "guest", guestId: me?.guest_id, enabled: !!me });
  const [tab, setTab] = useState<Tab>(() => (sessionStorage.getItem("jukebox.shared") ? "add" : "queue"));
  const [notice, setNotice] = useState<Notice | null>(null);
  const [voteOverride, setVoteOverride] = useState<Record<string, number>>({});
  const noticeTimer = useRef<number>();

  const say = useCallback((text: string, tone: Notice["tone"] = "ok") => {
    setNotice({ id: Date.now(), text, tone });
    clearTimeout(noticeTimer.current);
    noticeTimer.current = window.setTimeout(() => setNotice(null), tone === "warn" ? 6000 : 3500);
  }, []);

  const handleErr = useCallback(
    (e: unknown) => {
      if (e instanceof ApiError) {
        if (e.code === "unknown_guest") {
          saveGuest(null);
          setMe(null);
          return;
        }
        say(e.message, "warn");
      } else say("Something went wrong. Try again.", "warn");
    },
    [say],
  );

  // server forgot us (e.g. fresh restart with no backup): ask for the name again
  useEffect(() => {
    if (live.state && me && live.state.me === null) {
      api("/api/join", { body: { name: me.name, guest_id: me.guest_id } })
        .then((g) => {
          saveGuest(g);
          setMe(g);
        })
        .catch(() => {
          saveGuest(null);
          setMe(null);
        });
    }
  }, [live.state, me]);

  // forget optimistic votes once the server state includes them
  useEffect(() => setVoteOverride({}), [live.state?.version]);

  // "Your song is up next" / "Your song is on now": a message and a buzz when that changes. People wander off
  // and miss their own pick. Nothing fires for what was already up next or playing when the page opened.
  const lastMine = useRef<{ next: string | null; now: string | null } | null>(null);
  useEffect(() => {
    const s = live.state;
    if (!s) return;
    const nextMine = s.queue.find((q) => q.locked && q.mine) ?? null;
    const np = s.now_playing?.mine ? s.now_playing : null;
    const cur = { next: nextMine?.id ?? null, now: np?.video_id ?? null };
    const prev = lastMine.current;
    lastMine.current = cur;
    if (!prev) return;
    const buzz = (text: string) => {
      say(text);
      try {
        navigator.vibrate?.([180, 90, 180]);
      } catch {
        /* not on this phone */
      }
    };
    if (np && cur.now !== prev.now) buzz(`Your song is on now: "${np.title}"`);
    else if (nextMine && cur.next !== prev.next) buzz(`Your song is up next: "${nextMine.title}"`);
  }, [live.state, say]);

  if (!me) return <Join onJoined={setMe} />;
  const st = live.state;

  const vote = async (item: QueueItem, value: number) => {
    const next = item.my_vote === value ? 0 : value;
    setVoteOverride((v) => ({ ...v, [item.id]: next }));
    try {
      await api("/api/vote", { body: { item_id: item.id, value: next }, retry: true }); // sets a value: safe to repeat
    } catch (e) {
      setVoteOverride((v) => {
        const c = { ...v };
        delete c[item.id];
        return c;
      });
      handleErr(e);
    }
  };

  const myCount = st?.me?.waiting ?? 0;

  return (
    <div className="g-app">
      <header className="g-top">
        <Garland count={14} />
        <NowPlayingCard st={st} offset={live.offset} onErr={handleErr} say={say} />
        {st?.now_playing && !st.me?.banned && <Reactions onErr={handleErr} />}
      </header>

      <Banners st={st} connected={live.connected} />

      <main className="g-main">
        {tab === "queue" && <QueueView st={st} overrides={voteOverride} onVote={vote} onAdd={() => setTab("add")} />}
        {tab === "add" && <AddView st={st} say={say} onErr={handleErr} onAdded={() => setTab("queue")} />}
        {tab === "mine" && <MineView st={st} offset={live.offset} onErr={handleErr} say={say} onAdd={() => setTab("add")} me={me} onRename={setMe} />}
      </main>

      {notice && (
        <div key={notice.id} className={`g-notice ${notice.tone}`} role="status">
          {notice.text}
        </div>
      )}

      <nav className="g-tabs" aria-label="Sections">
        <TabBtn on={tab === "queue"} onClick={() => setTab("queue")} label="Queue" badge={st?.queue.length || undefined} icon={<IconList />} />
        <TabBtn on={tab === "add"} onClick={() => setTab("add")} label="Add a song" icon={<IconPlus />} primary />
        <TabBtn
          on={tab === "mine"}
          onClick={() => setTab("mine")}
          label="My songs"
          badge={myCount ? `${myCount}/${st?.rules.max_waiting_per_guest ?? 5}` : undefined}
          icon={<IconMe />}
        />
      </nav>
    </div>
  );
}

/* ------------------------------------------------------------------ join */

function Join({ onJoined }: { onJoined: (g: GuestIdentity) => void }) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setErr("");
    try {
      const g = await api<GuestIdentity>("/api/join", { body: { name: name.trim() } });
      saveGuest(g);
      onJoined(g);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "Couldn't join. Try again.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="g-join">
      <Garland count={12} />
      <form onSubmit={submit} className="g-join-card">
        <h1>Pick the music tonight</h1>
        <p>Add songs from your phone and vote on what plays next. Your name shows next to the songs you add.</p>
        <label htmlFor="name" className="sr-only">
          Your name
        </label>
        <input
          id="name"
          className="g-input big"
          placeholder="Your name"
          autoComplete="given-name"
          maxLength={24}
          value={name}
          onChange={(e) => setName(e.target.value)}
          autoFocus
        />
        {err && <div className="g-err">{err}</div>}
        <button className="btn" disabled={busy || !name.trim()}>
          {busy ? <span className="spinner" /> : "Join the party"}
        </button>
      </form>
    </div>
  );
}

/* ----------------------------------------------------------- now playing */

function NowPlayingCard({ st, offset, onErr, say }: { st: PartyState | null; offset: number; onErr: (e: unknown) => void; say: (t: string, tone?: "ok" | "warn") => void }) {
  const np = st?.now_playing;
  const [, force] = useState(0);
  useEffect(() => {
    const t = setInterval(() => force((x) => x + 1), 1000);
    return () => clearInterval(t);
  }, []);
  const [busy, setBusy] = useState(false);
  if (!st) {
    return (
      <div className="g-np empty">
        <div className="spinner" />
      </div>
    );
  }
  if (!np) {
    return (
      <div className="g-np empty">
        <div>
          <div className="g-np-title">Nothing playing yet</div>
          <div className="g-np-sub">Add the first song and get things going.</div>
        </div>
      </div>
    );
  }
  const pos = Math.min(estPosition(np, offset), np.duration || 0);
  const pct = np.duration ? (pos / np.duration) * 100 : 0;
  const skip = async () => {
    setBusy(true);
    try {
      const r = await api<{ skipped: boolean; pending?: boolean; message?: string }>("/api/skip", {
        body: { on: !np.i_voted_skip, video_id: np.video_id },
      });
      if (r.skipped) say("Skipped. On to the next one!");
      else if (r.message) say(r.message, r.pending ? "ok" : "warn");
    } catch (e) {
      onErr(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="g-np">
      <div className="art g-np-art" style={{ backgroundImage: np.thumbnail ? `url(${np.thumbnail})` : undefined }} />
      <div className="g-np-text">
        <div className="g-np-title">{np.title}</div>
        <div className="g-np-sub">
          {np.artist}
          {np.added_by && <span className="g-by"> · added by {np.added_by}</span>}
        </div>
        <div className="g-progress" aria-hidden>
          <i style={{ width: `${pct}%` }} />
        </div>
      </div>
      <button className={`g-skip${np.i_voted_skip ? " on" : ""}`} onClick={skip} disabled={busy} aria-pressed={np.i_voted_skip}>
        <span>{np.i_voted_skip ? "Voted to skip" : "Skip?"}</span>
        <small>
          {np.skip_votes}/{np.skip_needed}
        </small>
      </button>
      <span className="sr-only">
        {fmtTime(pos)} of {fmtTime(np.duration)}
      </span>
    </div>
  );
}

const REACTIONS = ["🔥", "❤️", "🎉", "😂", "👏", "🎄"];

/** Emoji that float up on the TV. */
function Reactions({ onErr }: { onErr: (e: unknown) => void }) {
  const [last, setLast] = useState<{ e: string; id: number } | null>(null);
  const send = async (emoji: string) => {
    setLast({ e: emoji, id: Date.now() });
    try {
      await api("/api/react", { body: { emoji } });
    } catch (e) {
      onErr(e);
    }
  };
  return (
    <div className="g-react" role="group" aria-label="Send a reaction to the TV">
      {REACTIONS.map((e) => (
        <button key={e} className="g-react-btn" onClick={() => send(e)} aria-label={`Send ${e} to the TV`}>
          {e}
          {last?.e === e && (
            <span key={last.id} className="g-react-pop" aria-hidden>
              {e}
            </span>
          )}
        </button>
      ))}
    </div>
  );
}

/** Minutes until queue entry `idx` starts: what's left of this song plus everything ahead of it. */
function etaMinutes(st: PartyState, idx: number, offset: number): number {
  const np = st.now_playing;
  let secs = np ? Math.max(0, (np.duration || 0) - estPosition(np, offset)) : 0;
  for (let i = 0; i < idx; i++) secs += st.queue[i]?.duration || 0;
  return secs / 60;
}

function etaLabel(min: number): string {
  if (min < 1) return "plays in under a minute";
  return `plays in about ${Math.round(min)} min`;
}

/* --------------------------------------------------------------- banners */

function Banners({ st, connected }: { st: PartyState | null; connected: boolean }) {
  if (!st) return null;
  const items: { key: string; text: string; tone?: string }[] = [];
  if (st.me?.banned) items.push({ key: "ban", text: "The host has removed you from the jukebox.", tone: "warn" });
  if (st.announcement) items.push({ key: "ann", text: st.announcement });
  if (st.rules.christmas_only) items.push({ key: "xmas", text: "The host asked for Christmas songs tonight 🎄" });
  if (st.rules.adds_paused) items.push({ key: "paused", text: "Requests are paused for a moment. You can still vote." });
  if (st.me?.muted) items.push({ key: "muted", text: "The host has paused your requests. You can still vote." });
  if (!st.player.online) items.push({ key: "player", text: "The music player is reconnecting. Your songs are safe.", tone: "warn" });
  if (!connected) items.push({ key: "conn", text: "Reconnecting…", tone: "quiet" });
  if (!items.length) return null;
  return (
    <div className="g-banners">
      {items.map((b) => (
        <div key={b.key} className={`g-banner ${b.tone ?? ""}`}>
          {b.text}
        </div>
      ))}
    </div>
  );
}

/* ----------------------------------------------------------------- queue */

function QueueView({
  st,
  overrides,
  onVote,
  onAdd,
}: {
  st: PartyState | null;
  overrides: Record<string, number>;
  onVote: (q: QueueItem, v: number) => void;
  onAdd: () => void;
}) {
  if (!st) return <div className="g-loading"><div className="spinner" /></div>;
  if (!st.queue.length)
    return (
      <>
        <div className="g-empty">
          <h2>The queue is empty</h2>
          <p>{st.filler_name ? `"${st.filler_name}" keeps playing until someone adds a song.` : "Be the first to add a song."}</p>
          <button className="btn" onClick={onAdd}>
            Add a song
          </button>
        </div>
        <RecentList recent={st.recent} />
      </>
    );
  return (
    <>
    <ol className="g-list" aria-label="Up next">
      {st.queue.map((q, i) => {
        const my = overrides[q.id] ?? q.my_vote ?? 0;
        const score = q.score - (q.my_vote ?? 0) + my;
        return (
          <li key={q.id} className={`g-row${q.mine ? " mine" : ""}${q.locked ? " locked" : ""}`}>
            <span className="g-pos" aria-hidden>
              {q.locked ? "▶" : i + 1}
            </span>
            <div className="art g-thumb" style={{ backgroundImage: q.thumbnail ? `url(${q.thumbnail})` : undefined }} />
            <div className="g-row-text">
              <div className="g-row-title">{q.title}</div>
              <div className="g-row-sub">
                {q.artist}
                {q.added_by ? ` · ${q.mine ? "you" : q.added_by}` : q.filler ? " · party playlist" : ""}
              </div>
              {q.locked && <div className="g-tag">Up next</div>}
            </div>
            {!q.locked && !q.filler ? (
              <div className="g-votes" role="group" aria-label={`Vote on ${q.title}`}>
                <button className={`g-vote up${my === 1 ? " on" : ""}`} onClick={() => onVote(q, 1)} aria-pressed={my === 1} aria-label="Vote up">
                  <IconUp />
                </button>
                <span className="g-score" aria-label={`${score} votes`}>
                  {score > 0 ? `+${score}` : score}
                </span>
                {st.rules.allow_downvotes && (
                  <button className={`g-vote down${my === -1 ? " on" : ""}`} onClick={() => onVote(q, -1)} aria-pressed={my === -1} aria-label="Vote down">
                    <IconUp />
                  </button>
                )}
              </div>
            ) : (
              <span className="g-dur">{fmtTime(q.duration)}</span>
            )}
          </li>
        );
      })}
    </ol>
    <RecentList recent={st.recent} />
    </>
  );
}

/** The last few songs, newest first: answers "what was that song?" and explains "played recently". */
function RecentList({ recent }: { recent?: RecentSong[] }) {
  if (!recent?.length) return null;
  const ago = (t: number) => {
    const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60));
    return m < 1 ? "just now" : `${m} min ago`;
  };
  return (
    <details className="g-recent">
      <summary>Just played</summary>
      <ul className="g-list">
        {recent.map((r, i) => (
          <li key={`${r.video_id}-${r.played_at}-${i}`} className="g-row quiet">
            <div className="art g-thumb" style={{ backgroundImage: r.thumbnail ? `url(${r.thumbnail})` : undefined }} />
            <div className="g-row-text">
              <div className="g-row-title">{r.title}</div>
              <div className="g-row-sub">
                {r.artist}
                {r.added_by ? ` · ${r.added_by}` : r.source === "filler" ? " · party playlist" : ""} · {ago(r.played_at)}
              </div>
            </div>
          </li>
        ))}
      </ul>
    </details>
  );
}

/* ------------------------------------------------------------------- add */

type AddResult =
  | { kind: "results"; results: TrackLite[] }
  | { kind: "track"; track: TrackLite; video_hint?: string | null }
  | { kind: "choose"; source: { title: string; artist: string }; candidates: TrackLite[] }
  | { kind: "playlist"; name: string; items: TrackLite[] };

const LINK_RE = /(https?:\/\/\S+|spotify:(track|playlist|album):\w+)/i;

function AddView({ st, say, onErr, onAdded }: { st: PartyState | null; say: (t: string) => void; onErr: (e: unknown) => void; onAdded: () => void }) {
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<AddResult | null>(null);
  const [adding, setAdding] = useState<string | null>(null);
  const [clip, setClip] = useState<string | null>(null);
  const seq = useRef(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const left = Math.max(0, (st?.rules.max_waiting_per_guest ?? 5) - (st?.me?.waiting ?? 0));

  const run = useCallback(
    async (text: string) => {
      const t = text.trim();
      if (!t) {
        setRes(null);
        return;
      }
      const my = ++seq.current;
      setBusy(true);
      try {
        let r: AddResult;
        if (LINK_RE.test(t)) {
          const d = await api<any>("/api/resolve", { body: { text: t } });
          r = d.kind === "none" ? { kind: "results", results: [] } : d;
        } else {
          const d = await api<{ results: TrackLite[] }>(`/api/search?q=${encodeURIComponent(t)}`);
          r = { kind: "results", results: d.results };
        }
        if (my === seq.current) setRes(r);
      } catch (e) {
        if (my === seq.current) onErr(e);
      } finally {
        if (my === seq.current) setBusy(false);
      }
    },
    [onErr],
  );

  // shared from another app (Android share target)
  useEffect(() => {
    const shared = sessionStorage.getItem("jukebox.shared");
    if (shared) {
      sessionStorage.removeItem("jukebox.shared");
      setQ(shared);
      run(shared);
    }
  }, [run]);

  // If clipboard access is already granted (Android), offer a copied link without a tap.
  useEffect(() => {
    let alive = true;
    const check = async () => {
      try {
        const perm = await (navigator.permissions as any)?.query({ name: "clipboard-read" });
        if (perm?.state !== "granted") return;
        const text = await navigator.clipboard.readText();
        if (alive && LINK_RE.test(text) && !text.includes(location.host)) setClip(text.match(LINK_RE)![0]);
      } catch {
        /* not available: the Paste button covers it */
      }
    };
    check();
    window.addEventListener("focus", check);
    return () => {
      alive = false;
      window.removeEventListener("focus", check);
    };
  }, []);

  // debounce typing; links resolve immediately
  useEffect(() => {
    if (LINK_RE.test(q)) return;
    const t = setTimeout(() => run(q), 450);
    return () => clearTimeout(t);
  }, [q, run]);

  const paste = async () => {
    try {
      const text = await navigator.clipboard.readText(); // iOS shows its "Paste" bubble here
      if (!text) {
        say("Your clipboard is empty. Copy a song link first.");
        return;
      }
      setQ(text);
      run(text);
    } catch {
      inputRef.current?.focus();
      say("Long-press the box and choose Paste.");
    }
  };

  const add = async (t: TrackLite, hint?: string | null) => {
    if (!t.ref) return;
    setAdding(t.ref);
    try {
      const r = await api<any>("/api/add", { body: { ref: t.ref, video_hint: hint ?? null } });
      if (r.kind === "choose") {
        setRes(r);
        return;
      }
      say(`Added "${r.title}". Tell your friends to vote!`);
      setQ("");
      setRes(null);
      onAdded();
    } catch (e) {
      onErr(e);
    } finally {
      setAdding(null);
    }
  };

  return (
    <div className="g-add">
      <div className="g-searchbar">
        <input
          ref={inputRef}
          className="g-input"
          type="search"
          inputMode="search"
          enterKeyHint="search"
          placeholder="Search, or paste a Spotify or YouTube link"
          value={q}
          maxLength={500}
          onChange={(e) => {
            setQ(e.target.value);
            if (LINK_RE.test(e.target.value)) run(e.target.value);
          }}
          onKeyDown={(e) => e.key === "Enter" && run(q)}
          aria-label="Search songs or paste a link"
        />
        {q ? (
          <button className="g-clear" onClick={() => { setQ(""); setRes(null); }} aria-label="Clear">
            ×
          </button>
        ) : (
          <button className="btn ghost g-paste" onClick={paste}>
            Paste link
          </button>
        )}
      </div>
      {clip && !q && (
        <button className="g-clip" onClick={() => { setQ(clip); run(clip); setClip(null); }}>
          <span>Use the link you copied?</span>
          <small>{clip.replace(/^https?:\/\//, "").slice(0, 46)}</small>
        </button>
      )}
      <div className="g-left">
        {left > 0 ? `You can add ${left} more song${left === 1 ? "" : "s"}.` : "You've hit your limit. Once one of yours plays, add another."}
        {st && ` Songs up to ${st.rules.max_song_minutes} min.`}
      </div>

      {busy && !res && <div className="g-loading"><div className="spinner" /></div>}

      {!res && !busy && !q && <AddHelp />}

      {res?.kind === "results" &&
        (res.results.length ? (
          <ul className="g-list">
            {res.results.map((t) => (
              <ResultRow key={t.ref} t={t} adding={adding === t.ref} onAdd={() => add(t)} />
            ))}
          </ul>
        ) : (
          !busy && <div className="g-empty small">No songs found. Try the artist's name too.</div>
        ))}

      {res?.kind === "track" && (
        <ul className="g-list">
          <ResultRow t={res.track} adding={adding === res.track.ref} onAdd={() => add(res.track, res.video_hint)} highlight />
        </ul>
      )}

      {res?.kind === "choose" && (
        <div>
          <h3 className="g-h3">Which one is "{res.source.title}"?</h3>
          <p className="g-hint">We couldn't be sure, so pick the right version.</p>
          <ul className="g-list">
            {res.candidates.map((t) => (
              <ResultRow key={t.ref} t={t} adding={adding === t.ref} onAdd={() => add(t)} />
            ))}
          </ul>
        </div>
      )}

      {res?.kind === "playlist" && <PlaylistPicker pl={res} left={left} say={say} onErr={onErr} onDone={() => { setQ(""); setRes(null); onAdded(); }} />}
    </div>
  );
}

function AddHelp() {
  return (
    <div className="g-help">
      <h3>Three ways to add music</h3>
      <ul>
        <li>
          <b>Search</b> for a song or artist above.
        </li>
        <li>
          <b>Paste a link.</b> In Spotify or YouTube, tap Share, then Copy link, then come back and tap Paste link.
        </li>
        <li>
          <b>Share a playlist link</b> and pick songs from it.
        </li>
      </ul>
      <p className="g-hint">On Android, add this page to your home screen and you can share straight from the Spotify or YouTube app.</p>
    </div>
  );
}

function statusLabel(t: TrackLite): string | null {
  if (t.too_long) return "Too long";
  if (t.status === "queued") return "In the queue";
  if (t.status === "playing") return "Playing now";
  if (t.status === "played") return "Played recently";
  return null;
}

function ResultRow({ t, adding, onAdd, highlight }: { t: TrackLite; adding: boolean; onAdd: () => void; highlight?: boolean }) {
  const label = statusLabel(t);
  return (
    <li className={`g-row${highlight ? " highlight" : ""}`}>
      <div className="art g-thumb" style={{ backgroundImage: t.thumbnail ? `url(${t.thumbnail})` : undefined }} />
      <div className="g-row-text">
        <div className="g-row-title">{t.title}</div>
        <div className="g-row-sub">
          {t.artist}
          {t.duration ? ` · ${fmtTime(t.duration)}` : ""}
        </div>
      </div>
      {label ? (
        <span className="g-status">{label}</span>
      ) : (
        <button className="g-addbtn" onClick={onAdd} disabled={adding} aria-label={`Add ${t.title}`}>
          {adding ? <span className="spinner" /> : <IconPlus />}
        </button>
      )}
    </li>
  );
}

function PlaylistPicker({
  pl,
  left,
  say,
  onErr,
  onDone,
}: {
  pl: { name: string; items: TrackLite[] };
  left: number;
  say: (t: string, tone?: "ok" | "warn") => void;
  onErr: (e: unknown) => void;
  onDone: () => void;
}) {
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("");
  const items = useMemo(() => {
    const f = filter.toLowerCase();
    return pl.items.filter((t) => !f || `${t.title} ${t.artist}`.toLowerCase().includes(f));
  }, [pl.items, filter]);
  const toggle = (ref: string) =>
    setPicked((p) => (p.includes(ref) ? p.filter((x) => x !== ref) : p.length < left ? [...p, ref] : p));
  const submit = async () => {
    setBusy(true);
    try {
      const r = await api<{ results: { ok?: boolean; message?: string; title?: string; kind?: string }[] }>("/api/add_many", { body: { refs: picked } });
      const ok = r.results.filter((x) => x.ok).length;
      const choose = r.results.filter((x) => x.kind === "choose").length;
      const failed = r.results.filter((x) => !x.ok && x.kind !== "choose");
      if (ok) say(`Added ${ok} song${ok === 1 ? "" : "s"}.`);
      if (failed.length) say(failed[0].message ?? "Some songs couldn't be added.", "warn");
      else if (choose) say(`${choose} song${choose === 1 ? "" : "s"} need a closer look. Search for ${choose === 1 ? "it" : "them"} by name.`, "warn");
      if (ok) onDone();
    } catch (e) {
      onErr(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="g-pl">
      <h3 className="g-h3">{pl.name}</h3>
      <p className="g-hint">
        Pick up to {left} song{left === 1 ? "" : "s"} to add. {pl.items.length} in this playlist.
      </p>
      {pl.items.length > 12 && (
        <input className="g-input small" placeholder="Filter this playlist" value={filter} onChange={(e) => setFilter(e.target.value)} />
      )}
      <ul className="g-list">
        {items.map((t) => {
          const on = !!t.ref && picked.includes(t.ref);
          const label = statusLabel(t);
          const disabled = !!label || (!on && picked.length >= left);
          return (
            <li key={t.ref} className={`g-row pick${on ? " on" : ""}${disabled && !on ? " dim" : ""}`}>
              <button className="g-pick" onClick={() => t.ref && !label && toggle(t.ref)} disabled={disabled && !on} aria-pressed={on}>
                <span className="g-check" aria-hidden>{on ? "✓" : ""}</span>
                <div className="g-row-text">
                  <div className="g-row-title">{t.title}</div>
                  <div className="g-row-sub">{t.artist}</div>
                </div>
                {label && <span className="g-status">{label}</span>}
              </button>
            </li>
          );
        })}
      </ul>
      <div className="g-sticky">
        <button className="btn" disabled={!picked.length || busy} onClick={submit}>
          {busy ? <span className="spinner" /> : picked.length ? `Add ${picked.length} song${picked.length === 1 ? "" : "s"}` : "Pick songs to add"}
        </button>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ mine */

function MineView({
  st,
  offset,
  onErr,
  say,
  onAdd,
  me,
  onRename,
}: {
  st: PartyState | null;
  offset: number;
  onErr: (e: unknown) => void;
  say: (t: string) => void;
  onAdd: () => void;
  me: GuestIdentity;
  onRename: (g: GuestIdentity) => void;
}) {
  const mine = st?.queue.filter((q) => q.mine) ?? [];
  const [busy, setBusy] = useState<string | null>(null);
  const [, tick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => tick((x) => x + 1), 15000); // keep the "plays in" times fresh
    return () => clearInterval(t);
  }, []);
  const remove = async (q: QueueItem) => {
    setBusy(q.id);
    try {
      await api("/api/remove", { body: { item_id: q.id } });
      say(`Removed "${q.title}".`);
    } catch (e) {
      onErr(e);
    } finally {
      setBusy(null);
    }
  };
  const rename = async () => {
    const name = prompt("Change your name", me.name);
    if (!name?.trim()) return;
    try {
      const g = await api<GuestIdentity>("/api/join", { body: { name: name.trim(), guest_id: me.guest_id } });
      saveGuest(g);
      onRename(g);
    } catch (e) {
      onErr(e);
    }
  };
  return (
    <div>
      <div className="g-me">
        <span>
          You're <b>{me.name}</b>
        </span>
        <button className="g-link" onClick={rename}>
          Change name
        </button>
      </div>
      {!mine.length ? (
        <div className="g-empty">
          <h2>No songs waiting</h2>
          <p>Songs you add show up here until they play.</p>
          <button className="btn" onClick={onAdd}>
            Add a song
          </button>
        </div>
      ) : (
        <>
        <p className="g-hint">Times are a guess: votes can move songs up or down.</p>
        <ul className="g-list">
          {mine.map((q) => {
            const pos = st!.queue.indexOf(q) + 1;
            return (
              <li key={q.id} className="g-row">
                <div className="art g-thumb" style={{ backgroundImage: q.thumbnail ? `url(${q.thumbnail})` : undefined }} />
                <div className="g-row-text">
                  <div className="g-row-title">{q.title}</div>
                  <div className="g-row-eta">{etaLabel(etaMinutes(st!, pos - 1, offset)).replace(/^p/, "P")}</div>
                  <div className="g-row-sub">
                    {q.locked ? "Playing next" : `Number ${pos} in the queue`}
                    {!q.locked && ` · ${q.score >= 0 ? `+${q.score}` : q.score} votes`}
                  </div>
                </div>
                {!q.locked && (
                  <button className="g-link danger" onClick={() => remove(q)} disabled={busy === q.id}>
                    Remove
                  </button>
                )}
              </li>
            );
          })}
        </ul>
        </>
      )}
    </div>
  );
}

/* ----------------------------------------------------------------- icons */

function TabBtn({ on, onClick, label, icon, badge, primary }: { on: boolean; onClick: () => void; label: string; icon: React.ReactNode; badge?: string | number; primary?: boolean }) {
  return (
    <button className={`g-tab${on ? " on" : ""}${primary ? " primary" : ""}`} onClick={onClick} aria-current={on ? "page" : undefined}>
      <span className="g-tab-icon">
        {icon}
        {badge !== undefined && <b className="g-badge">{badge}</b>}
      </span>
      <span>{label}</span>
    </button>
  );
}

const IconUp = () => (
  <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden>
    <path d="M12 5l7 9h-4.5v5h-5v-5H5z" fill="currentColor" />
  </svg>
);
const IconPlus = () => (
  <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden>
    <path d="M12 4v16M4 12h16" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" />
  </svg>
);
const IconList = () => (
  <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden>
    <path d="M4 6h16M4 12h16M4 18h10" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
  </svg>
);
const IconMe = () => (
  <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden>
    <circle cx="12" cy="8" r="4" fill="none" stroke="currentColor" strokeWidth="2.2" />
    <path d="M4 20c1.5-4 4.5-6 8-6s6.5 2 8 6" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
  </svg>
);
