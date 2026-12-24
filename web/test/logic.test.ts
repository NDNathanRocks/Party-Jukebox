import assert from "node:assert/strict";
import { test } from "node:test";
import { BURST_MS, LINK_RE, addReaction, addToCard, etaLabel, etaMinutes, fmtTime, leftOut, names, type Burst, plural, positionAt, settleVotes, whyHere } from "../src/shared/logic.ts";

test("times read like a player's", () => {
  assert.equal(fmtTime(65.9), "1:05");
  assert.equal(fmtTime(-3), "0:00");
  assert.equal(fmtTime(Number.NaN), "0:00");
});

test("position moves on while playing and stands still when paused", () => {
  assert.equal(positionAt({ position: 10, position_at: 100, is_playing: true }, 105), 15);
  assert.equal(positionAt({ position: 10, position_at: 100, is_playing: false }, 105), 10);
  assert.equal(positionAt({ position: 10, position_at: 100, is_playing: true }, 90), 10); // clock slightly behind
  assert.equal(positionAt(null, 5), 0);
});

test("the wait is what's left of this song plus everything ahead", () => {
  const st = { now_playing: { duration: 200, position: 80, position_at: 0, is_playing: false }, queue: [{ duration: 180 }, { duration: 240 }] } as never;
  assert.equal(etaMinutes(st, 0, 0), 2);
  assert.equal(etaMinutes(st, 1, 0), 5);
  assert.equal(etaLabel(0.4), "Plays in under a minute");
  assert.equal(etaLabel(5.2), "Plays in about 5 min");
});

test("a tapped vote holds until the server agrees, then lets go", () => {
  const mine = { a: { value: 1, at: 1000 } };
  assert.equal(settleVotes(mine, [{ id: "a", my_vote: 0 }], 1200), mine); // someone else's update: no flicker
  assert.deepEqual(settleVotes(mine, [{ id: "a", my_vote: 1 }], 1200), {});
  assert.deepEqual(settleVotes(mine, [{ id: "a", my_vote: 0 }], 9000), {}); // never agreed: the server wins
  assert.deepEqual(settleVotes(mine, [], 1200), {}); // played or removed
});

test("links are told apart from searches", () => {
  assert.ok(LINK_RE.test("listen https://open.spotify.com/track/abc"));
  assert.ok(LINK_RE.test("spotify:track:abc"));
  assert.ok(!LINK_RE.test("dancing queen"));
});

test("plurals", () => {
  assert.equal(plural(1, "song"), "1 song");
  assert.equal(plural(0, "song"), "0 songs");
  assert.equal(plural(2, "song needs", "songs need"), "2 songs need");
});

test("a burst of new songs shares one card on the TV", () => {
  let c = addToCard(null, "Ana", "Toxic");
  assert.deepEqual(c, { n: 1, who: ["Ana"], title: "Toxic" });
  c = addToCard(c, "Ana", "Africa");
  assert.deepEqual(c, { n: 2, who: ["Ana"], title: "Africa" });
  c = addToCard(addToCard(c, "Ben", "Valerie"), "Cleo", "Wannabe");
  assert.equal(c.n, 4);
  assert.equal(names(c.who), "Ana and 2 others");
  assert.equal(names(["Ana", "Ben"]), "Ana and Ben");
});

test("a song that isn't where its votes would put it says why", () => {
  const q = (added_by: string, score: number, more = {}) => ({ added_by, score, ...more }) as never;
  const queue = [q("Ana", 0, { locked: true }), q("Ben", 2), q("Cleo", 1, { mine: true }), q("Ana", 3), q("Dora", 1), q("", 9, { filler: true })];
  assert.equal(whyHere(queue, 0), ""); // already next
  assert.equal(whyHere(queue, 1), ""); // more votes than what follows
  assert.equal(whyHere(queue, 3), "after your turn");
  assert.equal(whyHere([queue[0], queue[1], queue[3]], 2), "after Ben's turn");
  assert.equal(whyHere(queue, 4), ""); // a tie: the earlier add goes first
  assert.equal(whyHere(queue, 5), "");
  const moved = [q("Ben", 0, { pinned: true }), q("Ana", 3)];
  assert.deepEqual([whyHere(moved, 0), whyHere(moved, 1)], ["moved up by the host", ""]);
});

test("a room full of reactions never piles up", () => {
  let list: Burst[] = [];
  const people = ["Ana", "Ben", "Cleo", "Dan"];
  for (let i = 0; i < 40; i++) list = addReaction(list, ["a", "b", "c", "d", "e", "f"][i % 6], people[i % 4], 1000 + i * 25);
  assert.equal(list.reduce((n, b) => n + b.n, 0), 40); // every tap counts
  assert.equal(list.length, 6);
  for (const col of [0, 1]) {
    const starts = list.filter((b) => b.col === col).map((b) => b.start);
    for (let i = 1; i < starts.length; i++) assert.ok(starts[i] - starts[i - 1] >= 950);
  }
  assert.deepEqual(addReaction(list, "a", "Ana", 1000 + BURST_MS * 3).map((b) => b.n), [1]); // the old ones are gone
  const later = addReaction(addReaction([], "a", "Ana", 0), "a", "Ana", 3000);
  assert.deepEqual(later.map((b) => b.n), [1, 1]); // too far up to join
});

test("every song left out is named, with the reason", () => {
  assert.equal(
    leftOut([{ title: "Feliz Navidad", code: "duplicate_queued" }, { title: "Last Christmas", code: "duplicate_recent" }, { title: "X" }]),
    "Left out: Feliz Navidad (already in the queue), Last Christmas (played not long ago), X (couldn't be added).",
  );
});
