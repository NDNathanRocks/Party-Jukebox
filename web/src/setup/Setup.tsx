// The Windows app's window: gets a host from "just installed" to a QR code on the TV. Only that window has the key
// the server asks for, so a guest who types the address sees nothing here.
import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { IconCheck } from "../shared/icons";
import { Lights } from "../shared/Lights";
import { plural } from "../shared/logic";
import { Qr } from "../shared/Qr";
import { Spinner } from "../shared/ui";
import "./setup.css";

interface App {
  version: string;
  update: string | null;
  /** what the app is doing right now, or "" */
  busy: string;
  /** why the last thing asked for didn't work, or "" */
  problem: string;
  join_url: string | null;
  network: string | null;
  networks: string[];
  pin: string;
  pear: "looking" | "missing" | "connect" | "by_hand" | "closed" | "allow" | "connected";
  other_agent: boolean;
  signed_in: boolean;
  open_pear: boolean;
  check_updates: boolean;
  guests: number;
  playing: boolean;
}
type Do = (action: string, value?: string | boolean) => Promise<App | null>;

const key = location.hash.slice(1);

async function ask(path: string, body?: unknown): Promise<App> {
  const r = await fetch(`/api/desktop/${path}`, {
    method: body ? "POST" : "GET",
    headers: { "X-Desktop-Key": key, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) throw new Error(String(r.status));
  return r.json();
}

export default function Setup() {
  const [app, setApp] = useState<App | null>(null);
  const [lost, setLost] = useState(false);
  const misses = useRef(0);
  useEffect(() => {
    let alive = true;
    let t = 0;
    const look = async () => {
      try {
        const a = await ask("state");
        if (!alive) return;
        misses.current = 0;
        setApp(a);
        setLost(false);
      } catch {
        if (alive && ++misses.current >= 3) setLost(true);
      }
      if (alive) t = window.setTimeout(look, 1200);
    };
    void look();
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, []);
  const act: Do = useCallback(async (action, value) => {
    try {
      const a = await ask("do", { action, value });
      setApp(a);
      return a;
    } catch {
      return null; // the next look says what's wrong
    }
  }, []);

  const ready = !!app && app.signed_in && !["missing", "connect", "by_hand", "looking"].includes(app.pear);
  return (
    <div className="s-app">
      <Lights count={14} />
      <header className="s-head">
        <h1>Party Jukebox</h1>
        {app && <p>{ready ? (app.playing ? `Playing for ${plural(app.guests, "guest")}` : "Ready to play") : "Let's get you set up"}</p>}
      </header>
      {lost && (
        <p className="s-note bad" role="alert">
          The jukebox has stopped. Close this window and open Party Jukebox again.
        </p>
      )}
      {app && (
        <>
          {app.update && (
            <p className="s-note">
              Version {app.update} is out.
              <button className="s-link" onClick={() => act("update_page")}>
                Get it
              </button>
            </p>
          )}
          {app.other_agent && (
            <p className="s-note bad">Another Party Jukebox agent is running on this PC, and the two get in each other's way. Close its window.</p>
          )}
          {ready ? <Home app={app} act={act} /> : <Steps app={app} act={act} />}
        </>
      )}
      {!app && !lost && <Spinner />}
    </div>
  );
}

function Step({ done, on, title, children }: { done: boolean; on: boolean; title: string; children?: ReactNode }) {
  return (
    <li className={done ? "done" : on ? "on" : ""} aria-current={on ? "step" : undefined}>
      <i aria-hidden="true">{done && <IconCheck />}</i>
      <div>
        <h2>
          {title}
          {done && <span className="sr-only"> (done)</span>}
        </h2>
        {on && children}
      </div>
    </li>
  );
}

function Working({ app }: { app: App }) {
  return (
    <div role="status">
      {app.busy ? (
        <p className="s-busy">
          <Spinner /> {app.busy}…
        </p>
      ) : (
        app.problem && <p className="s-err">{app.problem}</p>
      )}
    </div>
  );
}

function Steps({ app, act }: { app: App; act: Do }) {
  const installed = !["missing", "looking"].includes(app.pear);
  const connected = app.pear === "connected";
  const busy = !!app.busy;
  return (
    <ol className="s-steps">
      <Step done={installed} on={!installed} title="Get Pear Desktop">
        <p>The music plays through Pear Desktop, a free, unofficial app for YouTube Music. Windows will call it "YouTube Music".</p>
        <div className="s-row">
          <button className="btn" disabled={busy || app.pear === "looking"} onClick={() => act("install_pear")}>
            Install Pear Desktop
          </button>
          <button className="btn ghost" disabled={busy} onClick={() => act("pear_page")}>
            See its page
          </button>
          <button className="s-link" disabled={busy} onClick={() => act("find_pear")}>
            I already have it
          </button>
        </div>
        <Working app={app} />
      </Step>
      <Step done={connected} on={installed && !connected} title="Connect it to the jukebox">
        {app.pear === "connect" && (
          <>
            <p>
              This turns on Pear's API Server plugin, for this PC only, and restarts Pear. Music that's playing will stop. When Pear asks about
              "party-jukebox-agent", click Allow.
            </p>
            <button className="btn" disabled={busy} onClick={() => act("connect_pear")}>
              Connect
            </button>
          </>
        )}
        {app.pear === "by_hand" && (
          <p>
            This version of Pear keeps its settings in a way the jukebox doesn't know. In Pear, open Plugins, then API Server, and turn it on. Set the
            hostname to 127.0.0.1.
          </p>
        )}
        {app.pear === "allow" && <p>Waiting for Pear. If it asks about "party-jukebox-agent", click Allow.</p>}
        {app.pear === "closed" && <OpenPear act={act} busy={busy} />}
        <Working app={app} />
      </Step>
      <Step done={app.signed_in} on={connected && !app.signed_in} title="Sign in to YouTube Music">
        <p>In Pear, sign in with an account that has YouTube Music Premium. Without Premium, ads will play during the party.</p>
        <div className="s-row">
          <button className="btn" onClick={() => act("signed_in", true)}>
            I'm signed in
          </button>
          <button className="btn ghost" onClick={() => act("open_pear")}>
            Show Pear
          </button>
        </div>
      </Step>
    </ol>
  );
}

function OpenPear({ act, busy }: { act: Do; busy: boolean }) {
  return (
    <p className="s-note">
      Pear Desktop is closed, so there's no music.
      <button className="s-link" disabled={busy} onClick={() => act("open_pear")}>
        Open it
      </button>
    </p>
  );
}

function Home({ app, act }: { app: App; act: Do }) {
  return (
    <main className="s-home">
      <section className="s-join">
        {app.join_url ? (
          <>
            <Qr value={app.join_url} className="s-qr" />
            <p className="s-url">{app.join_url.replace("http://", "")}</p>
            <p className="s-dim">Guests join {app.network?.toLowerCase().includes("wi-fi") ? "your Wi-Fi" : "this network"}, then scan the code. It stops working when they leave.</p>
          </>
        ) : (
          <p className="s-note bad">This PC isn't on a network. Connect it to the Wi-Fi your guests use.</p>
        )}
      </section>
      <section className="s-side">
        {app.pear === "closed" && <OpenPear act={act} busy={!!app.busy} />}
        {app.pear === "allow" && <p className="s-note">Waiting for Pear. If it asks about "party-jukebox-agent", click Allow.</p>}
        <Working app={app} />
        <button className="btn" onClick={() => act("tv")}>
          Open the TV screen
        </button>
        <p className="s-dim">Move it to the TV and double-click it to fill the screen.</p>
        <button className="btn ghost" onClick={() => act("host")}>
          Open host controls
        </button>
        <Pin app={app} act={act} />
        <details className="s-more">
          <summary>Settings</summary>
          <Switch on={app.open_pear} set={(v) => act("open_pear_at_start", v)}>
            Open Pear when Party Jukebox starts
          </Switch>
          <Switch on={app.check_updates} set={(v) => act("check_updates", v)}>
            Tell me about new versions
          </Switch>
          {app.networks.length > 1 && (
            <label className="s-pick">
              Guests are on
              <select className="field" value={app.network ?? ""} onChange={(e) => act("network", e.target.value)}>
                {app.networks.map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </select>
            </label>
          )}
          <button className="s-link" onClick={() => act("signed_in", false)}>
            Go through the setup again
          </button>
          <p className="s-dim">Version {app.version}</p>
        </details>
      </section>
    </main>
  );
}

function Switch({ on, set, children }: { on: boolean; set: (v: boolean) => void; children: ReactNode }) {
  return (
    <label className="s-switch">
      <input type="checkbox" checked={on} onChange={(e) => set(e.target.checked)} />
      {children}
    </label>
  );
}

function Pin({ app, act }: { app: App; act: Do }) {
  const [draft, setDraft] = useState<string | null>(null);
  const save = async (e: FormEvent) => {
    e.preventDefault();
    const a = await act("pin", draft ?? "");
    if (a && !a.problem) setDraft(null);
  };
  if (draft === null)
    return (
      <p className="s-pin">
        <span>Host PIN</span>
        <b>{app.pin}</b>
        <button className="s-link" onClick={() => setDraft(app.pin)}>
          Change
        </button>
      </p>
    );
  return (
    <form className="s-row" onSubmit={save}>
      <input className="field" aria-label="New host PIN" autoFocus maxLength={32} value={draft} onChange={(e) => setDraft(e.target.value)} />
      <button className="btn">Save</button>
    </form>
  );
}
