// Small pure rules used by the pages (tested in test/logic.test.ts).
import type { PartyState, QueueItem } from "./types";

export function fmtTime(s: number): string {
  if (!Number.isFinite(s) || s < 0) s = 0;
  return `${Math.floor(s / 60)}:${Math.floor(s % 60)
    .toString()
    .padStart(2, "0")}`;
}

/** Estimated playback position (seconds) right now, from the last report. */
export function positionAt(p: { position: number; position_at: number; is_playing: boolean } | null | undefined, now: number): number {
  if (!p) return 0;
  return p.is_playing ? p.position + Math.max(0, now - p.position_at) : p.position;
}

/** Minutes until queue entry `idx` starts: what's left of this song plus everything ahead of it. */
export function etaMinutes(st: Pick<PartyState, "now_playing" | "queue">, idx: number, now: number): number {
  const np = st.now_playing;
  let secs = np ? Math.max(0, (np.duration || 0) - positionAt(np, now)) : 0;
  for (let i = 0; i < idx; i++) secs += st.queue[i]?.duration || 0;
  return secs / 60;
}

export function etaLabel(min: number): string {
  return min < 1 ? "Plays in under a minute" : `Plays in about ${Math.round(min)} min`;
}

export type Votes = Record<string, { value: number; at: number }>;

/** A tapped vote shows at once and stays until the server agrees. Other people's changes arriving in between
 * must not flick it back; after a few seconds the server's word wins regardless. */
export function settleVotes(mine: Votes, queue: Pick<QueueItem, "id" | "my_vote">[], now: number): Votes {
  const keep: Votes = {};
  let changed = false;
  for (const [id, v] of Object.entries(mine)) {
    const q = queue.find((x) => x.id === id);
    if (q && (q.my_vote ?? 0) !== v.value && now - v.at < 6000) keep[id] = v;
    else changed = true;
  }
  return changed ? keep : mine;
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** Everything a phone might paste that we can look up directly. */
export const LINK_RE = /(https?:\/\/\S+|spotify:(track|playlist|album):\w+)/i;

/** What the TV says about new songs: one card at a time, and a burst of adds shares it. */
export interface AddedCard {
  n: number;
  who: string[];
  title: string;
}
export function addToCard(card: AddedCard | null, by: string, title: string): AddedCard {
  if (!card) return { n: 1, who: [by], title };
  return { n: card.n + 1, who: card.who.includes(by) ? card.who : [...card.who, by], title };
}
export function names(who: string[]): string {
  if (who.length < 3) return who.join(" and ");
  return `${who[0]} and ${who.length - 1} others`;
}

/** Why a song waits below one with fewer votes: everyone gets a turn. Returns the song that goes first. */
function waitsFor(queue: QueueItem[], i: number): QueueItem | null {
  const free = (q: QueueItem) => !q.locked && !q.filler && !q.pinned;
  if (!free(queue[i])) return null;
  for (let j = i - 1; j >= 0; j--) if (free(queue[j]) && queue[j].score < queue[i].score) return queue[j];
  return null;
}
/** The reason a row isn't where its votes would put it, if there is one. */
export function whyHere(queue: QueueItem[], i: number): string {
  if (queue[i].pinned && !queue[i].locked) return "moved up by the host";
  const first = waitsFor(queue, i);
  return !first ? "" : first.mine ? "after your turn" : `after ${first.added_by ?? "someone"}'s turn`;
}
