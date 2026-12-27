// The core flows, in a real browser, with several devices at once.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { startParty, titles, until } from "./party.mjs";

let party;
before(async () => (party = await startParty()));
after(() => party?.stop());

test("a guest joins, finds a song, adds it and sees it in the queue; the TV hears about it", async () => {
  const tv = await party.open("/tv", { width: 1920, height: 1080 });
  await tv.getByText("Scan to add a song").waitFor();
  const farah = await party.guest("Farah");
  await farah.getByRole("button", { name: "Add a song" }).click();
  await farah.getByRole("searchbox").fill("toxic");
  await farah.getByRole("button", { name: /^Add Toxic by/ }).click();
  await farah.locator(".strip.fresh", { hasText: "Toxic" }).waitFor();
  await tv.locator(".tv-toast", { hasText: "Toxic" }).waitFor();
  await farah.getByRole("button", { name: /My songs/ }).click();
  await farah.getByText(/Plays in about \d+ min/).waitFor();
  await farah.getByRole("button", { name: "Remove Toxic" }).click();
  await farah.getByRole("heading", { name: "No songs waiting" }).waitFor();
});

test("votes from two phones reorder everyone's queue, the TV's too", async () => {
  const [gus, hana, tv] = await Promise.all([party.guest("Gus"), party.guest("Hana"), party.open("/tv", { width: 1920, height: 1080 })]);
  const song = (await titles(gus)).at(-1);
  const up = (p) => p.locator(".strip", { hasText: song }).getByRole("button", { name: /Vote up/ });
  const was = (await titles(gus)).indexOf(song);
  await Promise.all([up(gus).click(), up(hana).click()]);
  await until("the song to move up", async () => (await titles(gus)).indexOf(song) < was);
  await until("both votes to count", async () => (await up(hana).innerText()).trim() === "2");
  assert.equal(await up(gus).getAttribute("aria-pressed"), "true");
  await until("the TV to agree", async () => (await titles(tv)).join() === (await titles(gus)).slice(0, 5).join());
  await up(gus).click(); // a second tap takes it back
  await until("the vote to be taken back", async () => (await up(hana).innerText()).trim() === "1");
});

test("a phone that drops out mid-party says so, keeps its queue, and catches up", async () => {
  const [ivy, jo] = await Promise.all([party.guest("Ivy"), party.guest("Jo")]);
  await ivy.context().setOffline(true);
  await ivy.getByText("No connection. This is the queue as we last saw it.").waitFor();
  assert.ok((await titles(ivy)).length > 3);
  const song = (await titles(jo))[3];
  const down = jo.locator(".strip", { hasText: song }).getByRole("button", { name: "Vote down" });
  await down.click();
  await until("Jo's vote", async () => (await down.getAttribute("aria-pressed")) === "true");
  await ivy.locator(".strip .key.up").first().click();
  await ivy.getByText("That didn't go through.").waitFor();
  await ivy.context().setOffline(false);
  await ivy.getByText("No connection.").waitFor({ state: "detached" });
  assert.equal(await ivy.getByText("That didn't go through.").count(), 0);
  await until("Ivy to catch up", async () => (await titles(ivy)).join() === (await titles(jo)).join());
});

test("a server restart keeps the queue, the guests and whose song is whose", async () => {
  const kim = await party.guest("Kim");
  await kim.getByRole("button", { name: "Add a song" }).click();
  await kim.getByRole("searchbox").fill("valerie");
  await kim.getByRole("button", { name: /^Add Valerie by/ }).click();
  await kim.locator(".strip", { hasText: "Valerie" }).getByText("you").waitFor();
  const had = (await titles(kim)).toSorted();
  await kim.waitForTimeout(500); // "Added" means it survives: the backup follows at once
  await party.do("restart");
  await until("the party to come back", async () => (await titles(kim)).toSorted().join() === had.join(), 20_000);
  await kim.locator(".strip", { hasText: "Valerie" }).getByText("you").waitFor();
});

test("a phone that gets back before the party PC is still itself, and doesn't keep asking", async () => {
  const max = await party.guest("Max");
  let joins = 0;
  max.on("request", (r) => r.url().endsWith("/api/join") && joins++);
  await party.do("agent off");
  await party.do("restart");
  await until("Max to get back in", () => joins > 0, 15_000);
  for (const name of ["Una", "Vic"]) {
    await max.waitForTimeout(3300);
    await party.guest(name); // news for everyone: Max's phone used to hear "who are you?" and ask again
  }
  await max.waitForTimeout(500);
  assert.equal(joins, 1);
  await party.do("agent on");
  await until("the party to come back", async () => (await titles(max)).length > 3, 20_000);
  await max.locator(".strip .key.up").last().click();
  await until("Max's vote to stick", async () => (await max.locator(".strip .key.up.on").count()) === 1);
});

test("a vote moves only the songs that change places", async () => {
  const ned = await party.guest("Ned");
  await ned.waitForTimeout(500); // the page's own entrance is over
  const song = (await titles(ned)).at(-1);
  await ned.evaluate(() => {
    window.jumps = [];
    const look = () => {
      for (const el of document.querySelectorAll("[data-flip]")) {
        const y = new DOMMatrixReadOnly(getComputedStyle(el).transform).m42;
        if (Math.abs(y) > 1) window.jumps.push([el.querySelector(".strip-title").textContent, y]);
      }
      requestAnimationFrame(look);
    };
    look();
  });
  const first = (await titles(ned))[0];
  await ned.locator(".strip", { hasText: song }).getByRole("button", { name: /Vote up/ }).click();
  await until("the songs to glide", () => ned.evaluate(() => window.jumps.length > 3));
  await ned.waitForTimeout(700);
  const now = await titles(ned);
  const jumps = await ned.evaluate(() => window.jumps);
  if (now[0] === first) assert.ok(!jumps.some(([t]) => t === first), "the top song didn't change place, so it must not move");
  const up = jumps.filter(([t]) => t === song);
  assert.ok(up.length && up.every(([, y]) => y > 0), "the song that was voted up comes from below");
});

test("your own new song makes its entrance once, however often it moves", async () => {
  const pia = await party.guest("Pia");
  await pia.getByRole("button", { name: "Add a song" }).click();
  await pia.getByRole("searchbox").fill("espresso");
  await pia.getByRole("button", { name: /^Add Espresso by/ }).click();
  await pia.locator(".strip.fresh", { hasText: "Espresso" }).waitFor();
  await pia.locator(".strip.fresh").waitFor({ state: "detached" });
  await pia.getByRole("button", { name: "Add a song" }).click();
  assert.equal(await pia.getByRole("searchbox").inputValue(), "espresso"); // the search is still there
  await pia.locator(".strip.house", { hasText: "Espresso" }).getByText("In the queue").waitFor();
  await pia.getByRole("button", { name: "Queue", exact: false }).first().click();
  const mine = pia.locator(".strip", { hasText: "Espresso" });
  await mine.getByRole("button", { name: /Vote up/ }).click();
  await pia.waitForTimeout(900);
  await pia.evaluate(() => {
    window.low = 1;
    const look = () => {
      for (const el of document.querySelectorAll("[data-flip]")) window.low = Math.min(window.low, +getComputedStyle(el).opacity);
      requestAnimationFrame(look);
    };
    look();
  });
  const at = async () => (await titles(pia)).findIndex((t) => t === "Espresso");
  const was = await at();
  await mine.getByRole("button", { name: "Vote down" }).click();
  await until("it to move down", async () => (await at()) > was);
  await pia.waitForTimeout(700);
  assert.equal(await pia.evaluate(() => window.low), 1);
});

test("a burst of new songs gets one card on the TV", async () => {
  const [tv, quin, rae] = await Promise.all([party.open("/tv", { width: 1920, height: 1080 }), party.guest("Quin"), party.guest("Rae")]);
  await tv.locator(".tv-np").waitFor();
  for (const [p, song] of [[quin, "Hey Ya"], [rae, "Uptown Funk"], [quin, "Sleigh Ride"]]) {
    await p.getByRole("button", { name: "Add a song" }).click();
    await p.getByRole("searchbox").fill(song);
    await p.getByRole("button", { name: new RegExp(`^Add ${song}`) }).first().click();
  }
  await tv.locator(".tv-toast", { hasText: "Quin and Rae added 3 songs" }).waitFor();
  assert.equal(await tv.locator(".tv-toast").count(), 1);
  const [card, list] = await Promise.all([tv.locator(".tv-toast").boundingBox(), tv.locator(".tv-next").boundingBox()]);
  assert.ok(card.y >= list.y + list.height, "the card must not cover Up next");
});

test("a link shared from another app survives a slow start", async () => {
  const page = await party.open("/", { storage: {} });
  await page.getByLabel("Your name").fill("Oli");
  await page.getByRole("button", { name: "Join the party" }).click();
  await page.getByRole("heading", { name: "Up next" }).waitFor();
  let up = false;
  await page.route("**/api/**", (r) => (up ? r.continue() : r.abort()));
  await page.routeWebSocket(/\/ws/, (ws) => (up ? ws.connectToServer() : ws.close()));
  await page.goto(party.url + "/share?text=" + encodeURIComponent("https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV"));
  await page.getByRole("heading", { name: "Can't reach the jukebox" }).waitFor({ timeout: 12_000 });
  up = true;
  await page.getByRole("button", { name: "Try now" }).click();
  await page.getByRole("heading", { name: "Fake Party Hits" }).waitFor();
});

test("the host signs in, runs the music and the TV, and is asked for the PIN again when signed out", async () => {
  const [host, lee, tv] = await Promise.all([party.open("/host"), party.guest("Lee"), party.open("/tv", { width: 1920, height: 1080 })]);
  await host.getByLabel("Host PIN").fill("nope");
  await host.getByRole("button", { name: "Unlock" }).click();
  await host.getByRole("alert").getByText(/PIN/).waitFor();
  await host.getByLabel("Host PIN").fill("demo");
  await host.getByRole("button", { name: "Unlock" }).click();
  await host.getByRole("button", { name: "Pause" }).click();
  await host.getByRole("button", { name: "Play", exact: true }).click();
  await host.getByRole("button", { name: "Pause" }).waitFor();

  await host.getByLabel(/Search for a song/).fill("africa");
  await host.getByRole("button", { name: "Find" }).click();
  await host.getByRole("button", { name: "Play next: Africa" }).click();
  await until("Africa to go to the top", async () => (await titles(lee)).slice(0, 2).includes("Africa"));

  await host.getByRole("button", { name: "TV", exact: true }).click();
  await host.getByLabel("Announcement").fill("Cake time");
  await host.getByRole("button", { name: "Show", exact: true }).click();
  await Promise.all([tv.getByText("Cake time").waitFor(), lee.getByText("Cake time").waitFor()]);
  await lee.getByRole("button", { name: "Hide this announcement" }).click();
  await lee.getByText("Cake time").waitFor({ state: "detached" });
  await host.getByRole("button", { name: "Take it down" }).click();
  await tv.getByText("Cake time").waitFor({ state: "detached" });
  await host.getByRole("button", { name: "Party info" }).click();
  await tv.locator(".tv-info").waitFor();
  await host.getByRole("button", { name: "Video and lyrics" }).click();

  await host.getByRole("button", { name: "Party", exact: true }).click();
  await host.getByRole("button", { name: /^Show all \d+$/ }).click(); // more guests than fit
  await host.getByRole("button", { name: "Ban Lee" }).click(); // asks first
  await host.getByRole("button", { name: "Yes, ban Lee" }).click();
  await lee.getByText("The host has removed you from the jukebox.").waitFor();

  await host.evaluate(() => localStorage.setItem("jukebox.host", "host.99999999999.forged"));
  await host.reload();
  await host.getByText("You've been signed out. Enter the PIN to get back in.").waitFor();
});

test("when a guest's song starts, their record gets the TV for a moment", async () => {
  const tv = await party.open("/tv", { width: 1920, height: 1080 });
  await tv.locator(".tv-np").waitFor();
  await party.do("skip-to 3");
  await tv.locator(".tv-spot").getByText(/'s pick/).waitFor({ timeout: 15_000 });
  await tv.locator(".tv-spot").waitFor({ state: "detached" });
});

test("a phone says so when the search fails, and trying again works", async () => {
  const mo = await party.guest("Mo");
  await mo.route("**/api/search*", (r) => r.abort());
  await mo.getByRole("button", { name: "Add a song" }).click();
  await mo.getByRole("searchbox").fill("abba");
  await mo.getByRole("heading", { name: "That search didn't go through" }).waitFor();
  await mo.unroute("**/api/search*");
  await mo.getByRole("button", { name: "Search again" }).click();
  await mo.getByText("Dancing Queen").waitFor();
});

test("clearing the box wins over an answer still on its way", async () => {
  const nia = await party.guest("Nia");
  await nia.route("**/api/search*", async (r) => {
    await new Promise((t) => setTimeout(t, 900));
    await r.continue().catch(() => {});
  });
  await nia.getByRole("button", { name: "Add a song" }).click();
  await nia.getByRole("searchbox").fill("abba");
  await nia.waitForTimeout(600);
  await nia.getByRole("button", { name: "Clear" }).click();
  await nia.waitForTimeout(1200);
  assert.equal(await nia.locator(".strip:not(.g-ideas .strip)").count(), 0);
  await nia.getByRole("heading", { name: "Three ways to add music" }).waitFor();
});

let signedIn; // once for all of them: signing in is limited to a few times a minute
const hostToken = () => (signedIn ??= party.hostToken());
const hostPost = async (path, body) => {
  const r = await fetch(party.url + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${await hostToken()}` },
    body: JSON.stringify(body),
  });
  assert.equal(r.status, 200, `${path}: ${await r.text()}`);
};

test("when the host pauses, the TV and the phones say so", async () => {
  const [tv, sol] = await Promise.all([party.open("/tv", { width: 1920, height: 1080 }), party.guest("Sol")]);
  await tv.locator(".tv-np").waitFor();
  await hostPost("/api/host/player", { action: "pause" });
  await tv.locator(".tv-paused").getByText("The host will start the music again soon.").waitFor();
  await sol.getByText("Paused by the host").waitFor();
  assert.ok(await sol.locator(".g-skip").isDisabled());
  await hostPost("/api/host/player", { action: "play" });
  await tv.locator(".tv-paused").waitFor({ state: "detached" });
  await sol.getByText("Paused by the host").waitFor({ state: "detached" });
});

test("music paused at the PC shows on the phones, which can't vote to skip until it's back", async () => {
  const phone = await party.guest("Ola");
  await party.do("pause");
  await phone.locator(".g-skip", { hasText: "Paused" }).waitFor();
  assert.ok(await phone.locator(".g-skip").isDisabled());
  assert.equal(await phone.getByText("Paused by the host").count(), 0);
  await party.do("play");
  await phone.locator(".g-skip", { hasText: "Skip" }).waitFor();
});

test("a drag on the host's volume that the phone takes over goes back to the real volume", async () => {
  const host = await party.open("/host");
  await host.getByLabel("Host PIN").fill("demo");
  await host.getByRole("button", { name: "Unlock" }).click();
  const slider = host.getByLabel("Volume");
  await until("the player to be there", () => slider.isEnabled());
  const was = await slider.inputValue();
  await slider.evaluate((el) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, "7");
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
  assert.equal(await slider.inputValue(), "7");
  await slider.dispatchEvent("pointercancel", { bubbles: true });
  await until("the slider to go back", async () => (await slider.inputValue()) === was);
});

const signIn = async () => party.open("/host", { storage: { "jukebox.host": await hostToken() } });
const secs = (text) => text.split(":").reduce((n, x) => n * 60 + +x, 0);

test("the host drags the song to another place, and the TV goes along", async () => {
  const [host, tv] = await Promise.all([signIn(), party.open("/tv", { width: 1920, height: 1080 })]);
  const seek = host.getByLabel("Place in the song");
  await until("the player to be there", () => seek.isEnabled());
  const max = +(await seek.getAttribute("max"));
  const box = await seek.boundingBox();
  await host.mouse.move(box.x + 20, box.y + box.height / 2);
  await host.mouse.down();
  await host.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 5 });
  const at = +(await seek.inputValue());
  assert.ok(Math.abs(at - max / 2) < max * 0.05, `dragged to ${at} of ${max}`);
  await host.mouse.up();
  for (let i = 0; i < 12; i++) {
    const v = +(await seek.inputValue());
    assert.ok(v >= at - 1 && v <= at + 6, `the slider went from ${at} to ${v}`); // it never springs back
    await host.waitForTimeout(200);
  }
  await until("the TV to follow", async () => Math.abs(secs(await tv.locator(".tv-np").innerText().then((t) => t.match(/\d+:\d\d/)[0])) - at) < 8);
});

test("the host gets suggestions too", async () => {
  const host = await signIn();
  const first = host.locator(".h-ideas + .h-list li").first();
  const song = await first.locator("b").innerText();
  await first.getByRole("button", { name: `Play next: ${song}` }).click();
  await host.getByText(`"${song}" plays next`).waitFor();
  await host.getByRole("button", { name: "Show others" }).click();
  await first.waitFor();
  const { queue } = await (await fetch(party.url + "/api/state")).json();
  const id = queue.find((x) => x.title === song)?.id; // it could be one that a later test wants to add
  if (id) await hostPost("/api/host/queue", { action: "remove", item_id: id }).catch(() => {}); // (lined up already: it stays)
});

test("the host puts the join code away once everyone is in, and brings it back", async () => {
  const [host, tv] = await Promise.all([signIn(), party.open("/tv", { width: 1920, height: 1080 })]);
  await tv.locator(".tv-qr").waitFor();
  await host.getByRole("button", { name: "TV", exact: true }).click();
  await host.getByRole("button", { name: "Hide the join code" }).click();
  await tv.locator(".tv-qr").waitFor({ state: "detached" });
  await tv.locator(".tv-next").waitFor();
  await host.getByRole("button", { name: "Party info" }).click();
  await tv.locator(".tv-info").waitFor();
  assert.equal(await tv.locator(".tv-info-qr").count(), 0);
  await tv.reload();
  await tv.locator(".tv-info").waitFor();
  assert.equal(await tv.locator(".tv-info-qr").count(), 0);
  await host.getByRole("button", { name: "Show the join code" }).click();
  await tv.locator(".tv-info-qr").waitFor();
  await host.getByRole("button", { name: "Video and lyrics" }).click();
  await tv.locator(".tv-qr").waitFor();
});

test("the message about a new song doesn't cover the song, and a removed one can come back", async () => {
  const uma = await party.guest("Uma");
  await uma.getByRole("button", { name: "Add a song" }).click();
  await uma.getByRole("searchbox").fill("wannabe");
  await uma.getByRole("button", { name: /^Add Wannabe by/ }).click();
  const mine = uma.locator("[data-flip]", { hasText: "Wannabe" });
  await mine.waitFor();
  await uma.waitForTimeout(900); // scrolled into view
  const [strip, said] = await Promise.all([mine.boundingBox(), uma.locator(".g-notice").boundingBox()]);
  assert.ok(strip.y + strip.height <= said.y, `song ${strip.y + strip.height}, message ${said.y}`);
  await uma.getByRole("button", { name: /^My songs/ }).click();
  await uma.getByRole("button", { name: "Remove Wannabe" }).click();
  await uma.getByRole("button", { name: "Undo" }).click();
  await uma.getByRole("button", { name: "Remove Wannabe" }).waitFor();
});

test("your own song starting is a moment on your phone too", async () => {
  const vic = await party.guest("Vic");
  await vic.getByRole("button", { name: "Add a song" }).click();
  await vic.getByRole("searchbox").fill("bohemian");
  await vic.getByRole("button", { name: /^Add Bohemian/ }).first().click();
  const mine = vic.locator("[data-flip]", { hasText: "Bohemian" });
  const id = await mine.getAttribute("data-flip");
  await hostPost("/api/host/queue", { item_id: id, action: "top" });
  // another song may have been lined up already: then ours is the one after it
  const card = vic.locator(".g-on-now", { hasText: "Bohemian" });
  for (let i = 0; i < 3 && !(await card.count()); i++) {
    await hostPost("/api/host/player", { action: "skip" });
    await card.waitFor({ timeout: 2500 }).catch(() => {});
  }
  assert.equal(await card.count(), 1);
  await vic.locator(".g-np", { hasText: "Your pick" }).waitFor();
});

test("a server restart never looks like an empty party", async () => {
  const [wes, tv] = await Promise.all([party.guest("Wes"), party.open("/tv", { width: 1920, height: 1080 })]);
  await tv.locator(".tv-np").waitFor();
  for (const p of [wes, tv])
    await p.evaluate(() => {
      window.saw = [];
      new MutationObserver(() => {
        const t = document.body.innerText;
        for (const x of ["The queue is empty", "Nothing playing yet", "Scan the code to start"]) if (t.includes(x)) window.saw.push(x);
      }).observe(document.body, { childList: true, subtree: true, characterData: true });
    });
  await party.do("restart");
  await wes.getByText(/Your songs are safe/).waitFor({ state: "detached" });
  await wes.waitForTimeout(6000);
  assert.deepEqual([await wes.evaluate(() => window.saw), await tv.evaluate(() => window.saw)], [[], []]);
});

test("Undo puts a song back where it was, votes and all", async () => {
  const [xia, yan] = await Promise.all([party.guest("Xia"), party.guest("Yan")]);
  await xia.getByRole("button", { name: "Add a song" }).click();
  await xia.getByRole("searchbox").fill("murder");
  await xia.getByRole("button", { name: /^Add Murder On The Dancefloor by/ }).click();
  const theirs = yan.locator(".strip", { hasText: "Murder On The Dancefloor" });
  await theirs.waitFor();
  const place = async () => (await titles(yan)).indexOf("Murder On The Dancefloor");
  const unvoted = await place();
  await theirs.getByRole("button", { name: /Vote up/ }).click();
  await until("the vote to move it up", async () => (await place()) < unvoted);
  const was = await titles(yan);
  await xia.getByRole("button", { name: /^My songs/ }).click();
  await xia.getByRole("button", { name: "Remove Murder On The Dancefloor" }).click();
  await theirs.waitFor({ state: "detached" });
  await xia.getByRole("button", { name: "Undo" }).click();
  await theirs.waitFor();
  assert.deepEqual(await titles(yan), was);
  assert.equal((await theirs.locator(".key.up").innerText()).trim(), "1");
});

test("a guest without an idea gets some, and one the host has paused isn't invited to add", async () => {
  const zed = await party.guest("Zed");
  await zed.getByRole("button", { name: "Add a song" }).click();
  const idea = zed.locator(".g-ideas .strip").first();
  const song = await idea.locator(".strip-title").innerText();
  await idea.getByRole("button").click();
  await zed.locator(".strip.fresh", { hasText: song }).waitFor();
  const { guest_id } = await zed.evaluate(() => JSON.parse(localStorage.getItem("jukebox.guest")));
  await hostPost("/api/host/guest", { guest_id, action: "mute" });
  await zed.getByRole("button", { name: "Add a song" }).click();
  await zed.getByRole("searchbox").fill("a");
  await zed.locator(".g-hint", { hasText: "The host has paused your requests" }).waitFor();
  await zed.locator(".key.add").first().waitFor();
  assert.equal(await zed.locator(".key.add:enabled").count(), 0);
});

test("songs from a playlist that can't be added are named, with the reason", async () => {
  const deb = await party.guest("Deb");
  await deb.getByRole("button", { name: "Add a song" }).click();
  await deb.getByRole("searchbox").first().fill("https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV");
  const free = deb.locator(".strip.pick:enabled");
  await free.first().waitFor();
  const [one, two] = [await free.nth(0).locator(".strip-title").innerText(), await free.nth(1).locator(".strip-title").innerText()];
  await free.nth(0).click();
  await free.nth(1).click();
  // meanwhile someone else asks for one of them
  const eve = await party.guest("Eve");
  await eve.getByRole("button", { name: "Add a song" }).click();
  await eve.getByRole("searchbox").fill(one);
  await eve.locator(".key.add:enabled").first().click();
  await eve.locator(".strip.fresh").waitFor();
  await deb.getByRole("button", { name: "Add 2 songs" }).click();
  await deb.locator(".g-notice", { hasText: `Added 1 song. Left out: ${one} (already in the queue).` }).waitFor();
  await deb.locator(".strip", { hasText: two }).first().waitFor();
});

test("nothing flying in moves the page, and a vote without a connection isn't shown as counted", async () => {
  const fay = await party.guest("Fay");
  const widest = await fay.evaluate(async () => {
    let w = 0;
    document.querySelectorAll(".g-react-btn")[5].click(); // the last one, right at the edge
    for (const t = performance.now(); performance.now() - t < 700; ) {
      w = Math.max(w, document.documentElement.scrollWidth);
      await new Promise(requestAnimationFrame);
    }
    return w - innerWidth;
  });
  assert.equal(widest, 0);
  await fay.context().setOffline(true);
  await fay.getByText("No connection.").waitFor({ timeout: 20000 });
  await fay.locator(".key.up").first().click();
  await fay.getByText("That didn't go through").waitFor();
  assert.equal(await fay.locator(".key.up.on").count(), 0);
  await fay.context().setOffline(false);
});

test("no page threw an error or was blocked by the security policy", () => assert.deepEqual(party.problems, []));
