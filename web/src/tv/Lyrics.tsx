// Time-synced lyrics: current line highlighted, smooth scroll, word-by-word where available.
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { IconNote } from "../shared/icons";
import type { LyricLine, Media } from "../shared/types";

const LEAD = 0.25; // show a line slightly before it's sung

export function Lyrics({
  media,
  videoId,
  getPos,
  duration,
  big,
}: {
  media: Media | null | undefined;
  videoId: string | null;
  getPos: () => number;
  duration: number;
  big: boolean;
}) {
  const lyr = media && media.video_id === videoId ? media.lyrics : null;
  const lines = lyr?.synced ?? null;
  const hasWords = useMemo(() => !!lines?.some((l) => l.words?.length), [lines]);
  // Sample the clock often, but only re-render when what's on screen changes: the current line, the
  // sung word within it, or the countdown dots. (Re-rendering every line 12x a second was most of the
  // TV's CPU time.) Plain lyrics scroll on a 1 s step.
  const [view, setView] = useState<SyncView>({ idx: -1, word: -1, waiting: false, sec: 0 });
  const getP = useRef(getPos);
  getP.current = getPos;
  useEffect(() => {
    const tick = () => {
      const p = getP.current() + LEAD;
      const next = lines?.length ? syncView(lines, p) : { idx: -1, word: -1, waiting: false, sec: Math.floor(p) };
      setView((v) => (v.idx === next.idx && v.word === next.word && v.waiting === next.waiting && v.sec === next.sec ? v : next));
    };
    tick();
    const t = setInterval(tick, hasWords ? 80 : lines?.length ? 150 : 1000);
    return () => clearInterval(t);
  }, [hasWords, lines]);

  if (!lyr) return null;
  if (lyr.instrumental) return <div className={`tv-lyrics ${big ? "big" : ""}`}><div className="tv-instrumental"><IconNote /> Instrumental</div></div>;
  if (lines?.length) return <Synced lines={lines} view={view} big={big} />;
  if (lyr.plain) return <Plain text={lyr.plain} pos={view.sec} duration={duration} big={big} />;
  return null;
}

interface SyncView {
  idx: number;
  word: number;
  waiting: boolean;
  sec: number;
}

function syncView(lines: LyricLine[], p: number): SyncView {
  let idx = -1;
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].t <= p) idx = i;
    else break;
  }
  let word = -1;
  const words = idx >= 0 ? lines[idx].words : undefined;
  if (words) for (let j = 0; j < words.length && words[j].t <= p; j++) word = j;
  const waiting = idx < 0 && lines[0].t - p < 6 && lines[0].t - p > 0;
  return { idx, word, waiting, sec: 0 };
}

const Line = memo(function Line({ line, cls, opacity, sung }: { line: LyricLine; cls: string; opacity: number; sung: number }) {
  return (
    <p className={`tv-line ${cls}`} style={{ opacity }}>
      {line.words && sung > -2
        ? line.words.map((w, j) => (
            <span key={j} className={j <= sung ? "sung" : ""}>
              {w.w}{" "}
            </span>
          ))
        : line.text || <IconNote />}
    </p>
  );
});

function Synced({ lines, view, big }: { lines: LyricLine[]; view: SyncView; big: boolean }) {
  const { idx, waiting } = view;
  const box = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = inner.current?.children[Math.max(0, idx)] as HTMLElement | undefined;
    if (!el || !inner.current || !box.current) return;
    const target = box.current.clientHeight * (big ? 0.42 : 0.5) - el.offsetTop - el.offsetHeight / 2;
    inner.current.style.transform = `translateY(${target}px)`;
  }, [idx, big, lines]);

  return (
    <div className={`tv-lyrics ${big ? "big" : ""}`} ref={box}>
      <div className="tv-lyrics-inner" ref={inner}>
        {lines.map((l, i) => {
          const cls = i === idx ? "cur" : i < idx ? "past" : i === idx + 1 ? "next" : "";
          const dist = Math.abs(i - idx);
          // props of far-away lines don't change as the song moves, so memo skips them
          return (
            <Line key={i} line={l} cls={cls} opacity={i === idx ? 1 : Math.max(0.12, 0.55 - dist * 0.12)}
                  sung={i === idx && l.words ? view.word : -2} />
          );
        })}
      </div>
      {waiting && <div className="tv-dots" aria-hidden><i /><i /><i /></div>}
    </div>
  );
}

function Plain({ text, pos, duration, big }: { text: string; pos: number; duration: number; big: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!box.current || !inner.current || !duration) return;
    const travel = Math.max(0, inner.current.scrollHeight - box.current.clientHeight * 0.6);
    const frac = Math.min(1, Math.max(0, (pos - 8) / Math.max(1, duration - 20)));
    inner.current.style.transform = `translateY(${box.current.clientHeight * 0.2 - travel * frac}px)`;
  }, [pos, duration]);
  return (
    <div className={`tv-lyrics plain ${big ? "big" : ""}`} ref={box}>
      <div className="tv-lyrics-inner slow" ref={inner}>
        {text.split("\n").map((l, i) => (
          <p key={i} className="tv-line plain-line">
            {l || " "}
          </p>
        ))}
      </div>
    </div>
  );
}
