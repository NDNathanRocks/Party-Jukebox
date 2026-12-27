import { Component, StrictMode, Suspense, lazy, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/figtree";
import "@fontsource/young-serif";
import "./shared/base.css";
import { session } from "./shared/store";

const Guest = lazy(() => import("./guest/Guest"));
const Tv = lazy(() => import("./tv/Tv"));
const Host = lazy(() => import("./host/Host"));
const Setup = lazy(() => import("./setup/Setup"));

function route() {
  const p = location.pathname.replace(/\/+$/, "");
  if (p === "/tv") return <Tv />;
  if (p === "/host") return <Host />;
  if (p === "/setup") return <Setup />; // the Windows app's own window
  if (p === "/share") {
    // Android share target: stash the shared text and open the guest app on "Add".
    const q = new URLSearchParams(location.search);
    const shared = [q.get("url"), q.get("text"), q.get("title")].filter(Boolean).join(" ");
    if (shared) session.set("jukebox.shared", shared);
    history.replaceState(null, "", "/");
  }
  return <Guest />;
}

// A page left open across an update asks for files that are gone: load the new version, once.
window.addEventListener("vite:preloadError", (e) => {
  if (session.get("jukebox.reloaded")) return;
  session.set("jukebox.reloaded", "1");
  e.preventDefault();
  location.reload();
});

class Boundary extends Component<{ children: ReactNode }, { broken: boolean }> {
  state = { broken: false };
  timer = 0;
  static getDerivedStateFromError() {
    return { broken: true };
  }
  componentDidCatch() {
    // nobody is standing at the TV with a mouse: it comes back by itself
    if (location.pathname.startsWith("/tv")) this.timer = window.setTimeout(() => location.reload(), 8000);
  }
  componentWillUnmount() {
    clearTimeout(this.timer);
  }
  render() {
    if (!this.state.broken) return this.props.children;
    return (
      <div className="crash" role="alert">
        <h1>That page tripped up</h1>
        <p>The music isn't affected. Reload to get back in.</p>
        <button className="btn" onClick={() => location.reload()}>
          Reload
        </button>
      </div>
    );
  }
}

if ("serviceWorker" in navigator && !["/tv", "/setup"].includes(location.pathname)) {
  window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Boundary>
      <Suspense fallback={<div className="boot-bg" />}>{route()}</Suspense>
    </Boundary>
  </StrictMode>,
);
