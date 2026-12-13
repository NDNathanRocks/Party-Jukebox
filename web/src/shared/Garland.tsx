// A strand of warm string lights hanging across the top of the screen.
import { useMemo } from "react";

const COLORS = ["#F2C14E", "#C8473D", "#FFE9B8", "#7FB58F"];

export function Garland({ count = 18, twinkle = false, height = 46 }: { count?: number; twinkle?: boolean; height?: number }) {
  const width = 1000;
  const bulbs = useMemo(() => {
    const out = [];
    const sag = height * 0.45;
    const swags = Math.max(3, Math.round(count / 5));
    for (let i = 0; i < count; i++) {
      const x = ((i + 0.5) / count) * width;
      const phase = ((x / width) * swags) % 1;
      const y = 6 + Math.sin(phase * Math.PI) * sag;
      out.push({
        x,
        y,
        color: COLORS[i % COLORS.length],
        delay: `${((i * 37) % 23) / 4}s`,
        dur: `${4 + ((i * 13) % 5)}s`,
        tilt: ((i * 7) % 11) - 5,
      });
    }
    let d = "M0 6";
    for (let s = 0; s < swags; s++) {
      const x0 = (s / swags) * width;
      const x1 = ((s + 1) / swags) * width;
      d += ` Q${(x0 + x1) / 2} ${6 + sag * 2} ${x1} 6`;
    }
    return { out, d };
  }, [count, height]);

  return (
    <svg className={`garland${twinkle ? " twinkle" : ""}`} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden>
      <path d={bulbs.d} vectorEffect="non-scaling-stroke" />
      {bulbs.out.map((b, i) => (
        <g key={i} className="bulb" style={{ ["--delay" as any]: b.delay, ["--dur" as any]: b.dur }} transform={`rotate(${b.tilt} ${b.x} ${b.y})`}>
          <ellipse className="glow" cx={b.x} cy={b.y + 9} rx={7} ry={9} fill={b.color} />
          <rect x={b.x - 2.2} y={b.y} width={4.4} height={4} rx={1} fill="#2a3a30" />
          <ellipse cx={b.x} cy={b.y + 9} rx={3.6} ry={5.4} fill={b.color} />
        </g>
      ))}
    </svg>
  );
}
