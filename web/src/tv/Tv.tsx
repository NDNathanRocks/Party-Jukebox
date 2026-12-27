import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../shared/api";
import { BURST_MS, addReaction, addToCard, fmtTime, names, whyHere, type AddedCard, type Burst } from "../shared/logic";
import { Lights } from "../shared/Lights";
import { IconPause } from "../shared/icons";
import { estPosition, useLive } from "../shared/live";
import { Qr } from "../shared/Qr";
import type { Media, NowPlaying, PartyEvent, PosMsg, QueueItem, TvStatus } from "../shared/types";
import { calm, EASE_OUT, useFlip, useKick } from "../shared/motion";
import { Art, Record } from "../shared/ui";
import { Ambient } from "./Ambient";
import { Lyrics } from "./Lyrics";
import { VideoLayer } from "./VideoLayer";
import "./tv.css";

interface Toast {
  id: number;
  e: PartyEvent;
  /** null: a song that was skipped or had to be taken out */
  card: AddedCard | null;
}

const SPOTLIGHT_MS = 5400;
const LANDING_MS = 1050; // the end of it: the card goes, the record lands in its place, the room comes back

export default function Tv() {
  const [toast, setToast] = useState<Toast | null>(null);
  const [media, setMedia] = useState<Media | null>(null);
  const [joinUrl, setJoinUrl] = useState(location.origin);
  const [videoOn, setVideoOn] = useState(false);
  const [pick, setPick] = useState<{ id: number; e: PartyEvent } | null>(null);
  const [floaters, setFloaters] = useState<Burst[]>([]);
  const [resync, setResync] = useState(0);
  const [videoStatus, setVideoStatus] = useState<TvStatus["video"]>("idle");
  const pos = useRef<PosMsg | null>(null);
  const [, setTick] = useState(0);

  const onEvent = useCallback((e: PartyEvent) => {
    if (e.kind === "now_playing" && e.by) {
      // a guest's song starts: their record gets the whole screen for a moment
      const id = Date.now();
      setPick({ id, e });
      setTimeout(() => setPick((p) => (p?.id === id ? null : p)), SPOTLIGHT_MS);
      return;
    }
    if (e.kind === "now_playing") return;
    // One card at a time, so it never climbs over Up next. Bad news wins; a new song shows in the list anyway.
    setToast((t) => {
      if (e.kind !== "added") return { id: Date.now(), e, card: null };
      if (t && !t.card) return t;
      return { id: t?.id ?? Date.now(), e, card: addToCard(t?.card ?? null, e.by || "Someone", e.title) };
    });
  }, []);
  useEffect(() => {
    if (!floaters.length) return;
    const t = setTimeout(() => setFloaters((list) => list.filter((b) => Date.now() - b.start < BURST_MS)), Math.min(...floaters.map((b) => b.start)) + BURST_MS + 20 - Date.now());
    return () => clearTimeout(t);
  }, [floaters]);
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 6500);
    return () => clearTimeout(t);
  }, [toast]);
  const onPos = useCallback((p: PosMsg) => {
    const prev = pos.current;
    pos.current = p;
    // re-render only when play/pause or the song changes; positions are read on demand via getPos
    if (!prev || playingRef.current !== p.is_playing || prev.video_id !== p.video_id) setTick((x) => x + 1);
  }, []);
  const onMessage = useCallback((m: any) => {
    if (m.type === "reaction" && typeof m.emoji === "string") {
      setFloaters((list) => addReaction(list, m.emoji, String(m.by ?? ""), Date.now()));
    } else if (m.type === "resync") {
      smooth.current.vid = null; // next clock read snaps to the latest reported position
      setResync((x) => x + 1);
    }
  }, []);
  const live = useLive({ role: "tv", onEvent, onPos, onMedia: setMedia, onMessage });
  const st = live.state;
  const np = st?.now_playing ?? null;

  useEffect(() => {
    if (st?.media) setMedia(st.media);
  }, [st?.media?.video_id, st?.media?.ready]); // eslint-disable-line react/exhaustive-deps

  useEffect(() => {
    api<{ public_url: string }>("/api/config").then((c) => c.public_url && setJoinUrl(c.public_url)).catch(() => {});
  }, []);

  useEffect(() => {
    if (st?.join_url) setJoinUrl(st.join_url);
  }, [st?.join_url]);

  // keep the TV awake and the cursor out of the way
  useEffect(() => {
    let lock: any = null;
    const req = async () => {
      try {
        lock = await (navigator as any).wakeLock?.request("screen");
      } catch {
        /* ignore */
      }
    };
    req();
    document.addEventListener("visibilitychange", req);
    document.body.style.cursor = "none";
    return () => {
      document.removeEventListener("visibilitychange", req);
      lock?.release?.();
      document.body.style.cursor = "";
    };
  }, []);

  const offsetRef = useRef(live.offset);
  offsetRef.current = live.offset;
  const npRef = useRef(np);
  npRef.current = np;
  // The state and the position messages both say where the song is and whether it plays: the newer one is right.
  // (After a dropped connection an old "paused" would otherwise stay for the rest of the song.)
  const latest = useCallback(() => {
    const n = npRef.current;
    return n && pos.current && pos.current.video_id === n.video_id && pos.current.position_at >= n.position_at ? pos.current : n;
  }, []);
  const rawPos = useCallback(() => {
    const p = latest();
    return p ? estPosition(p, offsetRef.current) : 0;
  }, [latest]);
  const playing = !!latest()?.is_playing;
  const playingRef = useRef(playing);
  playingRef.current = playing;

  // A smooth song clock: small corrections (network jitter, re-sent positions) are eased in at
  // up to 15% speed instead of making the lyrics and video jump; real jumps (seek, new song) snap.
  const smooth = useRef({ vid: null as string | null, base: 0, at: 0 });
  const getPos = useCallback(() => {
    const raw = rawPos();
    const now = performance.now() / 1000;
    const s = smooth.current;
    const vid = npRef.current?.video_id ?? null;
    if (s.vid !== vid) {
      s.vid = vid;
      s.base = raw;
      s.at = now;
      return raw;
    }
    const dt = Math.max(0, now - s.at);
    const pred = s.base + (playingRef.current ? dt : 0);
    const err = raw - pred;
    const out = Math.abs(err) > 1.0 || !playingRef.current ? raw : pred + Math.max(-0.15 * dt, Math.min(0.15 * dt, err));
    s.base = out;
    s.at = now;
    return out;
  }, [rawPos]);

  // Host fine-tuning (positive = show later)
  const lyricsOffset = st?.rules.lyrics_offset ?? 0;
  const videoOffset = st?.rules.video_offset ?? 0;
  const speakerDelay = st?.rules.speaker_delay ?? 0;
  const lyrOffRef = useRef(lyricsOffset);
  lyrOffRef.current = lyricsOffset + speakerDelay;
  const vidOffRef = useRef(videoOffset);
  vidOffRef.current = videoOffset + speakerDelay;
  const getLyricsPos = useCallback(() => getPos() - lyrOffRef.current, [getPos]);
  const getVideoPos = useCallback(() => getPos() - vidOffRef.current, [getPos]);

  const mode = st?.rules.tv_mode ?? "video_lyrics";
  const size = st?.rules.lyrics_size ?? "m";
  const showVideo = mode === "video_lyrics" || mode === "video";
  const showLyrics = mode === "video_lyrics" || mode === "lyrics";
  const upNext = (st?.queue ?? []).slice(0, 5);
  const join = st?.rules.show_join !== false; // the host can put the code away once everyone is in

  // Tell the host what this screen is showing (video, lyrics, or why not), on change and every 15 s.
  const curMedia = media && media.video_id === np?.video_id ? media : null;
  const lyricsStatus: TvStatus["lyrics"] = !showLyrics
    ? "off"
    : !np
      ? "idle"
      : !curMedia
        ? "loading"
        : curMedia.lyrics?.instrumental
          ? "instrumental"
          : curMedia.lyrics?.synced?.length
            ? "synced"
            : curMedia.lyrics?.plain
              ? "plain"
              : "none";
  const report = useRef<TvStatus | null>(null);
  report.current = { video_id: np?.video_id ?? null, video: videoStatus, lyrics: lyricsStatus };
  const sendStatus = live.send;
  useEffect(() => {
    if (live.connected && report.current) sendStatus({ type: "tv_status", ...report.current });
  }, [np?.video_id, videoStatus, lyricsStatus, live.connected, sendStatus]);
  useEffect(() => {
    const t = setInterval(() => report.current && sendStatus({ type: "tv_status", ...report.current }), 15000);
    return () => clearInterval(t);
  }, [sendStatus]);
  const playerDown = st && !st.player.player;
  // Out of touch with the party PC the clock runs on, because the music does too. Past the end of the song nobody
  // knows what's playing, so the record stops.
  const [ranOut, setRanOut] = useState(false);
  useEffect(() => {
    setRanOut(false);
    const left = np?.duration && !(live.connected && st?.player.online) ? np.duration - rawPos() : 0;
    if (!left) return;
    const t = setTimeout(() => setRanOut(true), Math.max(0, left * 1000));
    return () => clearTimeout(t);
  }, [np?.video_id, np?.duration, live.connected, st?.player.online, rawPos]);

  const enterFullscreen = () => {
    document.documentElement.requestFullscreen?.().catch(() => {});
  };

  return (
    <div className={`tv mode-${mode} lyr-${size}${videoOn ? " has-video" : ""}${st?.announcement ? " announcing" : ""}${np && !playing ? " paused" : ""}${floaters.some((f) => f.who.length > 2) ? " cheer" : ""}`} onDoubleClick={enterFullscreen}>
      {/* background: ambient art, then the synced music video on top */}
      <Ambient src={np?.thumbnail} />
      <VideoLayer media={media} audioVideoId={np?.video_id ?? null} getAudioPos={getVideoPos} playing={playing} enabled={showVideo} onShowing={setVideoOn}
                  onStatus={setVideoStatus} resync={resync} />
      <div className="tv-scrim" aria-hidden />
      <Lights count={26} chase />

      {mode === "info" ? (
        <InfoMode joinUrl={join ? joinUrl : null} upNext={upNext} total={st?.queue.length ?? 0} np={np} playing={playing} />
      ) : (
        <>
          {showLyrics && (
            <div className="tv-lyrics-wrap">
              <Lyrics media={media} videoId={np?.video_id ?? null} getPos={getLyricsPos} duration={np?.duration ?? 0} big={mode === "lyrics"} />
            </div>
          )}

          {np && !playing && (st?.player.host_paused || !np.duration || np.position < np.duration - 2) && (
            <div className="tv-paused" role="status">
              <IconPause />
              <div>
                <b>Paused</b>
                {st?.player.host_paused && <span>The host will start the music again soon.</span>}
              </div>
            </div>
          )}

          <aside className="tv-side">
            {join && (
              <div className={`tv-qr-card${st && !upNext.length ? " big" : ""}`}>
                <Qr value={joinUrl} className="tv-qr" />
                <div className="tv-qr-text">
                  <b>{st && !upNext.length ? "Scan to add the next song" : "Scan to add a song"}</b>
                  <span>{joinUrl.replace(/^https?:\/\//, "")}</span>
                </div>
              </div>
            )}
            {upNext.length > 0 && <UpNext items={upNext} total={st?.queue.length ?? 0} />}
          </aside>

          {st && <NowPlayingBar np={np} getPos={getPos} playing={playing && !ranOut} />}
        </>
      )}

      {st?.rules.theme && <div className="tv-ribbon">Tonight's theme: {st.rules.theme}</div>}
      {st?.announcement && <div className={`tv-announce${st.announcement.length > 50 ? " long" : ""}`}>{st.announcement}</div>}

      {pick && (
        <Spotlight key={pick.id} id={String(pick.id)} e={pick.e} thumbnail={pick.e.thumbnail ?? (np?.title === pick.e.title ? np.thumbnail : null)} />
      )}

      <div className="tv-floaters" aria-hidden>
        {floaters.map((f) => (
          <Floater key={f.id} f={f} spot={!!pick} />
        ))}
      </div>

      <div className="tv-toasts" aria-live="polite">
        {toast && (
          <div key={toast.id} className="tv-toast">
            <Art src={toast.e.thumbnail} className="tv-toast-art" />
            <div>
              {!toast.card ? (
                toast.e.kind === "skipped" ? "The room voted to skip" : "Not available on YouTube Music here, so it was taken out"
              ) : (
                <>
                  <b>{names(toast.card.who)}</b> added{toast.card.n > 1 && ` ${toast.card.n} songs`}
                </>
              )}
              <div className="tv-toast-title">
                {toast.e.title}
                {toast.card && toast.card.n > 1 && ` and ${toast.card.n - 1} more`}
              </div>
            </div>
          </div>
        )}
      </div>

      {st && (playerDown || !live.connected) && (
        <div className="tv-status">{!live.connected ? "Reconnecting to the jukebox…" : "Reconnecting to the music player…"}</div>
      )}

      {st?.fallback.show && st.fallback.url && (
        <div className="tv-fallback">
          <div className="tv-fallback-card">
            <Qr value={st.fallback.url} className="tv-fallback-qr" />
            <div>
              <h1>Add songs to our shared playlist</h1>
              <p>Scan with your phone camera to open the party playlist in YouTube Music.</p>
            </div>
          </div>
        </div>
      )}

      {!st && (
        <div className="tv-boot" role="status">
          <Record id="boot" spinning={!live.struggling} />
          <h1>Party Jukebox</h1>
          <p>{live.struggling ? "Can't reach the jukebox. It may be waking up, so we keep trying." : "Warming up"}</p>
        </div>
      )}
    </div>
  );
}

/** A guest's song starts: their record takes the screen. Then the card goes, the record flies down to its place in
 * the bar, and only then does the room come back, so two sets of words are never on top of each other. */
function Spotlight({ id, e, thumbnail }: { id: string; e: PartyEvent; thumbnail?: string | null }) {
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (calm()) return;
    const t = setTimeout(() => {
      const [back, disc, strip] = [".tv-spot-back", ".record", ".tv-spot-strip"].map((s) => box.current?.querySelector<HTMLElement>(s));
      const home = document.querySelector<HTMLElement>(".tv-np .record, .tv-info-now .record");
      const keep = { easing: EASE_OUT, fill: "forwards" as const };
      strip?.animate([{ opacity: 1 }, { opacity: 0, transform: "translateX(3vw)" }], { ...keep, duration: 240 });
      if (disc && home) {
        const [a, b] = [disc.getBoundingClientRect(), home.getBoundingClientRect()];
        disc.style.transformOrigin = "0 0";
        disc.animate([{ transform: "none" }, { transform: `translate(${b.left - a.left}px, ${b.top - a.top}px) scale(${b.height / a.height})` }], {
          ...keep,
          duration: 640,
          delay: 100,
          easing: "cubic-bezier(0.65, 0, 0.35, 1)",
        });
      }
      back?.animate([{ opacity: 1 }, { opacity: 0 }], { ...keep, duration: 380, delay: 620 });
    }, SPOTLIGHT_MS - LANDING_MS);
    return () => clearTimeout(t);
  }, []);
  return (
    <div className="tv-spot" role="status" ref={box}>
      <div className="tv-spot-back" />
      <Record id={id} src={thumbnail} spinning />
      <div className="tv-spot-strip">
        <p>{e.by}'s pick</p>
        <h2>{e.title}</h2>
        {e.artist && <p>{e.artist}</p>}
      </div>
    </div>
  );
}

function Score({ n }: { n: number }) {
  const el = useRef<HTMLSpanElement>(null);
  useKick(el, n, { transform: "scale(1.5)" }, 500);
  return n ? (
    <span ref={el} className={`tv-score${n < 0 ? " neg" : ""}`}>
      {n > 0 ? `+${n}` : n}
    </span>
  ) : null;
}

/** The next songs as title strips. Votes move them, and they visibly change places. */
function Floater({ f, spot }: { f: Burst; spot: boolean }) {
  const [beside] = useState(spot); // it stays in the lane it took off in
  const [wait] = useState(() => Math.max(0, f.start - Date.now()));
  return (
    <div className={`tv-floater${f.who.length > 2 ? " room" : ""}${beside ? " beside" : ""}`} style={{ left: `calc(var(--lane) + ${f.col * 6.4}vw)`, animationDelay: `${wait}ms` }}>
      <span className="tv-floater-emoji" style={{ scale: String(1 + Math.min(f.n - 1, 4) * 0.05) }}>
        {f.emoji}
        {f.n > 1 && (
          <b key={f.n}>
            {"\u00d7"}
            {f.n}
          </b>
        )}
      </span>
      {f.who.length === 1 && <span className="tv-floater-by">{f.who[0]}</span>}
    </div>
  );
}

function UpNext({ items, total }: { items: QueueItem[]; total: number }) {
  const list = useRef<HTMLOListElement>(null);
  useFlip(list, items.map((q) => q.id).join(), 700);
  return (
    <div className="tv-next">
      <h2>
        Up next
        {total > items.length && <small>{total} songs waiting</small>}
      </h2>
      <ol className="strips" ref={list}>
        {items.map((q, i) => (
          <li key={q.id} data-flip={q.id} className={`strip${q.locked ? " lit" : ""}${q.filler ? " house" : ""}`}>
            <span className="strip-art">
              <Art src={q.thumbnail} />
            </span>
            <div className="strip-text">
              <div className="strip-title">{q.title}</div>
              <div className="strip-sub">
                {q.added_by && <b>{q.added_by}</b>}
                {q.added_by && q.artist ? " · " : ""}
                {whyHere(items, i) || q.artist}
              </div>
            </div>
            {!q.locked && !q.filler && <Score n={q.score} />}
          </li>
        ))}
      </ol>
    </div>
  );
}

function NowPlayingBar({ np, getPos, playing }: { np: NowPlaying | null; getPos: () => number; playing: boolean }) {
  // its own 1 Hz clock, so only this bar re-renders each second (not the whole TV)
  const [pos, setPos] = useState(0);
  useEffect(() => {
    const read = () => setPos(np ? Math.floor(Math.min(getPos(), np.duration || Infinity)) : 0);
    read();
    const t = setInterval(read, 1000);
    return () => clearInterval(t);
  }, [np, getPos]);
  if (!np)
    return (
      <div className="tv-np">
        <Record id="idle" spinning={false} />
        <div className="tv-np-text">
          <div className="tv-np-title">Scan the code to start the music</div>
          <div className="tv-np-artist">Search for a song on your phone and it plays here.</div>
        </div>
      </div>
    );
  return (
    <div className="tv-np" key={np.video_id}>
      <Record id={np.video_id ?? np.title} src={np.thumbnail} spinning={playing} />
      <div className="tv-np-text">
        <div className="tv-np-title">{np.title}</div>
        <div className="tv-np-artist">
          {np.artist}
          {np.added_by && <b>{np.added_by}'s pick</b>}
          {np.skip_votes > 0 && np.skip_votes >= Math.min(2, np.skip_needed - 1) && (
            <span className="tv-np-skip">
              {np.skip_votes} of {np.skip_needed} want to skip
            </span>
          )}
        </div>
        <div className="tv-np-progress">
          <span>{fmtTime(pos)}</span>
          <div className="tv-bar">
            <i style={{ transform: `scaleX(${np.duration ? Math.min(1, pos / np.duration) : 0})` }} />
          </div>
          <span>{fmtTime(np.duration)}</span>
        </div>
      </div>
    </div>
  );
}

function InfoMode({ joinUrl, upNext, total, np, playing }: { joinUrl: string | null; upNext: QueueItem[]; total: number; np: NowPlaying | null; playing: boolean }) {
  return (
    <div className={`tv-info${joinUrl ? "" : " alone"}`}>
      {joinUrl && (
        <div className="tv-info-join">
          <Qr value={joinUrl} className="tv-info-qr" />
          <h1>Scan to add a song</h1>
          <p>{joinUrl.replace(/^https?:\/\//, "")}</p>
        </div>
      )}
      <div className="tv-info-queue">
        {np && (
          <div className="tv-info-now">
            <Record id={np.video_id ?? np.title} src={np.thumbnail} spinning={playing} />
            <div>
              <div className="tv-np-title">{np.title}</div>
              <div className="tv-np-artist">
                {playing ? np.artist : "Paused"}
                {np.added_by && <b>{np.added_by}'s pick</b>}
              </div>
            </div>
          </div>
        )}
        {upNext.length ? <UpNext items={upNext} total={total} /> : <p className="tv-info-empty">No requests waiting. Be the first!</p>}
      </div>
    </div>
  );
}
