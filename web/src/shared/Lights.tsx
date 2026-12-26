// The row of marquee lamps along the top of the cabinet.
export function Lights({ count = 18, chase = false }: { count?: number; chase?: boolean }) {
  // The lamps never change. Their glow is a second row, in three groups whose opacity animates in turn, so the
  // light runs along the row: 3 animated layers, and nothing is ever repainted.
  const at = (i: number) => ({ left: `${((i + 0.5) / count) * 100}%` });
  const lamps = Array.from({ length: count }, (_, i) => i);
  return (
    <div className={`lights${chase ? " chase" : ""}`} aria-hidden>
      {lamps.map((i) => (
        <i key={i} className="lamp" style={at(i)} />
      ))}
      {[0, 1, 2].map((g) => (
        <span key={g} className={`glows g${g}`}>
          {lamps
            .filter((i) => i % 3 === g)
            .map((i) => (
              <i key={i} className="glow" style={at(i)} />
            ))}
        </span>
      ))}
    </div>
  );
}
