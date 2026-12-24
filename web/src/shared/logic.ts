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

/** Reactions on the TV. The same emoji from several people becomes one that grows and counts; different ones take
 * turns in two columns, far enough apart that none covers another, however hard the room taps. */
export interface Burst {
  id: number;
  emoji: string;
  who: string[];
  n: number;
  col: 0 | 1;
  /** when it takes off (ms): later than now if its column is busy */
  start: number;
}
export const BURST_MS = 4200;
const JOIN_MS = 1600; // later than this it's too far up to join
const GAP_MS = 950;
const BURSTS_MAX = 8;
export function addReaction(list: Burst[], emoji: string, by: string, now: number): Burst[] {
  const up = list.filter((b) => now - b.start < BURST_MS);
  const same = up.findIndex((b) => b.emoji === emoji && now - b.start < JOIN_MS);
  if (same >= 0) return up.map((b, i) => (i === same ? { ...b, n: b.n + 1, who: by && !b.who.includes(by) ? [...b.who, by] : b.who } : b));
  if (up.length >= BURSTS_MAX) return up;
  const free = ([0, 1] as const).map((col) => Math.max(now, ...up.filter((b) => b.col === col).map((b) => b.start + GAP_MS)));
  const col = free[0] < free[1] || (free[0] === free[1] && up[up.length - 1]?.col !== 0) ? 0 : 1;
  return [...up, { id: (list[list.length - 1]?.id ?? 0) + 1, emoji, who: by ? [by] : [], n: 1, col, start: free[col] }];
}

/** What came of the songs picked from a playlist that didn't make it: every one is named, with its reason. */
const WHY: Record<string, string> = {
  duplicate_queued: "already in the queue",
  duplicate_playing: "playing now",
  duplicate_recent: "played not long ago",
  too_long: "too long",
  live: "a live stream",
  limit: "over your limit",
  queue_full: "the queue is full",
  muted: "your requests are paused",
  adds_paused: "requests are paused",
};
export function leftOut(songs: { title: string; code?: string }[]): string {
  return `Left out: ${songs.map((s) => `${s.title} (${WHY[s.code ?? ""] ?? "couldn't be added"})`).join(", ")}.`;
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
