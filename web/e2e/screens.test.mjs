// Every screen at every size: accessibility (axe, WCAG 2.2 AA), nothing sideways, targets big enough to tap.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { after, before, test } from "node:test";
import { startParty } from "./party.mjs";

const axe = readFileSync(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8");
let party, token, farah;
before(async () => {
  party = await startParty();
  token = await party.hostToken();
  const post = async (path, body, headers = {}) =>
    (await fetch(party.url + path, { method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(body) })).json();
  farah = await post("/api/join", { name: "Wolfeschlegelsteinhausen" });
  const found = await (await fetch(party.url + "/api/search?q=bohemian", { headers: { "X-Guest-Id": farah.guest_id } })).json();
  await post("/api/add", { ref: found.results[0].ref }, { "X-Guest-Id": farah.guest_id });
});
after(() => party?.stop());

async function check(page, name) {
  await page.locator("main h1, h1").first().waitFor({ state: "attached" }); // the page has drawn, however slow the PC
  await page.waitForTimeout(500); // entrances finish
  await page.evaluate(axe);
  const bad = await page.evaluate(async () => {
    const r = await window.axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"] });
    return r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ") + " " + (n.any[0]?.message ?? "")).slice(0, 4).join(" | ")}`);
  });
  assert.deepEqual(bad, [], `${name}: accessibility`);
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  assert.ok(wide <= 0, `${name}: ${wide}px too wide`);
  const small = await page.evaluate(() =>
    Array.from(document.querySelectorAll("button, input:not([type=range]), summary, a"), (e) => [e, (e.closest("label") ?? e).getBoundingClientRect()])
      .filter(([, r]) => r.width && (r.width < 43.5 || r.height < 43.5))
      .map(([e, r]) => `${e.className || e.tagName} ${Math.round(r.width)}x${Math.round(r.height)}`),
  );
  assert.deepEqual(small, [], `${name}: too small to tap`);
}

for (const [width, height] of [
  [390, 844],
  [768, 1024],
  [1440, 900],
]) {
  test(`guest and host at ${width}px`, async () => {
    const size = { width, height };
    const inside = { ...size, storage: { "jukebox.guest": JSON.stringify(farah), "jukebox.host": token } };
    await Promise.all([
      party.open("/", size).then((p) => check(p, "name page")),
      party.open("/host", size).then((p) => check(p, "PIN page")),
      party.open("/", inside).then(async (p) => {
        await p.getByRole("heading", { name: "Up next" }).waitFor();
        await check(p, "queue");
        await p.getByRole("button", { name: "Add a song" }).click();
        await check(p, "add");
        await p.getByRole("searchbox").fill("queen");
        await p.getByRole("button", { name: /^Add Don't Stop Me Now/ }).waitFor();
        await check(p, "results");
        await p.getByRole("searchbox").fill("https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV");
        await p.getByRole("heading", { name: "Fake Christmas Hits" }).waitFor();
        await check(p, "playlist");
        await p.getByRole("button", { name: /My songs/ }).click();
        await check(p, "my songs");
      }),
      party.open("/host", inside).then(async (p) => {
        await p.getByRole("heading", { name: "Now playing" }).waitFor();
        await check(p, "host");
        if (width < 1000)
          for (const t of ["TV", "Party"]) {
            await p.getByRole("button", { name: t, exact: true }).click();
            await check(p, `host ${t}`);
          }
      }),
    ]);
  });
}

test("the TV at 1920x1080", async () => {
  const tv = await party.open("/tv", { width: 1920, height: 1080 });
  await tv.locator(".tv-np").waitFor();
  await tv.evaluate(axe);
  const bad = await tv.evaluate(async () => (await window.axe.run(document, { runOnly: ["wcag2a", "wcag2aa"], rules: { "color-contrast": { enabled: false } } })).violations.map((v) => v.id));
  assert.deepEqual(bad, []); // contrast sits on moving art: checked by eye against the scrim
  const tiny = await tv.evaluate(() =>
    Array.from(document.querySelectorAll(".tv *"))
      .filter((e) => Array.from(e.childNodes).some((n) => n.nodeType === 3 && n.textContent.trim()) && parseFloat(getComputedStyle(e).fontSize) < 21)
      .map((e) => e.className || e.tagName),
  );
  assert.deepEqual(tiny, [], "too small to read from a couch");
});

test("reduced motion: nothing flies, and nothing goes missing", async () => {
  const p = await party.open("/", { reducedMotion: "reduce", storage: { "jukebox.guest": JSON.stringify(farah) } });
  await p.getByRole("heading", { name: "Up next" }).waitFor();
  // Watched for two seconds, not at one instant: every change has to be over within a frame.
  const moving = await p.evaluate(() => new Promise((done) => {
    const seen = new Set();
    const end = performance.now() + 2000;
    const look = () => {
      for (const a of document.getAnimations()) {
        if (a.effect.getComputedTiming().endTime > 16) seen.add(`${a.animationName ?? a.transitionProperty} on .${a.effect.target.className}`);
      }
      if (performance.now() < end) requestAnimationFrame(look);
      else done([...seen]);
    };
    look();
  }));
  assert.deepEqual(moving, []);
  const tv = await party.open("/tv", { width: 1920, height: 1080, reducedMotion: "reduce" });
  await tv.locator(".tv-np").waitFor();
  await party.do("skip-to 3");
  await tv.locator(".tv-spot").waitFor({ timeout: 15_000 });
  await tv.waitForTimeout(600);
  assert.equal(await tv.locator(".tv-spot").evaluate((e) => getComputedStyle(e).opacity), "1");
});

test("no page jumps when its fonts arrive late", async () => {
  const guest = { "jukebox.guest": JSON.stringify(farah) };
  const jumped = {};
  for (const [path, width, storage] of [["/", 390, {}], ["/", 390, guest], ["/host", 390, { "jukebox.host": token }],
    ["/host", 412, { "jukebox.host": token }], ["/host", 1440, { "jukebox.host": token }], ["/tv", 1920, {}]]) {
    const p = await party.open("/healthz", { width, height: width > 1000 ? 1080 : 840, storage });
    await p.route(/\.woff2/, async (r) => {
      await new Promise((ok) => setTimeout(ok, 1200));
      await r.continue();
    });
    await p.addInitScript(() => {
      window.shifts = 0;
      new PerformanceObserver((l) => l.getEntries().forEach((e) => (window.shifts += e.value))).observe({ type: "layout-shift", buffered: true });
    });
    await p.goto(new URL(path, p.url()).href);
    await p.evaluate(() => new Promise((ok) => setTimeout(ok, 800)).then(() => document.fonts.ready));
    await p.waitForTimeout(700);
    const s = await p.evaluate(() => window.shifts);
    if (s > 0.05) jumped[`${path} at ${width}${Object.keys(storage)}`] = s;
    await p.context().close();
  }
  assert.deepEqual(jumped, {});
});

test("everything can be done from the keyboard", async () => {
  const p = await party.open("/", { width: 1440, height: 900, storage: { "jukebox.guest": JSON.stringify(farah) } });
  await p.getByRole("heading", { name: "Up next" }).waitFor();
  const seen = [];
  for (let i = 0; i < 14; i++) {
    await p.keyboard.press("Tab");
    seen.push(await p.evaluate(() => {
      const e = document.activeElement;
      return { name: e?.getAttribute("aria-label") ?? e?.textContent, ring: e ? getComputedStyle(e).outlineStyle : "none" };
    }));
  }
  assert.ok(seen.every((s) => s.ring !== "none"), "every stop shows where you are");
  assert.ok(seen.some((s) => /Vote up/.test(s.name ?? "")));
  assert.ok(seen.some((s) => /skip/i.test(s.name ?? "")));
});
