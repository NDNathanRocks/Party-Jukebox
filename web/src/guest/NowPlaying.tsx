import { useState } from "react";
import { api } from "../shared/api";
import { useTick } from "../shared/hooks";
import { IconPause } from "../shared/icons";
import { estPosition } from "../shared/live";
import { fmtTime } from "../shared/logic";
import type { PartyState } from "../shared/types";
import { Record } from "../shared/ui";
import type { Say } from "./Guest";

export function NowPlaying({ st, offset, onErr, say }: { st: PartyState | null; offset: number; onErr: (e: unknown) => void; say: Say }) {
  useTick(1000);
  const [busy, setBusy] = useState(false);
  const np = st?.now_playing;
  if (!st)
    return (
      // the same shape as the real thing, so nothing jumps when it arrives
      <>
        <div className="g-np g-wait" aria-hidden>
          <Record id="wait" spinning={false} />
          <div className="g-np-text">
            <i />
            <i />
          </div>
        </div>
        <div className="g-react g-wait" aria-hidden>
          {REACTIONS.map(([e]) => (
            <i key={e} className="g-react-btn" />
          ))}
        </div>
      </>
    );
  if (!np)
    return (
      <div className="g-np">
        <Record id="none" spinning={false} />
        <div className="g-np-text">
          <h2 className="g-np-title">Nothing playing yet</h2>
          <p className="g-np-sub">Add the first song and get things going.</p>
        </div>
      </div>
    );
  const pos = Math.min(estPosition(np, offset), np.duration || 0);
  const skip = async () => {
    setBusy(true);
    try {
      const r = await api<{ skipped: boolean; pending?: boolean; message?: string }>("/api/skip", {
        body: { on: !np.i_voted_skip, video_id: np.video_id },
        timeout: 30000,
      });
      if (r.skipped) say("Skipped. On to the next one!");
      else if (r.message) say(r.message, r.pending ? "ok" : "warn");
    } catch (e) {
      onErr(e);
    } finally {
      setBusy(false);
    }
  };
  const byHost = !!st.player.host_paused;
  const over = !!np.duration && np.position >= np.duration - 2; // run out, not paused
  const paused = byHost || (!np.is_playing && !over && st.player.player);
  const share = np.skip_needed ? Math.min(1, np.skip_votes / np.skip_needed) : 0;
  return (
    <div className="g-np">
      <Record id={np.video_id ?? np.title} src={np.thumbnail} spinning={np.is_playing} />
      <div className="g-np-text g-np-new" key={np.video_id}>
        <h2 className={`g-np-title${np.title.length > 20 ? " long" : ""}`}>{np.title}</h2>
        <p className="g-np-sub">{byHost ? "Paused by the host" : np.artist}</p>
        {np.added_by && <p className="g-by">{np.mine ? "Your pick" : `${np.added_by}'s pick`}</p>}
      </div>
      <button
        className={`g-skip${paused ? " paused" : np.i_voted_skip ? " on" : ""}`}
        onClick={skip}
        aria-busy={busy}
        disabled={busy || paused}
        aria-pressed={np.i_voted_skip}
      >
        {paused ? (
          <>
            <IconPause size={22} />
            <small>Paused</small>
          </>
        ) : (
          <>
            <i style={{ transform: `scaleX(${share})` }} />
            <span>Skip</span>
            <small>
              {np.skip_votes} of {np.skip_needed}
            </small>
            <span className="sr-only">votes</span>
          </>
        )}
      </button>
      <div className="g-progress">
        <span className="sr-only">
          {fmtTime(pos)} of {fmtTime(np.duration)}
        </span>
        <i key={np.video_id} style={{ transform: `scaleX(${np.duration ? pos / np.duration : 0})` }} />
      </div>
    </div>
  );
}

const REACTIONS: [string, string][] = [
  ["🔥", "fire"],
  ["❤️", "a heart"],
  ["🎉", "confetti"],
  ["😂", "laughter"],
  ["👏", "applause"],
  ["🎄", "a Christmas tree"],
];

/** Emoji that float up on the TV. */
export function Reactions({ onErr }: { onErr: (e: unknown) => void }) {
  const [pops, setPops] = useState<{ e: string; id: number }[]>([]);
  const send = async (emoji: string) => {
    const id = Date.now() + Math.random();
    setPops((p) => [...p.slice(-7), { e: emoji, id }]);
    setTimeout(() => setPops((p) => p.filter((x) => x.id !== id)), 900);
    try {
      await api("/api/react", { body: { emoji } });
    } catch (e) {
      onErr(e);
    }
  };
  return (
    <div className="g-react" role="group" aria-label="Send a reaction to the TV">
      {REACTIONS.map(([e, name]) => (
        <button key={e} className="g-react-btn" onClick={() => send(e)} aria-label={`Send ${name} to the TV`}>
          <span>{e}</span>
          {pops
            .filter((p) => p.e === e)
            .map((p) => (
              <span key={p.id} className="g-react-pop" aria-hidden>
                {e}
              </span>
            ))}
        </button>
      ))}
    </div>
  );
}
