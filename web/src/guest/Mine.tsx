import { useRef, useState } from "react";
import { api, saveGuest, type GuestIdentity } from "../shared/api";
import { useTick } from "../shared/hooks";
import { serverNow } from "../shared/live";
import { etaLabel, etaMinutes } from "../shared/logic";
import { useFlip } from "../shared/motion";
import type { PartyState, QueueItem } from "../shared/types";
import { Art, Record, StripSkeletons } from "../shared/ui";
import type { Say } from "./Guest";

interface Props {
  st: PartyState | null;
  offset: number;
  onErr: (e: unknown) => void;
  say: Say;
  onAdd: () => void;
  me: GuestIdentity;
  onRename: (g: GuestIdentity) => void;
}

export function MineView({ st, offset, onErr, say, onAdd, me, onRename }: Props) {
  useTick(15000); // keep the "plays in" times fresh
  const [busy, setBusy] = useState<string | null>(null);
  const remove = async (q: QueueItem) => {
    setBusy(q.id);
    try {
      await api("/api/remove", { body: { item_id: q.id } });
      say(`Removed "${q.title}".`, "ok", {
        undo: () => void api("/api/undo_remove", { body: { item_id: q.id } }).catch(onErr),
      });
    } catch (e) {
      onErr(e);
    } finally {
      setBusy(null);
    }
  };
  const mine = st?.queue.flatMap((q, i) => (q.mine ? [{ q, i }] : [])) ?? [];
  const list = useRef<HTMLUListElement>(null);
  useFlip(list, mine.map(({ q }) => q.id).join());
  const on = st?.now_playing?.mine ? st.now_playing : null;
  return (
    <>
      <Name me={me} onErr={onErr} onRename={onRename} />
      {on && (
        <div className="strip lit g-mine-on">
          <span className="strip-art">
            <Art src={on.thumbnail} />
          </span>
          <div className="strip-text">
            <div className="strip-title">{on.title}</div>
            <div className="strip-sub">
              <b>Playing now</b>
            </div>
          </div>
        </div>
      )}
      {!st ? (
        <StripSkeletons n={3} />
      ) : !mine.length && on ? (
        <button className="btn ghost g-wide" onClick={onAdd}>
          Add another song
        </button>
      ) : !mine.length ? (
        <div className="g-empty">
          <Record id="none" spinning={false} />
          <h2>No songs waiting</h2>
          <p>Songs you add show up here until they play.</p>
          <button className="btn" onClick={onAdd}>
            Add a song
          </button>
        </div>
      ) : (
        <>
          <ul className="strips" ref={list}>
            {mine.map(({ q, i }) => (
              <li key={q.id} data-flip={q.id} className={`strip${q.locked ? " lit" : ""}`}>
                <span className="strip-art">
                  <Art src={q.thumbnail} />
                  <b className="strip-pos">{i + 1}</b>
                </span>
                <div className="strip-text">
                  <div className="strip-title">{q.title}</div>
                  <div className="strip-sub">
                    <b>{etaLabel(etaMinutes(st, i, serverNow(offset)))}</b>
                  </div>
                </div>
                {q.locked ? (
                  <span className="strip-end">
                    <b>Next</b>
                  </span>
                ) : (
                  <button className="key word" onClick={() => remove(q)} disabled={busy === q.id} aria-label={`Remove ${q.title}`}>
                    Remove
                  </button>
                )}
              </li>
            ))}
          </ul>
          <p className="g-hint">Times are a guess: votes can move songs up or down.</p>
        </>
      )}
    </>
  );
}

function Name({ me, onErr, onRename }: Pick<Props, "me" | "onErr" | "onRename">) {
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!draft?.trim()) return;
    setBusy(true);
    try {
      const g = await api<GuestIdentity>("/api/join", { body: { name: draft.trim(), guest_id: me.guest_id } });
      saveGuest(g);
      onRename(g);
      setDraft(null);
    } catch (x) {
      onErr(x);
    } finally {
      setBusy(false);
    }
  };
  if (draft === null)
    return (
      <div className="g-me">
        <span>
          You're <b>{me.name}</b>
        </span>
        <button className="g-link" onClick={() => setDraft(me.name)}>
          Change name
        </button>
      </div>
    );
  return (
    <form className="g-me" onSubmit={save}>
      <input className="field" aria-label="Your name" value={draft} maxLength={24} autoFocus onFocus={(e) => e.target.select()} onKeyDown={(e) => e.key === "Escape" && setDraft(null)} onChange={(e) => setDraft(e.target.value)} />
      <button className="btn" disabled={busy || !draft.trim()}>
        Save
      </button>
      <button type="button" className="g-link" onClick={() => setDraft(null)}>
        Cancel
      </button>
    </form>
  );
}
