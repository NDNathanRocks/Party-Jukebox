// The Windows app's own window, and a guest on the home network, against the real desktop server with a pretend player.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const root = fileURLToPath(new URL("../..", import.meta.url));
const python = process.env.DESKTOP_PYTHON ?? [".venv/Scripts/python.exe", ".venv/bin/python"].map((p) => root + p).find(existsSync) ?? "python";
const SHOTS = process.env.SHOTS;
let proc, browser, url, data;

before(async () => {
  data = mkdtempSync(join(tmpdir(), "jukebox-setup-"));
  proc = spawn(python, ["-m", "jukebox_desktop", "--headless", "--player", "mock", "--catalog", "fake", "--data-dir", data], { cwd: root + "desktop" });
  url = await new Promise((done, fail) => {
    let out = "";
    const t = setTimeout(() => fail(new Error("the app never started:\n" + out)), 60_000);
    const hear = (d) => {
      out += d;
      const m = out.match(/ready (\S+)/);
      if (m) {
        clearTimeout(t);
        done(m[1]);
      }
    };
    proc.stdout.on("data", hear);
    proc.stderr.on("data", hear);
  });
  browser = await chromium.launch({ channel: process.env.E2E_CHANNEL ?? "chrome" });
});

after(async () => {
  await browser?.close();
  const gone = new Promise((done) => proc.once("exit", done));
  proc.kill();
  await gone;
  rmSync(data, { recursive: true, force: true });
});

const open = async (address, opts = {}) => {
  const page = await (await browser.newContext({ viewport: { width: 924, height: 720 }, ...opts })).newPage();
  page.setDefaultTimeout(8000);
  await page.goto(address);
  return page;
};
const shot = (page, name) => SHOTS && page.screenshot({ path: join(SHOTS, `${name}.png`) });

test("from signing in to a code guests can scan", async () => {
  const page = await open(url);
  await page.getByRole("button", { name: "I'm signed in" }).click();
  await page.getByText("Ready to play").waitFor();
  await page.locator(".s-qr svg").waitFor();
  await shot(page, "home");
  const pin = await page.locator(".s-pin b").textContent();
  assert.match(pin, /^\d{6}$/);
  await page.getByRole("button", { name: "Change" }).click();
  await page.getByLabel("New host PIN").fill("1");
  await page.getByRole("button", { name: "Save" }).click();
  await page.getByText("at least 4").waitFor();
  await page.getByLabel("New host PIN").fill("disco");
  await page.getByRole("button", { name: "Save" }).click();
  await page.getByText("disco", { exact: true }).waitFor();

  const host = await open(new URL("/host", url).href);
  await host.getByLabel(/PIN/).fill("disco");
  await host.keyboard.press("Enter");
  await host.getByRole("heading", { name: "Host controls" }).waitFor();
});

test("every step of the setup says what to do", async () => {
  const page = await open("about:blank");
  let pear = "missing";
  let extra = {};
  await page.route("**/api/desktop/state", async (r) => {
    const a = await (await r.fetch()).json();
    await r.fulfill({ json: { ...a, signed_in: false, pear, ...extra } });
  });
  await page.goto(url);
  for (const [step, words] of [
    ["missing", "Install Pear Desktop"],
    ["connect", "Music that's playing will stop"],
    ["allow", "click Allow"],
    ["closed", "Pear Desktop is closed"],
    ["by_hand", "API Server"],
    ["connected", "I'm signed in"],
  ]) {
    pear = step;
    await page.getByText(words).first().waitFor();
    assert.equal(await page.locator(".s-steps li.on").count(), 1, step);
    await shot(page, `step-${step}`);
  }
  pear = "missing";
  extra = { busy: "Downloading Pear Desktop" };
  await page.getByText("Downloading Pear Desktop…").waitFor();
  assert.ok(await page.getByRole("button", { name: "Install Pear Desktop" }).isDisabled());
  extra = { problem: "The download didn't work." };
  await page.getByText("The download didn't work.").waitFor();
  extra = { signed_in: true, join_url: null, network: null, other_agent: true, update: "9.9.9" };
  pear = "closed";
  await page.getByText("isn't on a network").waitFor();
  await page.getByText("Version 9.9.9 is out").waitFor();
  await page.getByText("Another Party Jukebox agent").waitFor();
});

test("without the window's key there is nothing to see", async () => {
  const page = await open(new URL("/setup", url).href);
  await page.getByText("The jukebox has stopped").waitFor();
  assert.equal(await page.locator(".s-pin").count(), 0);
});

test("a phone on the home network joins, and pastes by hand", async (t) => {
  const { join_url } = await (await fetch(new URL("/api/desktop/state", url), { headers: { "X-Desktop-Key": new URL(url).hash.slice(1) } })).json();
  if (!join_url) return t.skip("no network here");
  const page = await open(join_url, { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await page.getByLabel("Your name").fill("Ana");
  await page.getByRole("button", { name: "Join the party" }).click();
  await page.getByRole("button", { name: /^Add/ }).first().click();
  await page.getByText("long-press the box").waitFor();
  assert.equal(await page.getByRole("button", { name: "Paste link" }).count(), 0);
  await page.getByPlaceholder("Song, artist or link").fill("september");
  await page.getByText("September").first().waitFor();
});
