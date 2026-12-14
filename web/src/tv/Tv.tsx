import { useCallback, useEffect, useRef, useState } from "react";
import { api, fmtTime } from "../shared/api";
import { Garland } from "../shared/Garland";
import { estPosition, useLive } from "../shared/live";
import { Qr } from "../shared/Qr";
import type { Media, PartyEvent, PosMsg, TvStatus } from "../shared/types";
import { Lyrics } from "./Lyrics";
import { VideoLayer } from "./VideoLayer";
import "./tv.css";

interface Toast {
  id: number;
  e: PartyEvent;
}

interface Floater {
  id: number;
  emoji: string;
  by: string;
  x: number; // % across the screen
}

const MAX_FLOATERS = 18; // a phone-mashing room must not bog the TV down

export default function Tv() {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [media, setMedia] = useState<Media | null>(null);
  const [joinUrl, setJoinUrl] = useState(location.origin);
  const [videoOn, setVideoOn] = useState(false);
  const [pick, setPick] = useState<{ id: number; by: string; title: string } | null>(null);
  const [floaters, setFloaters] = useState<Floater[]>([]);
  const [resync, setResync] = useState(0);
  const [videoStatus, setVideoStatus] = useState<TvStatus["video"]>("idle");
  const pos = useRef<PosMsg | null>(null);
  const [, setTick] = useState(0);

  const onEvent = useCallback((e: PartyEvent) => {
    if (e.kind === "now_playing" && e.by) {
      // "Ana's pick" for a few seconds when a guest's song starts
      const id = Date.now();
      setPick({ id, by: e.by, title: e.title });
      setTimeout(() => setPick((p) => (p?.id === id ? null : p)), 6000);
      return;
    }
    if (e.kind !== "added" && e.kind !== "unavailable") return;
    const id = Date.now() + Math.random();
    setToasts((t) => [...t.slice(-2), { id, e }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 6500);
  }, []);
  const onPos = useCallback((p: PosMsg) => {
    const prev = pos.current;
    pos.current = p;
    // re-render only when play/pause or the song changes; positions are read on demand via getPos
    if (!prev || prev.is_playing !== p.is_playing || prev.video_id !== p.video_id) setTick((x) => x + 1);
  }, []);
  const onMessage = useCallback((m: any) => {
    if (m.type === "reaction" && typeof m.emoji === "string") {
      const f: Floater = { id: Date.now() + Math.random(), emoji: m.emoji, by: String(m.by ?? ""), x: 8 + Math.random() * 60 };
      setFloaters((list) => [...list.slice(-(MAX_FLOATERS - 1)), f]);
      setTimeout(() => setFloaters((list) => list.filter((x) => x.id !== f.id)), 4200);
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
  }, [st?.media?.video_id, st?.media?.ready]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    api<{ public_url: string }>("/api/config").then((c) => c.public_url && setJoinUrl(c.public_url)).catch(() => {});
  }, []);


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
  const rawPos = useCallback(() => {
    const n = npRef.current;
    if (!n) return 0;
    const p = pos.current && pos.current.video_id === n.video_id && pos.current.position_at >= n.position_at ? pos.current : n;
    return estPosition(p, offsetRef.current);
  }, []);
  const playing = !!(np && (pos.current?.video_id === np.video_id ? pos.current.is_playing : np.is_playing));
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
  }, [np?.video_id, videoStatus, lyricsStatus, live.connected]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const t = setInterval(() => report.current && sendStatus({ type: "tv_status", ...report.current }), 15000);
    return () => clearInterval(t);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const playerDown = st && !st.player.player;

  const enterFullscreen = () => {
    document.documentElement.requestFullscreen?.().catch(() => {});
  };

  return (
    <div className={`tv mode-${mode} lyr-${size}${videoOn ? " has-video" : ""}`} onDoubleClick={enterFullscreen}>
      {/* background: ambient art, then the synced music video on top */}
      <div className="tv-ambient" style={{ backgroundImage: np?.thumbnail ? `url(${np.thumbnail})` : undefined }} aria-hidden />
      <VideoLayer media={media} audioVideoId={np?.video_id ?? null} getAudioPos={getVideoPos} playing={playing} enabled={showVideo} onShowing={setVideoOn}
                  onStatus={setVideoStatus} resync={resync} />
      <div className="tv-scrim" aria-hidden />
      <Garland count={26} twinkle height={70} />

      {mode === "info" ? (
        <InfoMode joinUrl={joinUrl} upNext={upNext} np={np} />
      ) : (
        <>
          {showLyrics && (
            <div className="tv-lyrics-wrap">
              <Lyrics media={media} videoId={np?.video_id ?? null} getPos={getLyricsPos} duration={np?.duration ?? 0} big={mode === "lyrics"} />
            </div>
          )}

          <aside className="tv-side">
            <div className="tv-qr-card">
              <Qr value={joinUrl} className="tv-qr" />
              <div className="tv-qr-text">
                <b>Scan to add a song</b>
                <span>{joinUrl.replace(/^https?:\/\//, "")}</span>
              </div>
            </div>
            {upNext.length > 0 && (
              <div className="tv-next">
                <h2>Up next</h2>
                <ol>
                  {upNext.map((q) => (
                    <li key={q.id}>
                      <div className="art tv-next-art" style={{ backgroundImage: q.thumbnail ? `url(${q.thumbnail})` : undefined }} />
                      <div className="tv-next-text">
                        <div className="tv-next-title">{q.title}</div>
                        <div className="tv-next-sub">
                          {q.artist}
                          {q.added_by ? ` · ${q.added_by}` : ""}
                        </div>
                      </div>
                      {!q.locked && !q.filler && q.score !== 0 && <span className={`tv-score${q.score < 0 ? " neg" : ""}`}>{q.score > 0 ? `+${q.score}` : q.score}</span>}
                    </li>
                  ))}
                </ol>
              </div>
            )}
          </aside>

          <NowPlayingBar np={np} getPos={getPos} />
        </>
      )}

      {st?.rules.christmas_only && <div className="tv-ribbon">Christmas songs only tonight</div>}
      {st?.announcement && <div className="tv-announce">{st.announcement}</div>}

      {pick && (
        <div key={pick.id} className="tv-pick" aria-live="polite">
          <span className="tv-pick-by">🎵 {pick.by}'s pick</span>
          <span className="tv-pick-title">{pick.title}</span>
        </div>
      )}

      <div className="tv-floaters" aria-hidden>
        {floaters.map((f) => (
          <div key={f.id} className="tv-floater" style={{ left: `${f.x}%` }}>
            <span className="tv-floater-emoji">{f.emoji}</span>
            {f.by && <span className="tv-floater-by">{f.by}</span>}
          </div>
        ))}
      </div>

      <div className="tv-toasts" aria-live="polite">
        {toasts.map(({ id, e }) => (
          <div key={id} className="tv-toast">
            <div className="art tv-toast-art" style={{ backgroundImage: e.thumbnail ? `url(${e.thumbnail})` : undefined }} />
            {e.kind === "unavailable" ? (
              <div>
                Not available on YouTube Music here, so it was taken out
                <div className="tv-toast-title">{e.title}</div>
              </div>
            ) : (
              <div>
                <b>{e.by}</b> added
                <div className="tv-toast-title">{e.title}</div>
              </div>
            )}
          </div>
        ))}
      </div>

      {(playerDown || !live.connected) && (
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
        <div className="tv-boot">
          <div className="spinner" />
        </div>
      )}
    </div>
  );
}

function NowPlayingBar({ np, getPos }: { np: any; getPos: () => number }) {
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
      <div className="tv-np idle">
        <div className="tv-np-title">Scan the code to start the music</div>
      </div>
    );
  const pct = np.duration ? Math.min(100, (pos / np.duration) * 100) : 0;
  return (
    <div className="tv-np" key={np.video_id}>
      <div className="art tv-np-art" style={{ backgroundImage: np.thumbnail ? `url(${np.thumbnail})` : undefined }} />
      <div className="tv-np-text">
        <div className="tv-np-title">{np.title}</div>
        <div className="tv-np-artist">{np.artist}</div>
        {np.added_by && <div className="tv-np-by">Added by {np.added_by}</div>}
        <div className="tv-np-progress">
          <span>{fmtTime(pos)}</span>
          <div className="tv-bar">
            <i style={{ transform: `scaleX(${pct / 100})` }} />
          </div>
          <span>{fmtTime(np.duration)}</span>
        </div>
      </div>
    </div>
  );
}

function InfoMode({ joinUrl, upNext, np }: { joinUrl: string; upNext: any[]; np: any }) {
  return (
    <div className="tv-info">
      <div className="tv-info-join">
        <Qr value={joinUrl} className="tv-info-qr" />
        <h1>Scan to add a song</h1>
        <p>{joinUrl.replace(/^https?:\/\//, "")}</p>
      </div>
      <div className="tv-info-queue">
        {np && (
          <div className="tv-info-now">
            <div className="art" style={{ backgroundImage: np.thumbnail ? `url(${np.thumbnail})` : undefined }} />
            <div>
              <small>Now playing</small>
              <div className="tv-np-title">{np.title}</div>
              <div className="tv-np-artist">
                {np.artist}
                {np.added_by ? ` · added by ${np.added_by}` : ""}
              </div>
            </div>
          </div>
        )}
        <h2>Up next</h2>
        {upNext.length ? (
          <ol>
            {upNext.map((q, i) => (
              <li key={q.id}>
                <span className="tv-info-n">{i + 1}</span>
                <div>
                  <div className="tv-next-title">{q.title}</div>
                  <div className="tv-next-sub">
                    {q.artist}
                    {q.added_by ? ` · ${q.added_by}` : ""}
                  </div>
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <p className="tv-info-empty">Nothing queued yet. Be the first!</p>
        )}
      </div>
    </div>
  );
}
