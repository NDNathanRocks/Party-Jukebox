// Muted official music video behind everything, kept in sync with the real audio position.
// Falls back to ambient album art when the video can't be embedded, shows an ad,
// or its length doesn't line up with the audio (we never show out-of-sync lips).
import { useEffect, useRef, useState } from "react";
import type { Media, TvStatus } from "../shared/types";

declare global {
  interface Window {
    YT?: any;
    onYouTubeIframeAPIReady?: () => void;
  }
}

let apiPromise: Promise<any> | null = null;
function loadYT(): Promise<any> {
  if (window.YT?.Player) return Promise.resolve(window.YT);
  if (!apiPromise) {
    apiPromise = new Promise((resolve, reject) => {
      const prev = window.onYouTubeIframeAPIReady;
      window.onYouTubeIframeAPIReady = () => {
        prev?.();
        resolve(window.YT);
      };
      const s = document.createElement("script");
      s.src = "https://www.youtube.com/iframe_api";
      s.onerror = () => {
        apiPromise = null;
        reject(new Error("yt api failed"));
      };
      document.head.appendChild(s);
    });
  }
  return apiPromise;
}

const HARD_SEEK = 0.7; // seconds of drift before we jump
const SEEK_GAP = 1500; // ms between jumps: on a busy PC each seek re-buffers, and seeking again mid-buffer never settles
const OUT_OF_SYNC_LIMIT = 25; // seconds the real video may play out of sync before we show the art instead
const NEVER_STARTED_LIMIT = 90_000; // ms to wait for the video itself to start (ads, slow loading) before the art
const SOFT = 0.12; // drift we nudge with playback rate

type VideoInfo = NonNullable<NonNullable<Media>["video"]>;

/** Where the video should be for a given song position; null inside a part the video doesn't have. */
function videoTime(v: VideoInfo, audioPos: number): number | null {
  const segs = v.segments;
  if (!segs || !segs.length) return audioPos + (v.offset ?? 0);
  for (const [a, vs, d] of segs) {
    if (audioPos >= a - 0.5 && audioPos <= a + d + 0.5) return vs + (audioPos - a);
  }
  if (audioPos < segs[0][0]) return segs[0][1] + (audioPos - segs[0][0]); // lead-in before the map starts
  return null;
}

export function VideoLayer({
  media,
  audioVideoId,
  getAudioPos,
  playing,
  enabled,
  onShowing,
  onStatus,
  resync,
}: {
  media: Media | null | undefined;
  audioVideoId: string | null;
  getAudioPos: () => number;
  playing: boolean;
  enabled: boolean;
  onShowing: (showing: boolean) => void;
  /** what the video layer is doing, for the host page */
  onStatus?: (s: TvStatus["video"]) => void;
  /** bumped by the host's "Re-sync TV": jump back in step now, and retry a video we gave up on */
  resync?: number;
}) {
  const host = useRef<HTMLDivElement>(null);
  const player = useRef<any>(null);
  const ready = useRef(false);
  const current = useRef<string | null>(null);
  const failed = useRef<Set<string>>(new Set()); // the player refused these (not embeddable): never retry
  const gaveUp = useRef<Set<string>>(new Set()); // couldn't sync these during this play of the song only
  const [, setGaveUpTick] = useState(0);
  const badSince = useRef<number | null>(null);
  const badTotal = useRef(0);
  const loadedAt = useRef(0);
  const everHealthy = useRef(false);
  const lastSeek = useRef(0);
  const [showing, setShowing] = useState(false);
  const lastCcOff = useRef(0);
  const [isReady, setIsReady] = useState(false);
  const getPos = useRef(getAudioPos);
  getPos.current = getAudioPos;

  const video = media && media.video_id === audioVideoId ? media.video : null;
  const wantId =
    enabled && video && video.synced && !failed.current.has(video.video_id) && !gaveUp.current.has(video.video_id) ? video.video_id : null;

  // A new song is a fresh chance for every video (an ad or a slow start last time isn't a reason to skip it now).
  useEffect(() => {
    gaveUp.current.clear();
  }, [audioVideoId]);

  useEffect(() => onShowing(showing), [showing, onShowing]);

  const status: TvStatus["video"] = !enabled
    ? "off"
    : !audioVideoId
      ? "idle"
      : !media || media.video_id !== audioVideoId
        ? "loading"
        : !media.video
          ? "no_video"
          : !media.video.synced
            ? "unsynced"
            : failed.current.has(media.video.video_id)
              ? "blocked"
              : gaveUp.current.has(media.video.video_id)
                ? "gave_up"
                : showing
                  ? "video"
                  : "starting";
  useEffect(() => onStatus?.(status), [status, onStatus]);

  useEffect(() => {
    if (!resync) return;
    gaveUp.current.clear();
    badTotal.current = 0;
    badSince.current = null;
    lastSeek.current = 0;
    everHealthy.current = false;
    loadedAt.current = Date.now();
    const p = player.current;
    if (p && ready.current && current.current && video) {
      const t = videoTime(video, getPos.current());
      if (t !== null) {
        try {
          p.seekTo(Math.max(0, t + 0.25), true);
          p.setPlaybackRate(1);
        } catch {
          /* ignore */
        }
      }
    }
    setGaveUpTick((x) => x + 1); // a video we'd given up on gets loaded again
  }, [resync]); // eslint-disable-line react/exhaustive-deps

  // create the player once
  useEffect(() => {
    let alive = true;
    let again: number | undefined;
    const load = () => loadYT()
      .then((YT) => {
        if (!alive || !host.current) return;
        const el = document.createElement("div");
        host.current.appendChild(el);
        player.current = new YT.Player(el, {
          width: "100%",
          height: "100%",
          playerVars: { autoplay: 1, mute: 1, controls: 0, disablekb: 1, fs: 0, iv_load_policy: 3, cc_load_policy: 0, cc_lang_pref: "zz", modestbranding: 1, rel: 0, playsinline: 1 },
          events: {
            onReady: () => {
              ready.current = true;
              player.current.mute();
              setIsReady(true);
            },
            onError: (e: any) => {
              // 2/5 are a bad request or an HTML5 hiccup: worth another go next time. 100/101/150: gone or not embeddable.
              if (current.current) (e?.data === 2 || e?.data === 5 ? gaveUp : failed).current.add(current.current);
              current.current = null;
              setShowing(false);
              setGaveUpTick((x) => x + 1);
            },
          },
        });
      })
      .catch(() => {
        if (alive) again = window.setTimeout(load, 30_000); // art only until YouTube can be reached
      });
    void load();
    return () => {
      alive = false;
      clearTimeout(again);
      try {
        player.current?.destroy();
      } catch {
        /* ignore */
      }
    };
  }, []);

  // switch videos
  useEffect(() => {
    const p = player.current;
    if (!isReady || !p) return;
    if (!wantId) {
      setShowing(false);
      if (current.current) {
        try {
          p.stopVideo();
        } catch {
          /* ignore */
        }
      }
      current.current = null;
      return;
    }
    if (current.current !== wantId) {
      current.current = wantId;
      badSince.current = null;
      badTotal.current = 0;
      loadedAt.current = Date.now();
      everHealthy.current = false;
      setShowing(false);
      p.loadVideoById({ videoId: wantId, startSeconds: Math.max(0, (video ? videoTime(video, getPos.current() + 0.4) : null) ?? 0) });
      p.mute();
    }
  }, [wantId, video?.offset, isReady]); // eslint-disable-line react/exhaustive-deps -- a new object for the same video must not reload it

  // a pause doesn't count towards "this video never started"
  useEffect(() => {
    if (playing && !everHealthy.current) loadedAt.current = Date.now();
  }, [playing]);

  // sync loop
  useEffect(() => {
    const t = setInterval(() => {
      const p = player.current;
      const id = current.current;
      if (!p || !ready.current || !id || !video) return;
      let state = -1,
        cur = 0,
        dur = 0;
      try {
        state = p.getPlayerState();
        cur = p.getCurrentTime();
        dur = p.getDuration();
      } catch {
        return;
      }
      const mapped = videoTime(video, getPos.current());
      if (mapped === null) {
        // a stretch of the song the video cut out: show the art until the video picks up again
        badSince.current = null;
        setShowing(false);
        return;
      }
      const target = mapped;
      if (!playing) {
        if (state === 1) p.pauseVideo();
      } else if (state === 2 || state === 5 || state === -1) {
        p.playVideo();
      }
      // An ad or a different cut shows up as a duration that doesn't match.
      const durOk = dur > 0 && Math.abs(dur - video.duration) <= 3;
      const drift = cur - target;
      if (state === 1 && durOk) {
        if (Math.abs(drift) > HARD_SEEK) {
          if (Date.now() - lastSeek.current > SEEK_GAP) {
            lastSeek.current = Date.now();
            p.seekTo(target + 0.25, true);
          }
        } else if (Math.abs(drift) > SOFT) {
          // Nudge as gently as the player allows (some offer 0.05 steps, older ones only 0.25).
          const want = drift > 0 ? 0.9 : 1.1;
          let rates: number[] = [];
          try {
            rates = (p.getAvailablePlaybackRates?.() as number[]) ?? [];
          } catch {
            /* ignore */
          }
          const options = rates.filter((r) => (drift > 0 ? r < 1 : r > 1));
          const rate = options.length ? options.reduce((a, b) => (Math.abs(b - want) < Math.abs(a - want) ? b : a)) : drift > 0 ? 0.75 : 1.25;
          if (p.getPlaybackRate() !== rate) p.setPlaybackRate(rate);
        } else if (p.getPlaybackRate() !== 1) {
          p.setPlaybackRate(1);
        }
      }
      if (state === 1 && Date.now() - lastCcOff.current > 3000) {
        lastCcOff.current = Date.now();
        try {
          p.unloadModule?.("captions"); // never show YouTube captions on top of our lyrics
          p.unloadModule?.("cc");
        } catch {
          /* ignore */
        }
      }
      const healthy = state === 1 && durOk && Math.abs(drift) < 0.5 && target >= 0 && target < video.duration - 1;
      const now = Date.now();
      if (healthy) {
        badSince.current = null;
        everHealthy.current = true;
        setShowing(true);
      } else if (playing) {
        badSince.current ??= now;
        if (now - badSince.current > 1200) setShowing(false);
        // Only the real video playing out of step counts against it. An ad in front of it (a different
        // duration) or a slow load doesn't: those used to use up the budget and drop the video for good.
        if (state === 1 && durOk) badTotal.current += 0.25;
        const neverStarted = !everHealthy.current && now - loadedAt.current > NEVER_STARTED_LIMIT;
        if (!showing && (badTotal.current > OUT_OF_SYNC_LIMIT || neverStarted)) {
          // give up on this video for the rest of this song: art mode
          gaveUp.current.add(id);
          setGaveUpTick((x) => x + 1);
          current.current = null;
          try {
            p.stopVideo();
          } catch {
            /* ignore */
          }
        }
      }
    }, 250);
    return () => clearInterval(t);
  }, [video, playing, showing]);

  return <div className={`tv-video${showing ? " on" : ""}`} ref={host} aria-hidden />;
}
