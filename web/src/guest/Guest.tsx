import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, api, loadGuest, saveGuest, type GuestIdentity } from "../shared/api";
import { Garland } from "../shared/Garland";
import { useMedia } from "../shared/hooks";
import { IconClose, IconList, IconMe, IconPlus } from "../shared/icons";
import { estPosition, useLive } from "../shared/live";
import { settleVotes, type Votes } from "../shared/logic";
import { calm, flyFrom, useGlide } from "../shared/motion";
import { session } from "../shared/store";
import type { PartyEvent, PartyState, QueueItem } from "../shared/types";
import { Record as Disc } from "../shared/ui";
import { AddView } from "./Add";
import { Join } from "./Join";
import { MineView } from "./Mine";
import { NowPlaying, Reactions } from "./NowPlaying";
import { QueueView } from "./Queue";
import "./guest.css";

type Tab = "queue" | "add" | "mine";
interface Extra {
  /** a way to take it back */
  undo?: () => void;
  /** this guest's song has started: a moment, not a message */
  song?: { title: string; thumbnail?: string | null };
}
interface Notice extends Extra {
  id: number;
  text: string;
  tone: "ok" | "warn";
  offline?: boolean;
}
export type Say = (text: string, tone?: "ok" | "warn", extra?: Extra) => void;

export default function Guest() {
  const [me, setMe] = useState<GuestIdentity | null>(() => loadGuest());
  if (!me) return <Join onJoined={setMe} />;
  return <Party me={me} setMe={setMe} />;
}

function Party({ me, setMe }: { me: GuestIdentity; setMe: (g: GuestIdentity | null) => void }) {
  const heard = useRef<(e: PartyEvent) => void>(() => {});
  const live = useLive({ role: "guest", guestId: me.guest_id, onEvent: (e) => heard.current(e) });
  const st = live.state;
  const [tab, setTab] = useState<Tab>(() => (session.get("jukebox.shared") ? "add" : "queue"));
  const wide = useMedia("(min-width: 1200px)"); // room for the queue and the search side by side
  const [notice, setNotice] = useState<Notice | null>(null);
  const [votes, setVotes] = useState<Votes>({});
  const [fresh, setFresh] = useState<string | null>(null);

  const [annGone, setAnnGone] = useState("");
  const kept = useRef("");
  const online = useRef(live.connected);
  online.current = live.connected;

  const say = useCallback<Say>((text, tone = "ok", extra) => setNotice({ id: Date.now(), text, tone, ...extra }), []);
  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(null), notice.tone === "warn" || notice.undo || notice.song ? 6000 : 3500);
    return () => clearTimeout(t);
  }, [notice]);

  heard.current = (e) => {
    // sent just before the song leaves the queue, so it can still be found there
    if (e.kind === "unavailable" && st?.queue.some((q) => q.mine && q.title === e.title))
      say(`"${e.title}" can't be played here, so it was taken out. Try another version.`, "warn");
    if (e.kind === "skipped") say(`The room voted to skip "${e.title}".`);
  };

  // The announcement is down: the next one shows again, even if it says the same.
  useEffect(() => {
    if (st && !st.announcement) setAnnGone("");
  }, [st]);

  // Back online: the message about being offline has had its day.
  useEffect(() => {
    if (live.connected) setNotice((n) => (n?.offline ? null : n));
  }, [live.connected]);

  // The server doesn't know us (it restarted, say). Quietly ask for the same identity back, so our songs
  // are still ours once the party is restored. Only a real refusal sends people back to the name page.
  const rejoining = useRef(false);
  const { refresh, send } = live;
  const rejoin = useCallback(async () => {
    if (rejoining.current) return;
    rejoining.current = true;
    try {
      const g = await api<GuestIdentity>("/api/join", { body: { name: me.name, guest_id: me.guest_id }, retry: true });
      saveGuest(g);
      setMe(g);
      send({ type: "auth", guest_id: g.guest_id }); // same id, so the open socket stays: it has to be told
      refresh();
    } catch (e) {
      if (e instanceof ApiError && e.code === "banned") refresh(); // the page says so; a new name wouldn't help
      else if (e instanceof ApiError && e.code === "bad_name") {
        saveGuest(null);
        setMe(null);
      }
    } finally {
      setTimeout(() => (rejoining.current = false), 3000);
    }
  }, [me, setMe, refresh, send]);
  useEffect(() => {
    if (st && st.me === null) void rejoin();
  }, [st, rejoin]);

  const onErr = useCallback(
    (e: unknown) => {
      if (!(e instanceof ApiError)) return say("Something went wrong. Try again.", "warn");
      if (e.code === "cancelled") return;
      if (e.code === "unknown_guest") {
        void rejoin();
        return say("The jukebox just restarted. Try that again in a moment.", "warn");
      }
      // the banner already says there's no connection: here, only what came of the tap
      const text = e.code === "network" && !online.current ? "That didn't go through. Try it again once you're back." : e.message;
      setNotice({ id: Date.now(), text, tone: "warn", offline: e.code === "network" });
    },
    [say, rejoin],
  );

  useEffect(() => {
    if (st) setVotes((v) => settleVotes(v, st.queue, Date.now()));
  }, [st]);

  useMySongAlerts(st, live.offset, say);
  const room = useRef<HTMLDivElement>(null);
  useGlide(room, !!st);
  useLanding(st);

  const vote = async (item: QueueItem, value: number) => {
    if (live.struggling && !live.connected) return onErr(new ApiError(0, "network", "")); // not counted, so not shown as if it was
    const current = votes[item.id]?.value ?? item.my_vote ?? 0;
    const next = current === value ? 0 : value;
    setVotes((v) => ({ ...v, [item.id]: { value: next, at: Date.now() } }));
    try {
      await api("/api/vote", { body: { item_id: item.id, value: next }, retry: true }); // sets a value: safe to repeat
    } catch (e) {
      setVotes((v) => Object.fromEntries(Object.entries(v).filter(([id]) => id !== item.id)));
      onErr(e);
    }
  };

  // The entrance plays once: left on, it would start over every time the row moves down the list.
  const settled = useCallback(() => setFresh(null), []);
  const landing = useRef<string | null>(null);
  const added = (id?: string) => {
    setFresh(id ?? null);
    setTimeout(settled, 5000); // if it never came into view
    // The first time, show where it went. After that people are choosing songs: let them.
    if (!wide && id && !session.get("jukebox.landed")) {
      landing.current = id; // once it's there: the queue comes a moment after the answer
      setTimeout(land, 400); // or it started right away, and never was in the queue
    }
    session.set("jukebox.landed", "1");
  };
  const land = () => {
    if (landing.current) go("queue");
  };
  useEffect(() => {
    if (landing.current && st?.queue.some((q) => q.id === landing.current)) land();
  }, [st]); // eslint-disable-line react/exhaustive-deps
  const go = (t: Tab) => {
    landing.current = null; // they're going somewhere themselves
    if (t === tab) return window.scrollTo({ top: 0, behavior: "smooth" });
    setTab(t);
    window.scrollTo({ top: 0 });
  };

  if (!st && live.struggling) return <Unreachable retry={live.retry} />;

  const myCount = st?.me?.waiting ?? 0;
  const side: Tab = tab === "queue" ? "add" : tab;
  const shown = wide ? side : tab;
  const Side = wide ? "aside" : "div"; // beside the queue it's a landmark of its own; on a phone the queue is in it
  const queue = <QueueView st={st} offset={live.offset} votes={votes} fresh={fresh} onSettled={settled} onVote={vote} onAdd={() => go("add")} />;
  const views: Record<Tab, ReactNode> = {
    queue,
    add: <AddView st={st} connected={live.connected} say={say} onErr={onErr} onAdded={added} kept={kept} />,
    mine: <MineView st={st} offset={live.offset} onErr={onErr} say={say} onAdd={() => go("add")} me={me} onRename={setMe} />,
  };

  return (
    <div className="g-app" data-tab={shown}>
      <header className="g-stage">
        <Garland count={14} />
        <h1 className="sr-only">Party Jukebox</h1>
        <NowPlaying st={st} offset={live.offset} onErr={onErr} say={say} />
        {st?.now_playing && !st.me?.banned && <Reactions onErr={onErr} />}
      </header>

      <div className="g-room" ref={room}>
        <Banners st={st} connected={live.connected} struggling={live.struggling} retry={live.retry} annGone={annGone} hideAnn={setAnnGone} />
        {wide && <main className="g-main">{queue}</main>}
        <Side className={wide ? "g-side" : "g-tabbed"} aria-label={wide ? "Your songs" : undefined}>
          <nav className="g-tabs" aria-label="Sections" data-on={shown}>
            <span className="g-tabs-lamp" aria-hidden />
            {!wide && <TabBtn on={shown === "queue"} onClick={() => go("queue")} label="Queue" badge={st?.queue.length} icon={<IconList />} />}
            <TabBtn on={shown === "add"} onClick={() => go("add")} label="Add a song" icon={<IconPlus />} />
            <TabBtn
              on={shown === "mine"}
              onClick={() => go("mine")}
              label="My songs"
              badge={myCount ? `${myCount} of ${st?.rules.max_waiting_per_guest ?? 5}` : undefined}
              icon={<IconMe />}
            />
          </nav>
          {wide ? (
            <section className="g-view" key={shown}>
              {views[shown]}
            </section>
          ) : (
            <main className="g-main g-view" key={shown}>
              {views[shown]}
            </main>
          )}
        </Side>
      </div>

      <div className="g-notices" role="status">
        {notice?.song ? (
          <div key={notice.id} className="g-notice g-on-now">
            <Disc id={String(notice.id)} src={notice.song.thumbnail} spinning />
            <div>
              <p>{notice.text}</p>
              <b>{notice.song.title}</b>
            </div>
          </div>
        ) : (
          notice && (
            <div key={notice.id} className={`g-notice ${notice.tone}`}>
              {notice.text}
              {notice.undo && (
                <button
                  onClick={() => {
                    setNotice(null);
                    notice.undo?.();
                  }}
                >
                  Undo
                </button>
              )}
            </div>
          )
        )}
      </div>
    </div>
  );
}

/** "Your song is up next" / "Your song is on now": a message and a buzz when that changes. People wander off and
 * miss their own pick. Nothing fires for what was already up next or playing when the page opened. */
function useMySongAlerts(st: PartyState | null, offset: number, say: Say) {
  const last = useRef<{ next: string | null; now: string | null } | null>(null);
  const told = useRef("");
  useEffect(() => {
    if (!st) return;
    const next = st.queue.find((q) => q.locked && q.mine) ?? null;
    const np = st.now_playing?.mine ? st.now_playing : null;
    const cur = { next: next?.id ?? null, now: np?.video_id ?? null };
    const prev = last.current;
    last.current = cur;
    if (!prev) return;
    const buzz = (text: string, song?: Extra["song"]) => {
      say(text, "ok", { song });
      try {
        navigator.vibrate?.([180, 90, 180]);
      } catch {
        /* not on this phone */
      }
    };
    if (np && cur.now !== prev.now && estPosition(np, offset) < 20) buzz("Your song is on now", np);
    else if (next && cur.next !== prev.next && told.current !== next.id) {
      told.current = next.id; // once: a hand-over that has to be tried again isn't news
      buzz(`Your song is up next: "${next.title}"`);
    }
  }, [st, offset, say]);
}

/** The song at the top of the queue lands in the header when it starts: one record on its way, not two. */
function useLanding(st: PartyState | null) {
  const top = useRef<{ vid: string | null; x: number; y: number; w: number } | null>(null);
  const on = useRef<string | null>(null);
  useLayoutEffect(() => {
    const vid = st?.now_playing?.video_id ?? null;
    const from = top.current;
    const disc = document.querySelector<HTMLElement>(".g-np .record");
    if (vid && vid !== on.current && from?.vid === vid && disc && !calm()) {
      const y = from.y - window.scrollY;
      if (y > 0 && y < window.innerHeight) flyFrom(disc, { ...from, y }, disc.offsetHeight, 560);
    }
    on.current = vid;
    const r = document.querySelector(".g-main [data-flip] .art")?.getBoundingClientRect();
    top.current = r && st?.queue[0] ? { vid: st.queue[0].video_id, x: r.left, y: r.top + window.scrollY, w: r.width } : null;
  });
}

function Unreachable({ retry }: { retry: () => void }) {
  const offline = navigator.onLine === false;
  return (
    <main className="g-join">
      <Garland count={12} />
      <div className="g-join-card" role="alert">
        <span className="g-still" aria-hidden />
        <h1>{offline ? "You're offline" : "Can't reach the jukebox"}</h1>
        <p>
          {offline
            ? "Check your Wi-Fi or mobile data. We'll reconnect as soon as you're back."
            : "It may be waking up, which can take a minute. We're still trying."}
        </p>
        <button className="btn" onClick={retry}>
          Try now
        </button>
      </div>
    </main>
  );
}

interface BannersProps {
  st: PartyState | null;
  connected: boolean;
  struggling: boolean;
  retry: () => void;
  /** the announcement this guest has read and put away */
  annGone: string;
  hideAnn: (text: string) => void;
}

function Banners({ st, connected, struggling, retry, annGone, hideAnn }: BannersProps) {
  if (!st) return null;
  const items: { key: string; text: string; tone?: string }[] = [];
  if (st.me?.banned) items.push({ key: "ban", text: "The host has removed you from the jukebox.", tone: "warn" });
  const ann = st.announcement !== annGone && st.announcement;
  if (ann) items.push({ key: "ann", text: st.announcement });
  if (st.rules.christmas_only) items.push({ key: "xmas", text: "The host asked for Christmas songs tonight." });
  if (st.rules.adds_paused) items.push({ key: "paused", text: "Requests are paused for a moment. You can still vote." });
  if (st.me?.muted) items.push({ key: "muted", text: "The host has paused your requests. You can still vote." });
  if (connected && !st.player.online) items.push({ key: "player", text: "The music player is reconnecting. Your songs are safe.", tone: "warn" });
  if (!items.length && connected) return null;
  return (
    <div className="g-banners">
      {!connected && (
        <div className="g-banner warn offline">
          <span>{struggling ? "No connection. This is the queue as we last saw it." : "Reconnecting…"}</span>
          <button className="g-link" onClick={retry}>
            Try now
          </button>
        </div>
      )}
      {items.map((b) => (
        <div key={b.key} className={`g-banner ${b.tone ?? ""}${b.key === "ann" ? " ann" : ""}`}>
          <span>{b.text}</span>
          {b.key === "ann" && (
            <button className="g-put-away" onClick={() => hideAnn(b.text)} aria-label="Hide this announcement">
              <IconClose size={18} />
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

function TabBtn({ on, onClick, label, icon, badge }: { on: boolean; onClick: () => void; label: string; icon: ReactNode; badge?: string | number }) {
  return (
    <button className={`g-tab${on ? " on" : ""}`} onClick={onClick} aria-current={on ? "page" : undefined}>
      {icon}
      <span>{label}</span>
      {!!badge && <b className="g-badge">{badge}</b>}
    </button>
  );
}
