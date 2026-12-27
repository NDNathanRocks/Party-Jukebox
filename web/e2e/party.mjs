// Starts the demo party (server/tools/demo_party.py) and a browser for the tests. Uses the Chrome that's installed.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { createServer } from "node:net";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const root = fileURLToPath(new URL("../..", import.meta.url));
const python = [".venv/Scripts/python.exe", ".venv/bin/python"].map((p) => root + p).find(existsSync) ?? "python";

const freePort = () =>
  new Promise((done) => {
    const s = createServer().listen(0, "127.0.0.1", () => {
      const { port } = s.address();
      s.close(() => done(port));
    });
  });

export async function startParty(...args) {
  const port = await freePort();
  const proc = spawn(python, [root + "server/tools/demo_party.py", "--port", String(port), ...args], { stdio: ["pipe", "pipe", "pipe"] });
  let out = "";
  const waiters = new Set();
  const hear = (d) => {
    out += d;
    for (const w of waiters) w();
  };
  proc.stdout.on("data", hear);
  proc.stderr.on("data", hear);
  const said = (text) =>
    new Promise((done, fail) => {
      const from = out.length;
      const t = setTimeout(() => fail(new Error(`the demo never said "${text}":\n${out}`)), text.startsWith("ready") ? 60_000 : 25_000);
      const check = () => {
        if (!out.slice(text.startsWith("ready") ? 0 : from).includes(text)) return;
        clearTimeout(t);
        waiters.delete(check);
        done();
      };
      waiters.add(check);
      check();
    });
  await said("ready ").catch((e) => {
    proc.kill(); // or the test run would wait for it forever
    throw e;
  });
  const browser = await chromium.launch({ channel: process.env.E2E_CHANNEL ?? "chrome" });
  const url = `http://127.0.0.1:${port}`;
  const problems = [];

  return {
    url,
    /** script errors and blocked requests seen on any page */
    problems,
    async do(command) {
      const heard = said(`done: ${command}`);
      proc.stdin.write(command + "\n");
      await heard;
    },
    async open(path, { width = 390, height = 844, storage = {}, ...ctx } = {}) {
      const context = await browser.newContext({ viewport: { width, height }, hasTouch: width < 900, isMobile: width < 900, serviceWorkers: "block", ...ctx });
      context.setDefaultTimeout(8000);
      const page = await context.newPage();
      page.on("pageerror", (e) => problems.push(`${path}: ${e.message}`));
      page.on("console", (m) => /Content Security Policy|Uncaught/.test(m.text()) && !/policy is report-only/.test(m.text()) && // (YouTube trying out a policy inside its own frame; ours is enforced)
        problems.push(`${path}: ${m.text()}`));
      await page.addInitScript((s) => {
        for (const [k, v] of Object.entries(s)) if (localStorage.getItem(k) === null) localStorage.setItem(k, v);
      }, storage);
      await page.goto(url + path);
      return page;
    },
    async guest(name, opts) {
      const page = await this.open("/", opts);
      await page.getByLabel("Your name").fill(name);
      await page.getByRole("button", { name: "Join the party" }).click();
      await page.getByRole("heading", { name: "Up next" }).or(page.getByRole("heading", { name: "The queue is empty" })).waitFor();
      return page;
    },
    async hostToken() {
      const r = await fetch(url + "/api/host/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: '{"pin":"demo"}' });
      return (await r.json()).token;
    },
    async stop() {
      await browser.close();
      const gone = new Promise((done) => proc.once("exit", done));
      proc.stdin.end();
      const t = setTimeout(() => proc.kill(), 8000);
      await gone;
      clearTimeout(t);
    },
  };
}

export const titles = (page) => page.locator(".strips").first().locator(".strip-title").allTextContents();

export async function until(what, check, ms = 8000) {
  const end = Date.now() + ms;
  let last;
  while (Date.now() < end) {
    last = await check();
    if (last) return last;
    await new Promise((r) => setTimeout(r, 80));
  }
  throw new Error(`timed out waiting for ${what} (last: ${JSON.stringify(last)})`);
}
