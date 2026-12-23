import { useEffect, useRef } from "react";

const W = 64;
const H = 36;
const FADE = 1400;

/** The album art as a soft glow behind everything. It is painted once, onto a tiny canvas that the screen stretches:
 * the stretching is the blur. A CSS blur this size is worked out again on every frame of a cross-fade, and that made
 * the busiest moment of the night, a song change, stutter on ordinary PC graphics. */
export function Ambient({ src }: { src?: string | null }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const retire = (keep?: Element) => {
      for (const old of Array.from(el.children)) {
        if (old === keep || old.classList.contains("out")) continue;
        old.classList.add("out");
        setTimeout(() => old.remove(), FADE);
      }
    };
    if (!src) return retire();
    const img = new Image();
    img.referrerPolicy = "no-referrer";
    let live = true;
    img.onload = () => {
      const c = document.createElement("canvas");
      c.width = W;
      c.height = H;
      const g = c.getContext("2d");
      if (!live || !g) return;
      // cover the canvas, a little oversized so the blur's soft edge stays off-screen
      const k = Math.max(W / img.width, H / img.height) * 1.15;
      g.filter = "blur(3px) saturate(1.2)"; // a browser without canvas filters still gets the stretch's softness
      g.drawImage(img, (W - img.width * k) / 2, (H - img.height * k) / 2, img.width * k, img.height * k);
      g.filter = "none";
      g.fillStyle = "rgba(0, 0, 0, 0.45)";
      g.fillRect(0, 0, W, H);
      el.append(c);
      retire(c);
    };
    img.onerror = () => live && retire();
    img.src = src;
    return () => {
      live = false;
    };
  }, [src]);
  return <div className="tv-ambient" ref={box} aria-hidden />;
}
