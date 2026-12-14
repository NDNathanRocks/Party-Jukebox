"""Keeping Pear responsive: a slow Pear must never get the same song inserted again and again (that grew its
queue by a copy every 7 s until it froze with a "wait or quit" dialog), and video pairs come from around the
song that's playing, not the start of a long queue."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent"))

from jukebox_agent.players.pear import PearPlayer, queue_counterparts  # noqa: E402


def item(vid: str, selected: bool = False, mv: str | None = None) -> dict:
    r = {"videoId": vid, "title": {"runs": [{"text": vid}]}, "selected": selected}
    if not mv:
        return {"playlistPanelVideoRenderer": r}
    return {"playlistPanelVideoWrapperRenderer": {
        "primaryRenderer": {"playlistPanelVideoRenderer": r},
        "counterpart": [{
            "counterpartRenderer": {"playlistPanelVideoRenderer": {"videoId": mv, "lengthText": {"runs": [{"text": "3:00"}]}}},
            "segmentMap": {"segment": [{"primaryVideoStartTimeMilliseconds": "0",
                                        "counterpartVideoStartTimeMilliseconds": "500",
                                        "durationMilliseconds": "170000"}]},
        }],
    }}


class FakePear:
    """Pear's queue API, optionally slow to answer."""

    def __init__(self, ids: list[str], sel: int, delay: float = 0.0):
        self.ids, self.sel, self.delay = list(ids), sel, delay
        self.posts: list[str] = []

    def queue(self) -> dict:
        return {"items": [item(v, i == self.sel) for i, v in enumerate(self.ids)]}

    async def handler(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(self.delay)
        path = request.url.path
        if path == "/api/v1/queue" and request.method == "GET":
            return httpx.Response(200, json=self.queue())
        if path == "/api/v1/queue" and request.method == "POST":
            import json
            vid = json.loads(request.content)["videoId"]
            self.posts.append(vid)
            self.ids.insert(self.sel + 1, vid)
            return httpx.Response(204)
        return httpx.Response(204)


def player(fake: FakePear) -> PearPlayer:
    p = PearPlayer(state_dir=ROOT / "sim" / ".state-test")
    p.token = "t"
    p.http = httpx.AsyncClient(base_url="http://pear", transport=httpx.MockTransport(fake.handler))
    return p


def test_queue_next_retry_does_not_insert_a_second_copy():
    async def go():
        fake = FakePear(["a", "b", "cur"], sel=2)
        p = player(fake)
        p._last_video = "cur"
        await p.queue_next("new")
        # the server timed out waiting and asks again: the song is already next, so no new insert
        await p.queue_next("new")
        return fake

    fake = asyncio.run(go())
    assert fake.posts == ["new"]
    assert fake.ids.count("new") == 1


def test_overlapping_queue_next_calls_insert_once():
    async def go():
        fake = FakePear(["cur"], sel=0, delay=0.05)
        p = player(fake)
        p._last_video = "cur"
        await asyncio.gather(p.queue_next("new"), p.queue_next("new"), p.queue_next("new"))
        return fake

    fake = asyncio.run(go())
    assert fake.posts == ["new"]


def test_queue_next_inserts_again_once_the_copy_has_played():
    async def go():
        fake = FakePear(["cur"], sel=0)
        p = player(fake)
        p._last_video = "cur"
        await p.queue_next("new")
        fake.sel = 1  # "new" played and is now behind us; the guest added it again later
        fake.ids.append("other")
        fake.sel = 2
        p._q_cache = None
        await p.queue_next("new")
        return fake

    fake = asyncio.run(go())
    assert fake.posts == ["new", "new"]


def test_pairs_come_from_around_the_current_song_in_a_long_queue():
    items = [item(f"s{i}", i == 150, mv=f"m{i}") for i in range(200)]
    pairs = queue_counterparts({"items": items}, limit=80)
    ids = [p["video_id"] for p in pairs]
    assert len(ids) == 80
    assert "s150" in ids and "s151" in ids and "s199" in ids
    assert "s0" not in ids


def test_server_backs_off_after_a_failed_hand_off():
    """Measured Dec 13: queue_next timed out 209 times, every 7 s, for an hour. Each failure must wait longer."""
    from app.agent_link import AgentLink
    from app.conductor import Conductor
    from app.engine import PartyEngine
    from app.models import Track

    async def go():
        now = [1000.0]
        engine = PartyEngine(clock=lambda: now[0])
        link = AgentLink()
        link.ws = object()  # connected
        link.player_connected = True
        sent: list[tuple[float, str]] = []

        async def command(action, timeout=8.0, **args):
            sent.append((now[0], action))
            raise TimeoutError("player slow")

        link.command = command  # type: ignore[method-assign]
        c = Conductor(engine, link, None, None, lambda: None, clock=lambda: now[0])
        g = engine.join("Ana")
        engine.add(g.id, Track("q1", "Queued", "Band", 200))
        engine.track_started(Track("cur", "Playing", "Band", 200))
        engine.update_position(195.0, True)
        for _ in range(120):  # 60 s of ticks
            await c.tick()
            now[0] += 0.5
        return sent

    sent = asyncio.run(go())
    tries = [t for t, a in sent if a == "queue_next"]
    assert 2 <= len(tries) <= 5, tries
    gaps = [b - a for a, b in zip(tries, tries[1:])]
    assert all(b >= a for a, b in zip(gaps, gaps[1:])), gaps  # waits grow


def test_insert_that_timed_out_but_landed_is_not_repeated():
    """The Dec 13 case: Pear did the insert but answered too late. The retry must find it, not add another."""
    async def go():
        fake = FakePear(["cur"], sel=0)
        orig = fake.handler

        async def slow_post(request: httpx.Request) -> httpx.Response:
            res = await orig(request)
            if request.method == "POST":
                raise httpx.ReadTimeout("late", request=request)
            return res

        p = player(fake)
        p.http = httpx.AsyncClient(base_url="http://pear", transport=httpx.MockTransport(slow_post))
        p._last_video = "cur"
        await p._queue()  # a fresh read from just before, without the song
        try:
            await p.queue_next("new")
        except httpx.ReadTimeout:
            pass
        await p.queue_next("new")
        return fake

    fake = asyncio.run(go())
    assert fake.posts == ["new"]
