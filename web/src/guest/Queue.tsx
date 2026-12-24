import { useEffect, useRef } from "react";
import { IconDown, IconUp } from "../shared/icons";
import { fmtTime, plural, whyHere, type Votes } from "../shared/logic";
import { calm, useFlip, useKick } from "../shared/motion";
import type { PartyState, QueueItem, RecentSong } from "../shared/types";
import { Art, Record, StripSkeletons } from "../shared/ui";

interface Props {
  st: PartyState | null;
  /** the server's clock against this phone's */
  offset: number;
  votes: Votes;
  /** the song this guest just added: it drops into the rack */
  fresh: string | null;
  /** it has landed */
  onSettled: () => void;
  onVote: (q: QueueItem, v: number) => void;
  onAdd: () => void;
}

export function QueueView({ st, offset, votes, fresh, onSettled, onVote, onAdd }: Props) {
  const list = useRef<HTMLOListElement>(null);
  const tapped = useRef("");
  // Rows still sliding past each other don't take votes, except the one being tapped: the tap was meant for
  // whatever was there a moment ago.
  const vote: Props["onVote"] = (q, v) => {
    if (q.id !== tapped.current && list.current?.querySelector(`[data-flip="${CSS.escape(q.id)}"][data-moving]`)) return;
    tapped.current = q.id;
    onVote(q, v);
  };
  useFlip(list, st?.queue.map((q) => q.id).join() ?? "");
  const here = !!fresh && !!st?.queue.some((q) => q.id === fresh);
  useEffect(() => {
    if (here) list.current?.querySelector(".fresh")?.scrollIntoView({ block: "center", behavior: calm() ? "auto" : "smooth" });
  }, [here, fresh]);

  if (!st) return <StripSkeletons n={6} />;
  if (!st.queue.length)
    return (
      <>
        <div className="g-empty">
          <Record id="none" spinning={false} />
          <h2>The queue is empty</h2>
          <p>{st.filler_name ? `"${st.filler_name}" keeps playing until someone adds a song.` : "Be the first to add a song."}</p>
          <button className="btn" onClick={onAdd}>
            Add a song
          </button>
        </div>
        <RecentList recent={st.recent} offset={offset} />
      </>
    );
  const mins = Math.round(st.queue.reduce((s, q) => s + (q.duration || 0), 0) / 60);
  return (
    <>
      <div className="g-head">
        <h2>Up next</h2>
        <span>
          {plural(st.queue.length, "song")}, {mins < 100 ? `${mins} min` : `${Math.floor(mins / 60)} h ${mins % 60} min`}
        </span>
      </div>
      {st.queue.length > 1 && <p className="g-hint">Votes decide the order, and everyone gets a turn.</p>}
      <ol className="strips" ref={list} onAnimationEnd={(e) => e.animationName === "settle" && onSettled()}>
        {st.queue.map((q, i) => (
          <QueueStrip key={q.id} q={q} pos={i + 1} my={votes[q.id]?.value ?? q.my_vote ?? 0} fresh={q.id === fresh} canDown={st.rules.allow_downvotes} note={whyHere(st.queue, i)} onVote={vote} />
        ))}
      </ol>
      <RecentList recent={st.recent} offset={offset} />
    </>
  );
}

function QueueStrip({ q, pos, my, fresh, canDown, note, onVote }: { q: QueueItem; pos: number; my: number; fresh: boolean; canDown: boolean; note: string; onVote: Props["onVote"] }) {
  const score = q.score - (q.my_vote ?? 0) + my;
  const fixed = q.locked || q.filler;
  const count = useRef<HTMLSpanElement>(null);
  useKick(count, score, { transform: "translateY(35%)", opacity: 0 });
  const who = q.mine ? "you" : q.added_by;
  return (
    <li data-flip={q.id} className={`strip${q.locked ? " lit" : ""}${q.filler ? " house" : ""}${fresh ? " fresh" : ""}`}>
      <span className="strip-art">
        <Art src={q.thumbnail} />
        <b className="strip-pos">{pos}</b>
      </span>
      <div className="strip-text">
        <div className="strip-title">{q.title}</div>
        <div className="strip-sub">
          {who && (
            <>
              <b>{who}</b>
              {note || q.artist ? " · " : ""}
            </>
          )}
          {note ? <span className="strip-why">{note}</span> : q.artist}
          {!who && q.filler && " · party playlist"}
        </div>
      </div>
      {fixed ? (
        <span className="strip-end">
          {q.locked && <b>Next</b>}
          {q.duration ? fmtTime(q.duration) : null}
        </span>
      ) : (
        <div className="keys" role="group" aria-label={`Vote on ${q.title}`}>
          <button className={`key up${my === 1 ? " on" : ""}`} onClick={() => onVote(q, 1)} aria-pressed={my === 1} aria-label={`Vote up. Score ${score}`}>
            <IconUp size={20} />
            <span ref={count}>{score}</span>
          </button>
          {canDown && (
            <button className={`key down${my === -1 ? " on" : ""}`} onClick={() => onVote(q, -1)} aria-pressed={my === -1} aria-label="Vote down">
              <IconDown size={20} />
            </button>
          )}
        </div>
      )}
    </li>
  );
}

/** The last few songs, newest first: answers "what was that song?" and explains "played recently". */
function RecentList({ recent, offset }: { recent?: RecentSong[]; offset: number }) {
  if (!recent?.length) return null;
  const ago = (t: number) => {
    const m = Math.max(0, Math.round((Date.now() / 1000 + offset - t) / 60));
    return m < 1 ? "just now" : `${m} min ago`;
  };
  return (
    <details className="g-recent">
      <summary>
        <IconDown size={18} />
        Just played
      </summary>
      <ul className="strips">
        {recent.map((r) => (
          <li key={`${r.video_id}-${r.played_at}`} className="strip house">
            <span className="strip-art">
              <Art src={r.thumbnail} />
            </span>
            <div className="strip-text">
              <div className="strip-title">{r.title}</div>
              <div className="strip-sub">
                {r.artist}
                {r.added_by ? ` · ${r.added_by}` : r.source === "filler" ? " · party playlist" : ""}
              </div>
            </div>
            <span className="strip-end">{ago(r.played_at)}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}
