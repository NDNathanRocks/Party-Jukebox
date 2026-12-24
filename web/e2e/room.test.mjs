// Three friends and a TV, from an empty party: what the room does together.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { startParty } from "./party.mjs";

let party;
before(async () => (party = await startParty("--empty")));
after(() => party?.stop());

test("a room reacting together makes one big moment on the TV, and a vote to skip is explained", async () => {
  const [tv, ...room] = await Promise.all([party.open("/tv", { width: 1920, height: 1080 }), party.guest("Abe"), party.guest("Bea"), party.guest("Cy")]);
  const [abe, bea] = room;
  for (const song of ["Toxic", "Africa"]) {
    await abe.getByRole("button", { name: /Add a song/ }).first().click();
    await abe.getByRole("searchbox").fill(song);
    await abe.getByRole("button", { name: `Add ${song} by` }).click();
    await tv.locator(".tv-toast", { hasText: song }).waitFor();
  }
  await abe.locator(".strip.house", { hasText: "Africa" }).waitFor(); // the second time, the page stays with the search
  await tv.locator(".tv-np-title", { hasText: "Toxic" }).waitFor();

  await abe.getByRole("button", { name: /^Queue/ }).click();
  await Promise.all(room.map((p) => p.getByRole("button", { name: /confetti/ }).click()));
  await tv.locator(".tv-floater.room", { hasText: "\u00d73" }).waitFor();
  assert.equal(await tv.locator(".tv-floater").count(), 1);

  await bea.locator(".g-skip").click();
  await tv.getByText("1 of 2 want to skip").waitFor();
  await room[2].locator(".g-skip").click();
  await tv.locator(".tv-toast", { hasText: "The room voted to skip" }).getByText("Toxic").waitFor();
  await bea.getByText('The room voted to skip "Toxic".').waitFor();
  await tv.locator(".tv-np-title", { hasText: "Africa" }).waitFor();
  assert.deepEqual(party.problems, []);
});
