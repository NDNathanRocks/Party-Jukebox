import type { CSSProperties } from "react";
import { IconNote } from "./icons";

/** Album art, with a drawn note behind it for songs that have none (or while it loads). */
export function Art({ src, className = "" }: { src?: string | null; className?: string }) {
  return (
    <span className={`art ${className}`} aria-hidden>
      <IconNote />
      {src && (
        <img key={src} src={src} alt="" decoding="async" referrerPolicy="no-referrer" onError={(e) => (e.currentTarget.style.display = "none")} />
      )}
    </span>
  );
}

/** The signature: a record peeking out of its sleeve, turning while the music plays. A new id slides a new one out. */
export function Record({ src, spinning, id, className = "" }: { src?: string | null; spinning: boolean; id: string; className?: string }) {
  return (
    <span className={`record ${className}`} aria-hidden key={id}>
      <span className="record-slide">
        <span className={`record-disc${spinning ? " spin" : ""}`} />
      </span>
      <Art src={src} className="record-sleeve" />
    </span>
  );
}

/** Blank title strips while the first state is on its way: same size as the real ones, so nothing jumps. */
export function StripSkeletons({ n = 5 }: { n?: number }) {
  return (
    <div role="status">
      <span className="sr-only">Loading</span>
      {Array.from({ length: n }, (_, i) => (
        <i key={i} className="strip-skeleton" style={{ "--i": i } as CSSProperties} aria-hidden />
      ))}
    </div>
  );
}

export function Spinner() {
  return <span className="spinner" aria-hidden />;
}
