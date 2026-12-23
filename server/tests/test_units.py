"""Small rules with no server involved."""
from app.engine import Filler, PartyEngine
from app.lyrics.lrclib import acceptable
from app.models import Track
from app.ratelimit import RateLimiter


def T(i, title="Song", artist="A", dur=200):
    return Track(f"vid{i:08d}", title, artist, dur)


def test_instrumental_of_another_song_is_not_accepted():
    t = T(1, "Dancing Queen", "ABBA")
    assert not acceptable(t, {"instrumental": True, "trackName": "Sleigh Ride", "artistName": "Boston Pops", "duration": 200})
    assert acceptable(t, {"instrumental": True, "trackName": "Dancing Queen", "artistName": "ABBA", "duration": 200})


def test_filler_skips_a_song_a_guest_just_had():
    e = PartyEngine(clock=lambda: 1000.0)
    a, b = T(1, "Hit"), T(2, "Other")
    e.filler = Filler(tracks=[a, b])
    g = e.join("Ana")
    e.add(g.id, a)
    e.take_next()
    e.track_started(a)
    e.track_started(T(9, "Something else"))
    assert e.take_next()[0].title == "Other"


def test_filler_still_plays_when_everything_was_played_recently():
    e = PartyEngine(clock=lambda: 1000.0)
    a = T(1, "Hit")
    e.filler = Filler(tracks=[a])
    g = e.join("Ana")
    e.add(g.id, a)
    e.take_next()
    e.track_started(a)
    e.track_started(T(9, "Something else"))
    assert e.take_next()[0].title == "Hit"


def test_rate_limiter_forgets_idle_callers():
    now = [0.0]
    r = RateLimiter(clock=lambda: now[0])
    for i in range(3000):
        r.allow("join", str(i), 60, 60)
    now[0] = 5000
    for i in range(600):
        r.allow("join", "x", 6000, 6000)
    assert len(r._b) < 100


def test_names_lose_invisible_and_direction_characters():
    e = PartyEngine()
    assert e.join("A\u202ena\u200b\x07").name == "Ana"
