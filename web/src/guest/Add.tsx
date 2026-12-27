import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { ApiError, api } from "../shared/api";
import { IconCheck, IconClose, IconPlus } from "../shared/icons";
import { LINK_RE, fmtTime, leftOut, plural } from "../shared/logic";
import { session } from "../shared/store";
import type { PartyState, TrackLite } from "../shared/types";
import { Art, Spinner, StripSkeletons } from "../shared/ui";
import type { Say } from "./Guest";

/** Browsers only let https pages read the clipboard: not a jukebox run from a PC at home. */
const CAN_PASTE = !!navigator.clipboard;

type Found =
  | { kind: "results"; results: TrackLite[] }
  | { kind: "track"; track: TrackLite }
  | { kind: "choose"; source: { title: string; artist: string }; candidates: TrackLite[] }
  | { kind: "playlist"; name: string; items: TrackLite[] };

interface Props {
  st: PartyState | null;
  connected: boolean;
  say: Say;
  onErr: (e: unknown) => void;
  onAdded: (itemId?: string) => void;
  /** the last search, so coming back for another song from the same artist doesn't start over */
  kept: RefObject<string>;
}

export function AddView({ st, connected, say, onErr, onAdded, kept }: Props) {
  // A link shared from another app (Android share target). It's kept until it has been looked up: with no
  // connection this view can go away and come back.
  const [shared] = useState(() => session.get("jukebox.shared") ?? "");
  const [q, setQ] = useState(shared || kept.current);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<Found | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [adding, setAdding] = useState<string | null>(null);
  const [clip, setClip] = useState<string | null>(null);
  const [again, setAgain] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  // The host said not now: say so, instead of offering buttons that only fail.
  const shut = st?.me?.banned || st?.me?.muted ? "The host has paused your requests" : st?.rules.adds_paused ? "Requests are paused for a moment" : "";
  const left = shut ? 0 : Math.max(0, (st?.rules.max_waiting_per_guest ?? 5) - (st?.me?.waiting ?? 0));

  // Search as people type; look links up at once. Whatever was asked before is cancelled, so a late answer can
  // never replace a newer one or fill a box that has been cleared.
  useEffect(() => {
    const text = q.trim();
    kept.current = LINK_RE.test(text) ? "" : q;
    usedLink = text.match(LINK_RE)?.[0] ?? usedLink;
    if (q !== shared) session.set("jukebox.shared", null);
    setFailed(null);
    if (!text) {
      setRes(null);
      setBusy(false);
      return;
    }
    const ctl = new AbortController();
    const isLink = LINK_RE.test(text);
    setBusy(true);
    const t = setTimeout(
      async () => {
        try {
          if (isLink) {
            const d = await api<Found | { kind: "none" }>("/api/resolve", { body: { text }, signal: ctl.signal, retry: true, timeout: 30000 });
            setRes(d.kind === "none" ? { kind: "results", results: [] } : d);
          } else {
            const d = await api<{ results: TrackLite[] }>(`/api/search?q=${encodeURIComponent(text)}`, { signal: ctl.signal });
            setRes({ kind: "results", results: d.results });
          }
          setBusy(false);
          session.set("jukebox.shared", null);
        } catch (e) {
          if (ctl.signal.aborted) return;
          setRes(null);
          setBusy(false);
          setFailed(e instanceof ApiError ? e.message : "The search didn't work. Try again.");
          if (e instanceof ApiError && e.code === "unknown_guest") onErr(e);
        }
      },
      isLink ? 0 : 400,
    );
    return () => {
      clearTimeout(t);
      ctl.abort();
    };
  }, [q, shared, again, onErr, kept]);

  // Back online: look again without being asked.
  useEffect(() => {
    if (connected && failed) setAgain((n) => n + 1);
  }, [connected]); // eslint-disable-line react/exhaustive-deps

  // If clipboard access is already granted (Android), offer a copied link without a tap.
  useEffect(() => {
    let alive = true;
    const check = async () => {
      try {
        const perm = await navigator.permissions?.query({ name: "clipboard-read" as PermissionName });
        if (perm?.state !== "granted") return;
        const link = (await navigator.clipboard.readText()).match(LINK_RE)?.[0];
        if (alive && link && link !== usedLink && !link.includes(location.host)) setClip(link);
      } catch {
        /* not available: the Paste button covers it */
      }
    };
    void check();
    window.addEventListener("focus", check);
    return () => {
      alive = false;
      window.removeEventListener("focus", check);
    };
  }, []);

  const paste = async () => {
    try {
      const text = await navigator.clipboard.readText(); // iOS shows its "Paste" bubble here
      if (text) setQ(text.slice(0, 500));
      else say("Your clipboard is empty. Copy a song link first.");
    } catch {
      input.current?.focus();
      say("Long-press the box and choose Paste.");
    }
  };

  const clear = () => {
    setQ("");
    input.current?.focus();
  };

  const add = useCallback(
    async (t: TrackLite) => {
      if (!t.ref) return;
      setAdding(t.ref);
      try {
        const r = await api<any>("/api/add", { body: { ref: t.ref }, timeout: 30000 });
        if (r.kind === "choose") {
          setRes(r);
          return;
        }
        say(`Added "${r.title}". Tell your friends to vote!`);
        if (!kept.current) setQ(""); // a link has done its job; search results stay for the next pick
        onAdded(r.item_id);
      } catch (e) {
        onErr(e);
      } finally {
        setAdding(null);
      }
    },
    [say, onAdded, onErr, kept],
  );
  const queued = new Set(st?.queue.map((x) => `yt:${x.video_id}`));
  const row = (t: TrackLite, i: number) => <Result key={t.ref ?? i} t={queued.has(t.ref ?? "") ? { ...t, status: "queued" } : t} adding={adding === t.ref} full={!left} onAdd={add} />;

  return (
    <div className="g-add">
      <form className="g-search" role="search" onSubmit={(e) => { e.preventDefault(); input.current?.blur(); }}>
        <input
          ref={input}
          className="field"
          type="search"
          enterKeyHint="search"
          placeholder="Song, artist or link"
          value={q}
          maxLength={500}
          onChange={(e) => setQ(e.target.value)}
          onFocus={(e) => e.target.select()} // the next search replaces the last one
          aria-label="Search songs, or paste a Spotify or YouTube link"
          autoComplete="off"
          autoCorrect="off"
        />
        {q ? (
          <button type="button" className="g-clear" onClick={clear} aria-label="Clear">
            <IconClose />
          </button>
        ) : (
          CAN_PASTE && (
            <button type="button" className="btn ghost" onClick={paste}>
              Paste link
            </button>
          )
        )}
      </form>

      {clip && !q && (
        <button className="g-clip" onClick={() => { setQ(clip); setClip(null); }}>
          <b>Use the link you copied</b>
          <small>{clip.replace(/^https?:\/\//, "")}</small>
        </button>
      )}

      <p className="g-hint">
        {shut || (left > 0 ? `You can add ${left} more ${left === 1 ? "song" : "songs"}` : "You've hit your limit. Once one of yours plays, add another")}
        {st && !shut ? `, up to ${st.rules.max_song_minutes} min each.` : "."}
      </p>

      <div className={busy && res ? "g-stale" : undefined} aria-busy={busy}>
        {busy && !res && <StripSkeletons n={4} />}
        {!q && !busy && (
          <>
            {left > 0 && <Ideas row={row} />}
            <AddHelp />
          </>
        )}

        {failed && (
          <div className="g-empty" role="alert">
            <h2>That search didn't go through</h2>
            <p>{connected ? failed : "We'll look again as soon as you're back."}</p>
            <button className="btn" onClick={() => setAgain((n) => n + 1)}>
              Search again
            </button>
          </div>
        )}

        {res?.kind === "results" &&
          (res.results.length ? (
            <ul className="strips">{res.results.map(row)}</ul>
          ) : (
            !busy && (
              <div className="g-empty">
                <h2>No songs found</h2>
                <p>{LINK_RE.test(q) ? "That link didn't lead to a song. Try searching by name." : "Check the spelling, or add the artist's name."}</p>
              </div>
            )
          ))}
        {res?.kind === "track" && <ul className="strips">{row(res.track, 0)}</ul>}
        {res?.kind === "choose" && (
          <>
            <h2 className="g-h2">Which "{res.source.title}"?</h2>
            <p className="g-hint">We couldn't be sure, so pick the right version.</p>
            <ul className="strips">{res.candidates.map(row)}</ul>
          </>
        )}
        {res?.kind === "playlist" && (
          <Playlist
            pl={res}
            left={left}
            say={say}
            onErr={onErr}
            onDone={(id) => {
              setQ("");
              onAdded(id);
            }}
          />
        )}
      </div>
    </div>
  );
}

/** Songs to tap for someone who has nothing in mind yet: from the party's own playlist. */
/** The last link looked up here: it isn't offered again from the clipboard. */
let usedLink = "";

function Ideas({ row }: { row: (t: TrackLite, i: number) => ReactNode }) {
  const [songs, setSongs] = useState<TrackLite[]>([]);
  useEffect(() => {
    const ctl = new AbortController();
    api<{ results: TrackLite[] }>("/api/ideas", { signal: ctl.signal })
      .then((d) => setSongs(d.results))
      .catch(() => {}); // a nicety: without it there's still the search
    return () => ctl.abort();
  }, []);
  if (!songs.length) return null;
  return (
    <section className="g-ideas">
      <h2 className="g-h2">Nothing in mind? Tap one of these</h2>
      <ul className="strips">{songs.map(row)}</ul>
    </section>
  );
}

function AddHelp() {
  return (
    <div className="g-help">
      <h2>Three ways to add music</h2>
      <dl>
        <dt>Search</dt>
        <dd>Type a song or an artist.</dd>
        <dt>Paste a link</dt>
        <dd>In Spotify or YouTube, tap Share, then Copy link. Come back and {CAN_PASTE ? "tap Paste link" : "long-press the box to paste it"}.</dd>
        <dt>Bring a playlist</dt>
        <dd>Paste a playlist link and pick songs from it.</dd>
      </dl>
      {window.isSecureContext && /android/i.test(navigator.userAgent) && <p className="g-hint">Add this page to your home screen to share straight from the Spotify or YouTube app.</p>}
    </div>
  );
}

function statusLabel(t: TrackLite): string | null {
  if (t.too_long) return "Too long";
  if (t.status === "queued") return "In the queue";
  if (t.status === "playing") return "Playing now";
  if (t.status === "played") return "Just played";
  return null;
}

function Result({ t, adding, full, onAdd }: { t: TrackLite; adding: boolean; full: boolean; onAdd: (t: TrackLite) => void }) {
  const label = statusLabel(t);
  return (
    <li className={`strip${label ? " house" : ""}`}>
      <span className="strip-art">
        <Art src={t.thumbnail} />
      </span>
      <div className="strip-text">
        <div className="strip-title">{t.title}</div>
        <div className="strip-sub">
          {t.artist}
          {t.duration ? ` · ${fmtTime(t.duration)}` : ""}
        </div>
      </div>
      {label ? (
        <span className="strip-end">{label}</span>
      ) : (
        <button className="key add" onClick={() => onAdd(t)} disabled={adding || full} aria-busy={adding} aria-label={`Add ${t.title} by ${t.artist}`}>
          {adding ? <Spinner /> : <IconPlus />}
        </button>
      )}
    </li>
  );
}

function Playlist({ pl, left, say, onErr, onDone }: { pl: { name: string; items: TrackLite[] }; left: number; say: Say; onErr: (e: unknown) => void; onDone: (id?: string) => void }) {
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("");
  const items = useMemo(() => {
    const f = filter.trim().toLowerCase();
    return pl.items.filter((t) => !f || `${t.title} ${t.artist}`.toLowerCase().includes(f));
  }, [pl.items, filter]);
  const toggle = (ref: string) => setPicked((p) => (p.includes(ref) ? p.filter((x) => x !== ref) : p.length < left ? [...p, ref] : p));
  const submit = async () => {
    setBusy(true);
    try {
      const r = await api<{ results: { ref: string; ok?: boolean; code?: string; message?: string; kind?: string; item_id?: string }[] }>("/api/add_many", {
        body: { refs: picked },
        timeout: 60000,
      });
      const ok = r.results.filter((x) => x.ok);
      const choose = r.results.filter((x) => x.kind === "choose").length;
      // every song that was picked is accounted for
      const bad = picked.flatMap((ref) => {
        const x = r.results.find((y) => y.ref === ref);
        if (x?.ok || x?.kind === "choose") return [];
        return [{ title: pl.items.find((t) => t.ref === ref)?.title ?? "", code: x?.code, message: x?.message }];
      });
      const said = ok.length ? `Added ${plural(ok.length, "song")}. ` : "";
      const look = choose ? `${plural(choose, "song needs", "songs need")} a closer look: search by name. ` : "";
      if (bad.length === 1 && bad[0].message && !ok.length && !look) say(bad[0].message, "warn");
      else if (bad.length || look) say((said + look + (bad.length ? leftOut(bad) : "")).trim(), "warn");
      else say(said.trim());
      if (ok.length) onDone(ok[0].item_id);
    } catch (e) {
      onErr(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <h2 className="g-h2">{pl.name}</h2>
      <p className="g-hint">
        {plural(pl.items.length, "song")} here. Pick up to {left}.
      </p>
      {pl.items.length > 12 && <input className="field" type="search" placeholder="Filter this playlist" aria-label="Filter this playlist" value={filter} onChange={(e) => setFilter(e.target.value)} />}
      {!items.length && <p className="g-empty">Nothing here matches "{filter}".</p>}
      <ul className="strips">
        {items.map((t, i) => {
          const on = !!t.ref && picked.includes(t.ref);
          const label = statusLabel(t);
          const off = !!label || !t.ref || (!on && picked.length >= left);
          return (
            <li key={t.ref ?? i}>
              <button className={`strip pick${on ? " lit" : ""}${label ? " house" : ""}`} onClick={() => t.ref && toggle(t.ref)} disabled={off} aria-pressed={on}>
                <span className="strip-check" aria-hidden>
                  {on && <IconCheck size={18} />}
                </span>
                <span className="strip-text">
                  <span className="strip-title">{t.title}</span>
                  <span className="strip-sub">{t.artist}</span>
                </span>
                {label && <span className="strip-end">{label}</span>}
              </button>
            </li>
          );
        })}
      </ul>
      <div className="g-sticky">
        <button className="btn" disabled={!picked.length || busy} onClick={submit}>
          {busy ? (
            <>
              <Spinner /> Finding {picked.length === 1 ? "it" : "them"}
            </>
          ) : picked.length ? (
            `Add ${plural(picked.length, "song")}`
          ) : (
            "Pick songs to add"
          )}
        </button>
      </div>
    </>
  );
}
