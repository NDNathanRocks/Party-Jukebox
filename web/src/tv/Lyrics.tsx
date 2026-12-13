// Time-synced lyrics: current line highlighted, smooth scroll, word-by-word where available.
import { useEffect, useMemo, useRef, useState } from "react";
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
  const [pos, setPos] = useState(0);
  const getP = useRef(getPos);
  getP.current = getPos;

  useEffect(() => {
    const t = setInterval(() => setPos(getP.current()), hasWords ? 80 : 200);
    return () => clearInterval(t);
  }, [hasWords]);

  if (!lyr) return null;
  if (lyr.instrumental) return <div className={`tv-lyrics ${big ? "big" : ""}`}><div className="tv-instrumental">♪ Instrumental</div></div>;
  if (lines?.length) return <Synced lines={lines} pos={pos} big={big} />;
  if (lyr.plain) return <Plain text={lyr.plain} pos={pos} duration={duration} big={big} />;
  return null;
}

function Synced({ lines, pos, big }: { lines: LyricLine[]; pos: number; big: boolean }) {
  const p = pos + LEAD;
  let idx = -1;
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].t <= p) idx = i;
    else break;
  }
  const box = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = inner.current?.children[Math.max(0, idx)] as HTMLElement | undefined;
    if (!el || !inner.current || !box.current) return;
    const target = box.current.clientHeight * (big ? 0.42 : 0.5) - el.offsetTop - el.offsetHeight / 2;
    inner.current.style.transform = `translateY(${target}px)`;
  }, [idx, big, lines]);

  // before the first line: a gentle countdown dot row
  const waiting = idx < 0 && lines[0].t - p < 6 && lines[0].t - p > 0;

  return (
    <div className={`tv-lyrics ${big ? "big" : ""}`} ref={box}>
      <div className="tv-lyrics-inner" ref={inner}>
        {lines.map((l, i) => {
          const cls = i === idx ? "cur" : i < idx ? "past" : i === idx + 1 ? "next" : "";
          const dist = Math.abs(i - idx);
          return (
            <p key={i} className={`tv-line ${cls}`} style={{ opacity: i === idx ? 1 : Math.max(0.12, 0.55 - dist * 0.12) }}>
              {l.words && i === idx
                ? l.words.map((w, j) => (
                    <span key={j} className={w.t <= p ? "sung" : ""}>
                      {w.w}{" "}
                    </span>
                  ))
                : l.text || "♪"}
            </p>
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
