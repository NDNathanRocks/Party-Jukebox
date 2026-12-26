// Minimal service worker: makes the guest page installable (needed for the Android share target) and keeps
// the app shell available on a flaky signal. Never caches API calls or websockets.
const CACHE = "jukebox-v3";
const MAX_ASSETS = 40; // a few versions' worth: old ones are dropped first

self.addEventListener("install", (e) => {
  e.waitUntil(
    caches
      .open(CACHE)
      .then((c) => c.addAll(["/", "/manifest.webmanifest", "/icon.svg"]))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

/** Only good answers are worth keeping: an error page from a waking server must never become the app. */
async function keep(key, res) {
  if (!res.ok || res.type !== "basic") return;
  const copy = res.clone();
  const c = await caches.open(CACHE);
  await c.put(key, copy);
  const assets = (await c.keys()).filter((r) => new URL(r.url).pathname.startsWith("/assets/"));
  await Promise.all(assets.slice(0, Math.max(0, assets.length - MAX_ASSETS)).map((r) => c.delete(r)));
}

async function page(e) {
  try {
    const res = await fetch(e.request);
    if (res.ok) {
      e.waitUntil(keep("/", res.clone()));
      return res;
    }
    return res.status >= 500 ? ((await caches.match("/")) ?? res) : res;
  } catch {
    return (await caches.match("/")) ?? Response.error();
  }
}

async function asset(e) {
  const hit = await caches.match(e.request); // hashed names: what's cached can't be out of date
  if (hit) return hit;
  const res = await fetch(e.request);
  e.waitUntil(keep(e.request, res.clone()));
  return res;
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname.startsWith("/api") || url.pathname.startsWith("/ws") || url.pathname === "/healthz") return;
  if (e.request.mode === "navigate") e.respondWith(page(e));
  else if (url.pathname.startsWith("/assets/")) e.respondWith(asset(e));
});
