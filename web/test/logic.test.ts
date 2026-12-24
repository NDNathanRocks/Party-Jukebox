import assert from "node:assert/strict";
import { test } from "node:test";
import { LINK_RE, addToCard, etaLabel, etaMinutes, fmtTime, names, plural, positionAt, settleVotes, whyHere } from "../src/shared/logic.ts";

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
