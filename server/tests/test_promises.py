"""What the screens say has to be what happens: the order, skips, "next", a song that was cut off, Undo."""
from __future__ import annotations

import asyncio
import json
import random
import time

import httpx
import pytest
from jukebox_agent.players.base import PlayerError
from rig import Rig, host_headers, join, search_ref, wait_for
from test_engine import Clock, T
from test_pear_load import FakePear
from test_pear_load import player as pear

from app.agent_link import AgentLink
from app.catalog.fake import TRACKS, FakeCatalog, FakeSpotify
from app.catalog.matcher import Candidate
from app.catalog.resolver import LookupError_, Resolver
from app.catalog.spotify import SpotifyChain, SpotifyEmbed
from app.conductor import Conductor
from app.engine import PartyEngine, RuleError
from app.lyrics.lrclib import LyricsService
from app.models import Track


# ---------------------------------------------------------------- the order
def random_party(seed: int) -> PartyEngine:
    r = random.Random(seed)
    e = PartyEngine(clock=Clock())
    who = [e.join(f"G{i}").id for i in range(r.randint(2, 6))]
    n = 0
    for g in who:
        for _ in range(r.randint(0, 5)):
            item = e.add(g, T(n))
            n += 1
            e.clock.tick()
            for v in who:
                if r.random() < 0.4:
                    e.vote(v, item.id, r.choice((1, 1, -1)))
    if e.queue and r.random() < 0.3:
        e.move_to_top(r.choice(list(e.queue)))
    return e


def test_the_order_on_the_phones_is_the_order_that_plays_whatever_the_votes():
    for seed in range(300):
        e = random_party(seed)
        shown = [q.track.video_id for q in e.ordered_queue()]
        played = []
        while got := e.take_next():
            e.track_started(got[0])
            played.append(got[0].video_id)
        assert played == shown, f"party {seed}"


def test_votes_let_one_song_follow_another_but_not_a_whole_run_of_them():
    e = PartyEngine(clock=Clock())
    a, b = e.join("Ana").id, e.join("Ben").id
    mine = [e.add(a, T(i)) for i in range(3)]
    e.add(b, T(9))
    e.track_started(e.take_next()[0])  # Ana's, without votes
    for q in mine[1:]:
        e.vote(b, q.id, 1)
    assert [q.guest_id for q in e.ordered_queue()] == [a, b, a]


# ----------------------------------------------------------- "plays next"
def test_a_song_that_comes_back_from_the_player_is_still_next():
    e = PartyEngine(clock=Clock())
    a, b = e.join("Ana").id, e.join("Ben").id
    first = e.add(a, T(1))
    other = e.add(b, T(2))
    e.take_next()
    e.vote(a, other.id, 1)
    e.release_locked()
    assert e.ordered_queue()[0] is first
    assert not e.public_state()["queue"][0]["pinned"]  # nobody moved it
    e.clock.tick()
    e.move_to_top(other.id)  # but the host still can
    assert e.ordered_queue()[0] is other


def test_a_song_that_was_next_before_a_restart_is_next_and_not_marked_as_moved():
    e = PartyEngine(clock=Clock())
    a = e.join("Ana").id
    e.add(a, T(1))
    e.add(a, T(2))
    e.take_next()
    back = PartyEngine(clock=e.clock)
    back.recover(e.snapshot())
    top = back.public_state()["queue"][0]
    assert top["video_id"] == T(1).video_id and not top["pinned"]


async def test_a_banned_guests_song_is_not_played_even_if_it_was_next(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a, b, H = await join(c, "Ana"), await join(c, "Ben"), await host_headers(c)
        for h, q in ((a, "toxic"), (b, "africa"), (a, "jingle bell rock")):
            await c.post("/api/add", json={"ref": await search_ref(c, h, q)}, headers=h)
        E = rig.party.engine
        await wait_for(lambda: E.now_playing and E.now_playing.is_playing, msg="playing")
        await rig.player.seek(rig.player.cur["duration"] - 8)
        await wait_for(lambda: rig.party.conductor.handed, msg="handed over")
        assert E.locked_next.guest_id == b["X-Guest-Id"]
        await c.post("/api/host/guest", json={"action": "ban", "guest_id": b["X-Guest-Id"]}, headers=H)
        assert not E.locked_next
        await wait_for(lambda: E.now_playing.track.title == "Jingle Bell Rock", 20, "the next guest's song")
        assert "Africa" not in [h.track.title for h in E.history]


# ------------------------------------------------------------------ skips
async def test_votes_that_become_enough_when_people_leave_do_skip(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        people = [await join(c, n) for n in ("Ana", "Ben", "Cleo", "Dan")]
        for q in ("toxic", "africa"):
            await c.post("/api/add", json={"ref": await search_ref(c, people[0], q)}, headers=people[0])
        E = rig.party.engine
        await wait_for(lambda: E.now_playing and E.now_playing.is_playing, msg="playing")
        await c.post("/api/skip", json={"on": True}, headers=people[1])
        await asyncio.sleep(1)
        assert E.now_playing.track.title == "Toxic"
        for g in people[:1] + people[2:]:
            E.guests[g["X-Guest-Id"]].last_seen = 0
        await wait_for(lambda: E.now_playing.track.title == "Africa", msg="skipped")


async def test_a_skip_that_failed_while_paused_is_tried_again():
    c = alone()
    c.link.ws, c.link.player_connected = object(), True
    c.engine.now_playing.is_playing = False
    c.skip_for = "aaaaaaaaaaa"
    tried = []

    async def skip(reason="host", video_id=None):
        tried.append(reason)
        return True

    c.skip = skip
    await c.tick()
    assert tried == ["retry"]


# ------------------------------------------------- the player goes away
def alone(duration: int = 200) -> Conductor:
    e = PartyEngine(clock=Clock())
    e.track_started(Track("aaaaaaaaaaa", "Song", "Artist", duration))
    e.now_playing.source = "guest"
    return Conductor(e, AgentLink(), None, None, lambda: None, clock=e.clock)


def test_the_clock_stops_when_the_player_goes_away():
    c = alone()
    c.clock.tick(50)
    c.player_gone()
    c.clock.tick(1000)
    assert c.remaining(c.engine.now_playing) == pytest.approx(150)
    c.player_gone()  # the agent reconnected and the player is still away
    assert c.was_playing


async def test_a_song_cut_off_by_the_party_pc_going_away_is_played_again():
    c = alone()
    given = []

    async def hand(track, action):
        given.append((track.video_id, action))
        return True

    c._hand = hand
    c.clock.tick(50)
    c.agent_gone()
    c.clock.tick(1000)
    c.player_is_empty()
    await c._start_again(c.engine.now_playing)
    assert given == [("aaaaaaaaaaa", "play_now")]


async def test_a_reconnect_tells_the_tv_where_the_song_is():
    c = alone()
    sent = []

    async def emit(msg, roles=None):
        sent.append(msg)

    c.emit = emit
    await c.on_track({"type": "track", "video_id": "aaaaaaaaaaa", "position": 42, "is_playing": True})
    assert [(m["position"], m["is_playing"]) for m in sent if m["type"] == "pos"] == [(42, True)]


async def test_an_agent_that_stands_by_leaves_the_queue_alone():
    fake = FakePear([f"s{i}" for i in range(60)], sel=50)
    p, gone = pear(fake), []

    async def req(method, path, **k):
        gone.append(path)

    p._req, p._last_video = req, "s50"
    p.standby = True
    await p._trim_played(fake.queue())
    assert not gone
    p.standby = False
    await p._trim_played(fake.queue())
    assert gone


# --------------------------------------------------- lookups that failed
class Flaky(FakeCatalog):
    def __init__(self):
        super().__init__()
        self.down = True

    def __getattribute__(self, name):
        got = super().__getattribute__(name)
        if name in ("search_videos", "get_video") and super().__getattribute__("down"):
            def fail(*a, **k):
                raise ConnectionError("no answer")
            return fail
        return got


async def test_words_and_video_are_looked_up_again_after_a_failure():
    calls = 0
    song = TRACKS[0]

    def lrclib(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectTimeout("slow")
        return httpx.Response(200, json={"trackName": song.title, "artistName": song.artist, "duration": song.duration,
                                         "syncedLyrics": "[00:01.00]one\n[00:02.00]two"})

    ly = LyricsService(httpx.AsyncClient(base_url="https://x", transport=httpx.MockTransport(lrclib)))
    e = PartyEngine()
    c = Conductor(e, AgentLink(), None, ly, lambda: None)
    await c._load_media(song, prefetch=True)
    e.track_started(song)
    await c._load_media(song)
    assert c.current_media()["lyrics"]["synced"]


async def test_no_video_is_only_remembered_if_someone_really_looked():
    cat = Flaky()
    r = Resolver(cat, FakeSpotify())
    with pytest.raises(LookupError_):
        await r.find_music_video(TRACKS[0])
    assert r.cache.get(("mv", TRACKS[0].video_id)) is None


async def test_words_are_fetched_for_a_song_that_was_on_before_a_restart():
    c = alone()
    asked = []

    async def load(track, prefetch=False):
        asked.append(track.video_id)

    c._load_media = load
    await c.on_track({"type": "track", "video_id": "aaaaaaaaaaa", "position": 42, "is_playing": True})
    await asyncio.sleep(0)
    assert asked == ["aaaaaaaaaaa"]


class Videos:
    """A catalogue that knows one song and a few videos of others."""

    def search_songs(self, query, limit=10):
        return [Candidate(Track("s0000000000", "Rare Song", "Someone", 200), "song", None)]

    def search_videos(self, query, limit=10):
        return [Candidate(Track(f"v000000000{i}", f"Rare Song live {i}", "Someone", 300 + i), "video", "MUSIC_VIDEO_TYPE_OMV")
                for i in range(3)]


async def test_videos_fill_a_short_list_with_the_party_pc_connected_too():
    r = Resolver(Videos(), FakeSpotify(), local_catalog=Videos)
    assert len(await r.search("rare song")) == 4


# ------------------------------------------------------------------- undo
def test_undo_puts_a_song_back_in_its_place_with_its_votes():
    e = PartyEngine(clock=Clock())
    a, b = e.join("Ana").id, e.join("Ben").id
    first = e.add(a, T(1))
    e.clock.tick()
    e.add(b, T(2))
    e.vote(b, first.id, 1)
    before = [(q.id, q.score) for q in e.ordered_queue()]
    e.remove(first.id, guest_id=a)
    with pytest.raises(RuleError):
        e.undo_remove(first.id, b)  # not theirs
    e.undo_remove(first.id, a)
    assert [(q.id, q.score) for q in e.ordered_queue()] == before
    with pytest.raises(RuleError):
        e.undo_remove(first.id, a)  # only once


def test_undo_keeps_to_the_rules():
    e = PartyEngine(clock=Clock())
    a = e.join("Ana").id
    item = e.add(a, T(1))
    e.remove(item.id, guest_id=a)
    e.add(a, T(1))
    with pytest.raises(RuleError) as err:
        e.undo_remove(item.id, a)
    assert err.value.code == "duplicate_queued"
    late = e.add(a, T(2))
    e.remove(late.id, guest_id=a)
    e.clock.tick(120)
    with pytest.raises(RuleError):
        e.undo_remove(late.id, a)


# ------------------------------------------------------------------ ideas
async def test_ideas_are_songs_that_can_be_added_right_now(rig):
    E = rig.party.engine
    E.filler.tracks = TRACKS[:8] + [Track("longlonglon", "Very Long", "X", 9999)]
    E._changed()
    async with httpx.AsyncClient(base_url=rig.url) as c:
        assert (await c.get("/api/ideas")).status_code == 401
        a = await join(c, "Ana")
        await wait_for(lambda: E.now_playing, msg="playing")
        await c.post("/api/add", json={"ref": f"yt:{TRACKS[3].video_id}"}, headers=a)
        got = (await c.get("/api/ideas", headers=a)).json()["results"]
        ids = {t["video_id"] for t in got}
        assert 0 < len(got) <= 6
        assert not ids & {TRACKS[3].video_id, "longlonglon", E.now_playing.track.video_id}
        assert (await c.post("/api/add", json={"ref": got[0]["ref"]}, headers=a)).json()["ok"]


# --------------------------------------------------------------- restarts
async def test_a_server_that_just_started_says_so_until_the_backup_is_in(tmp_path):
    rig = Rig(tmp_path)
    await rig.start_server()
    try:
        async with httpx.AsyncClient(base_url=rig.url) as c:
            assert (await c.get("/api/state")).json()["restoring"] is True
            rig.party.booted_at = time.time() - 60  # nobody is coming: this is what there is
            assert (await c.get("/api/state")).json()["restoring"] is False
            rig.party.booted_at = time.time()
            await rig.start_agent()
            await wait_for(lambda: rig.party.link.connected, msg="agent")
            assert (await c.get("/api/state")).json()["restoring"] is False
    finally:
        if rig.agent:
            await rig.stop_agent()
        await rig.stop_server()


# ------------------------------------------------------------- playlists
async def test_a_playlist_marks_what_is_already_queued_or_played(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        link = {"text": "https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV"}
        pl = (await c.post("/api/resolve", json=link, headers=a)).json()["items"]
        assert pl[2]["ref"].startswith("sp:") and not pl[2]["status"]
        await c.post("/api/add", json={"ref": pl[2]["ref"]}, headers=a)
        await c.post("/api/add", json={"ref": pl[3]["ref"]}, headers=a)
        again = (await c.post("/api/resolve", json=link, headers=a)).json()["items"]
        assert {again[2]["status"], again[3]["status"]} <= {"playing", "queued"}
        own = (await c.post("/api/add", json={"ref": pl[3]["ref"]}, headers=a)).json()
        assert "You've already added" in own["message"]


# ------------------------------------------------------ started by hand
async def test_a_song_started_by_hand_mid_song_is_left_to_finish(rig):
    E, p = rig.party.engine, rig.player
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        for q in ("toxic", "africa"):
            await c.post("/api/add", json={"ref": await search_ref(c, a, q)}, headers=a)
        await wait_for(lambda: E.now_playing and E.now_playing.is_playing, msg="playing")
        await p.seek(60)
        await wait_for(lambda: E.now_playing.position > 50, msg="a minute in")
        p.queue.insert(0, {"video_id": "byhandbyhan", "title": "By hand", "artist": "H", "duration": 200,
                           "album": None, "thumbnail": None})
        await p._advance()
        await wait_for(lambda: E.now_playing.track.title == "By hand", msg="it's on")
        await asyncio.sleep(5)
        assert E.now_playing.track.title == "By hand"
        await p.seek(192)
        await wait_for(lambda: E.now_playing.track.title == "Africa", 15, "the party goes on after it")


# ------------------------------------------------- the party playlist
async def test_playlist_songs_survive_a_search_that_is_down(monkeypatch):
    e = PartyEngine()
    r = Resolver(FakeCatalog(), FakeSpotify())
    c = Conductor(e, AgentLink(), r, None, lambda: None)
    real, down, quick = r.match_source, True, asyncio.sleep

    async def match(src):
        if down:
            raise LookupError_("down", "no answer")
        return await real(src)

    r.match_source = match
    monkeypatch.setattr("app.conductor.asyncio.sleep", lambda s: quick(0.001))
    await c.set_filler("https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV")
    n = len(e.filler.pending)
    await quick(0.3)
    assert n and len(e.filler.pending) == n and not e.filler.tracks
    down = False
    await wait_for(lambda: not e.filler.pending, 5, "looked up after all")
    assert e.filler.tracks


# ---------------------------------------------------------- just played
def test_just_played_is_in_the_order_it_was_heard():
    e = PartyEngine(clock=Clock())
    a = e.join("Ana").id
    for i in range(3):
        e.add(a, T(i))
        e.clock.tick()
    e.track_started(e.take_next()[0])
    e.played_elsewhere([T(1).video_id])  # while the line was down
    e.track_started(T(2))
    assert [h["title"] for h in e.public_state()["recent"]] == [T(1).title, T(0).title]


def test_a_song_from_an_old_backup_did_not_just_play():
    e = PartyEngine(clock=Clock())
    a = e.join("Ana").id
    e.add(a, T(0))
    e.track_started(e.take_next()[0])
    back = PartyEngine(clock=e.clock)
    snap = e.snapshot()
    e.clock.tick(48 * 3600)
    back.recover(snap)
    back.track_started(T(5))
    assert back.search_dupe_hint(T(0).video_id, T(0).title, T(0).artist) is None


# ------------------------------------------------------------ the agent
async def test_a_command_ends_when_a_new_agent_connection_takes_over():
    class Line:
        async def send_text(self, text): ...
        async def send_json(self, msg): ...
        async def close(self, **k): ...

    link = AgentLink()
    await link.attach(Line(), {"player_connected": True})
    cmd = asyncio.create_task(link.command("play_now", timeout=20))
    await asyncio.sleep(0.05)
    await link.attach(Line(), {"player_connected": True})
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(cmd, 1)


# ------------------------------------------------------- another evening
def test_a_backup_from_another_evening_brings_only_what_the_host_set_up():
    e = PartyEngine(clock=Clock())
    ana, troll = e.join("Ana").id, e.join("Troll").id
    for i in range(3):
        e.add(ana, T(i))
        e.clock.tick()
    e.track_started(e.take_next()[0])
    e.announce("Test test")
    e.set_banned(troll, True)
    e.filler.name, e.filler.tracks = "Party", [T(9)]
    e.rules.max_waiting_per_guest = 3
    new = PartyEngine(clock=e.clock)
    new.recover(e.snapshot(), same_party=False)
    st = new.public_state()
    assert not st["queue"] and not st["now_playing"] and not st["recent"] and not st["announcement"]
    assert new.rules.max_waiting_per_guest == 3 and new.filler.tracks and new.guests[troll].banned
    assert ana not in new.guests


async def test_songs_from_a_trial_evening_dont_start_the_party(tmp_path):
    r = Rig(tmp_path)
    await r.start_server()
    await r.start_agent()
    try:
        async with httpx.AsyncClient(base_url=r.url) as c:
            a = await join(c, "Tester")
            for q in ("toxic", "africa"):
                await c.post("/api/add", json={"ref": await search_ref(c, a, q)}, headers=a)
        file = r.tmp / "agent-state" / "snapshot.json"
        await wait_for(lambda: file.exists() and "Africa" in file.read_text(encoding="utf-8"), msg="backed up")
        await asyncio.sleep(0.5)
        await r.stop_agent()
        await wait_for(lambda: not r.party.link.connected, msg="agent gone")
        await r.stop_server()
        snap = json.loads(file.read_text(encoding="utf-8"))
        snap["taken_at"] -= 2 * 86400
        file.write_text(json.dumps(snap), encoding="utf-8")
        r.player.cur, r.player.playing, r.player.queue = None, False, []
        await r.start_server()
        await r.start_agent()
        await wait_for(lambda: r.party.conductor.ready, msg="back")
        await asyncio.sleep(2)
        assert not r.party.engine.queue and not r.party.engine.now_playing and r.player.cur is None
    finally:
        await r.stop_agent()
        await asyncio.sleep(0.2)
        await r.stop_server()


# ------------------------------------------------------- after Christmas
def _backup(url: str, rules: dict) -> dict:
    e = PartyEngine(clock=Clock())
    e.filler.name, e.filler.source_url, e.filler.tracks = "Some list", url, [T(1), T(2)]
    snap = e.snapshot()
    snap["rules"] = {**{k: v for k, v in snap["rules"].items() if k != "theme"}, **rules}
    return snap


@pytest.mark.parametrize("same_party", [True, False])
def test_a_backup_from_before_doesnt_bring_the_christmas_playlist_back(same_party):
    old = "https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV"
    e = PartyEngine(clock=Clock())
    e.filler.name, e.filler.tracks = "Throwback Party", [T(5)]
    e.recover(_backup(old, {"christmas_only": True, "max_waiting_per_guest": 20}), same_party)
    assert e.filler.name == "Throwback Party"
    assert e.rules.max_waiting_per_guest == 20 and e.rules.theme == ""  # the host's other settings stay
    # a list the host picked stays, and so does the Christmas one if they pick it from now on
    for snap in (_backup("https://open.spotify.com/playlist/mine", {"christmas_only": False}), _backup(old, {"theme": "Xmas"})):
        e = PartyEngine(clock=Clock())
        e.recover(snap, same_party)
        assert e.filler.name == "Some list"


def test_the_christmas_playlist_left_in_the_live_settings_isnt_used(monkeypatch):
    from app.config import PARTY_PLAYLIST, Settings
    monkeypatch.setenv("FILLER_URL", "https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV")
    assert Settings().default_filler_url == PARTY_PLAYLIST
    monkeypatch.setenv("FILLER_URL", "https://open.spotify.com/playlist/mine")
    assert Settings().default_filler_url.endswith("mine")
    monkeypatch.setenv("FILLER_URL", "")
    assert Settings().default_filler_url == ""  # none at all
    monkeypatch.delenv("FILLER_URL")
    assert Settings().default_filler_url == PARTY_PLAYLIST


def test_tonights_theme_is_shown_and_blocks_nothing():
    e = PartyEngine(clock=Clock())
    e.update_rules({"theme": "  80s\n and\t90s  "})
    assert e.public_state()["rules"]["theme"] == "80s and 90s"
    e.update_rules({"theme": "x" * 200})
    assert len(e.rules.theme) == 40
    with pytest.raises(ValueError):
        e.update_rules({"theme": 5})
    assert e.add(e.join("Ana").id, T(1))


# ------------------------------------------------------------- fairness
def test_votes_beat_a_third_song_when_only_the_last_one_is_within_the_limit():
    e = PartyEngine(clock=Clock())
    g = {n: e.join(n).id for n in ("A", "B", "C", "V")}
    for i, who in enumerate("BCBA"):
        e.clock.tick()
        e.add(g[who], T(i))
        e.track_started(e.take_next()[0])
    e.clock.tick()
    a, b = e.add(g["A"], T(10)), e.add(g["B"], T(11))
    for v in ("V", "C"):
        e.vote(g[v], a.id, 1)
    assert [q.id for q in e.ordered_queue()] == [a.id, b.id]


# ------------------------------------------------------------- playlists
async def test_spotify_not_answering_is_said_in_words(rig):
    def down(*a):
        raise httpx.ConnectTimeout("no answer")

    sp = rig.party.resolver.spotify
    sp.get_track = sp.get_collection = down
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a, h = await join(c, "Ana"), await host_headers(c)
        for url, body, who in (("/api/resolve", {"text": "https://open.spotify.com/track/" + "a" * 22}, a),
                               ("/api/host/filler", {"url": "https://open.spotify.com/playlist/" + "b" * 22}, h)):
            r = await c.post(url, json=body, headers=who)
            assert 400 <= r.status_code < 500 and "Spotify isn't answering" in r.text


async def test_every_song_sent_gets_an_answer(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        refs = [f"yt:{t.video_id}" for t in TRACKS[:8]]
        got = (await c.post("/api/add_many", json={"refs": refs}, headers=a)).json()["results"]
        assert [x["ref"] for x in got] == refs
        assert {x["code"] for x in got if not x.get("ok")} == {"limit"}
        rig.party.engine.guests[a["X-Guest-Id"]].muted = True
        got = (await c.post("/api/add_many", json={"refs": refs[6:]}, headers=a)).json()["results"]
        assert [x["code"] for x in got] == ["muted", "muted"]


def test_the_player_says_how_long_a_playlist_song_is():
    e = PartyEngine(clock=Clock())
    e.filler.tracks = [Track("nodur000001", "No length", "X", 0)]
    e.take_next()
    e.track_started(Track("nodur000001", "No length", "X", 200))
    assert e.now_playing.source == "filler" and e.now_playing.track.duration == 200


# ------------------------------------------------- banned on the way in
async def test_a_song_banned_while_it_is_handed_over_does_not_play(rig):
    E, p = rig.party.engine, rig.player
    real = p.queue_next

    async def slow(*a, **k):
        await real(*a, **k)
        await asyncio.sleep(1.5)

    async with httpx.AsyncClient(base_url=rig.url) as c:
        good, troll, h = await join(c, "Good"), await join(c, "Troll"), await host_headers(c)
        await c.post("/api/add", json={"ref": await search_ref(c, good, "africa")}, headers=good)
        await wait_for(lambda: E.now_playing and E.now_playing.is_playing, msg="playing")
        p.queue_next = slow
        await c.post("/api/add", json={"ref": await search_ref(c, troll, "toxic")}, headers=troll)
        await c.post("/api/add", json={"ref": await search_ref(c, good, "wannabe")}, headers=good)
        await p.seek(p.cur["duration"] - 9)
        await wait_for(lambda: E.locked_next, msg="on its way")
        await c.post("/api/host/guest", json={"guest_id": troll["X-Guest-Id"], "action": "ban"}, headers=h)
        seen = set()
        end = time.time() + 14
        while time.time() < end and "Wannabe" not in seen:
            seen.add(p.cur["title"])
            await asyncio.sleep(0.05)
        assert "Wannabe" in seen and "Toxic" not in seen


async def test_pears_own_copy_further_down_isnt_taken_for_the_one_just_added():
    fake = FakePear(["cur", "r1", "r2", "new", "r3"], sel=0)
    p = pear(fake)

    async def insert():
        await asyncio.sleep(0.7)  # Pear takes a moment
        fake.ids.insert(1, "new")

    late = asyncio.create_task(insert())
    assert await p._check_inserted("new", wait=3) == 1
    await late


# ------------------------------------------ songs YouTube Music skips
class SkippyPear(FakePear):
    """Pear with songs it accepts and then passes over without a word, playing whatever comes after."""

    def __init__(self, ids: list[str], sel: int, silent: set[str]):
        super().__init__(ids, sel)
        self.silent, self.player, self.started = silent, None, []

    async def go(self, i: int) -> None:
        while self.ids[i] in self.silent:
            i += 1
        self.sel = i
        self.started.append(self.ids[i])
        await self.player._on_message({"type": "VIDEO_CHANGED", "song": {"videoId": self.ids[i], "title": self.ids[i],
                                                                        "artist": "x", "songDuration": 200}}, self.emit)

    async def emit(self, msg: dict) -> None: ...

    async def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/queue" and request.method == "PATCH":
            await self.go(json.loads(request.content)["index"])
            return httpx.Response(204)
        if request.method == "DELETE":
            i = int(request.url.path.rsplit("/", 1)[1])
            del self.ids[i]
            self.sel -= i < self.sel
            return httpx.Response(204)
        return await super().handler(request)


async def test_a_song_pear_passes_over_is_reported_and_leaves_no_copies():
    # handed over once already and skipped: the old copy is still there, before the autoplay song that came on
    fake = SkippyPear(["ours", "X", "auto1", "auto2", "auto3"], 2, {"X"})
    p = fake.player = pear(fake)
    await fake.go(2)
    with pytest.raises(PlayerError, match="skipped the song"):
        await p._play_now("X")
    assert "X" not in fake.ids
    assert fake.started == ["auto1", "auto2", "auto2"]  # never back to an earlier one


async def test_a_song_handed_twice_to_a_slow_pear_plays_once():
    fake = SkippyPear(["cur", "new", "new", "r1"], 0, set())
    p = fake.player = pear(fake)
    await fake.go(0)
    await p.queue_next("new")
    await asyncio.sleep(1.3)
    assert fake.ids == ["cur", "new", "r1"]


# ------------------------------------------------------ paused at the PC
async def test_votes_dont_start_music_that_was_paused_at_the_pc(rig):
    E, p = rig.party.engine, rig.player
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        for q in ("toxic", "africa"):
            await c.post("/api/add", json={"ref": await search_ref(c, a, q)}, headers=a)
        await wait_for(lambda: E.now_playing and E.now_playing.is_playing, msg="playing")
        await p.pause()
        await wait_for(lambda: not E.now_playing.is_playing, msg="paused there")
        r = await c.post("/api/skip", json={"on": True}, headers=a)
        assert r.status_code == 400 or r.status_code == 409
        assert "paused" in r.text and E.now_playing.track.title == "Toxic" and not p.playing


async def test_a_new_song_replaces_autoplay_that_had_nothing_to_give_way_to(rig):
    E, p = rig.party.engine, rig.player
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "toxic")}, headers=a)
        await wait_for(lambda: E.now_playing and E.now_playing.is_playing, msg="playing")
        await p.seek(p.cur["duration"] - 1)
        await wait_for(lambda: E.now_playing.source == "external", msg="autoplay")
        await asyncio.sleep(4)
        await c.post("/api/add", json={"ref": await search_ref(c, a, "africa")}, headers=a)
        await wait_for(lambda: E.now_playing.track.title == "Africa", 8, "the guest's song")


def test_the_song_that_is_on_isnt_just_played():
    e = PartyEngine(clock=Clock())
    a = e.join("Ana").id
    for i in range(3):
        e.add(a, T(i))
        e.clock.tick()
    for _ in range(2):
        e.track_started(e.take_next()[0])
    e.played_elsewhere([T(0).video_id])  # the agent's overlap: we knew that one
    assert [h["title"] for h in e.public_state()["recent"]] == [T(0).title]


def test_votes_down_stop_counting_when_they_are_switched_off():
    e = PartyEngine(clock=Clock())
    a, b = e.join("Ana").id, e.join("Ben").id
    item = e.add(a, T(0))
    e.vote(b, item.id, -1)
    e.update_rules({"allow_downvotes": False})
    assert item.score == 0


def test_spotify_being_down_isnt_a_wrong_link():
    def answer(status):
        return SpotifyEmbed(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status))))

    assert SpotifyChain(answer(404)).get_track("x") is None
    assert SpotifyChain(answer(503), answer(404)).get_track("x") is None
    with pytest.raises(httpx.HTTPError):
        SpotifyChain(answer(404), answer(503)).get_collection("playlist", "x")


# ------------------------------------------------ small things that add up
class OneArtist(FakeCatalog):
    titles = ("Crazy Love", "Another Brick in the Wall, Pt. 2", "Santa Claus Is Coming to Town")

    def search_songs(self, query, limit=10):
        return [Candidate(Track(f"alt{i:08d}", t, "The Band", 200), "song", "MUSIC_VIDEO_TYPE_ATV")
                for i, t in enumerate(self.titles)]


@pytest.mark.parametrize(("blocked", "swap"), [
    ("Crazy in Love", []), ("Another Brick in the Wall, Pt. 1", []),
    ("Santa Claus Is Comin' to Town", ["Santa Claus Is Coming to Town"])])
async def test_a_blocked_song_is_only_swapped_for_the_same_song(blocked, swap):
    alts = await Resolver(OneArtist(), FakeSpotify()).playable_alternatives(Track("x" * 11, blocked, "The Band", 200))
    assert [t.title for t in alts] == swap


async def test_a_live_stream_in_the_party_playlist_is_left_out():
    e = PartyEngine()
    c = Conductor(e, AgentLink(), Resolver(FakeCatalog(), FakeSpotify()), None, lambda: None)
    items = [Track("a" * 11, "Song", "A", 200).to_dict(), Track("b" * 11, "24/7 radio", "B", 0).to_dict()]

    async def resolve(_):
        return {"kind": "playlist", "name": "Mix", "items": items}

    c.resolver.resolve_text = resolve
    await c.set_filler("https://x")
    assert [t.title for t in e.filler.tracks] == ["Song"]


async def test_a_skip_that_is_refused_leaves_the_pause_on(rig):
    con = rig.party.conductor
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a, h = await join(c, "Ana"), await host_headers(c)
        await c.post("/api/add", json={"ref": await search_ref(c, a, "toxic")}, headers=a)
        await wait_for(lambda: rig.party.engine.now_playing, msg="playing")
        await c.post("/api/host/player", json={"action": "pause"}, headers=h)
        await rig.stop_agent()
        await wait_for(lambda: not con.ready, msg="agent gone")
        r = await c.post("/api/host/player", json={"action": "skip"}, headers=h)
        assert r.json()["code"] == "player_offline" and con.host_paused
