import { StrictMode, Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import "./shared/base.css";

const Guest = lazy(() => import("./guest/Guest"));
const Tv = lazy(() => import("./tv/Tv"));
const Host = lazy(() => import("./host/Host"));

function route() {
  const p = location.pathname.replace(/\/+$/, "");
  if (p === "/tv") return <Tv />;
  if (p === "/host") return <Host />;
  if (p === "/share") {
    // Android share target: stash the shared text and open the guest app on "Add".
    const q = new URLSearchParams(location.search);
    const shared = [q.get("url"), q.get("text"), q.get("title")].filter(Boolean).join(" ");
    if (shared) sessionStorage.setItem("jukebox.shared", shared);
    history.replaceState(null, "", "/");
  }
  return <Guest />;
}

if ("serviceWorker" in navigator && location.pathname !== "/tv") {
  window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Suspense fallback={<div style={{ minHeight: "100vh", background: "#10281E" }} />}>{route()}</Suspense>
  </StrictMode>,
);
