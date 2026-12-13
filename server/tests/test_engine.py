import pytest

from app.engine import PartyEngine, RuleError
from app.models import Track


class Clock:
    def __init__(self, t: float = 1_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def tick(self, s: float = 1.0) -> None:
        self.t += s


def T(n: int | str, title: str | None = None, artist: str = "Artist", duration: int = 200) -> Track:
    return Track(video_id=f"vid{n}", title=title or f"Song {n}", artist=artist, duration=duration)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def eng(clock):
    return PartyEngine(clock=clock)


def guests(eng, *names):
    return [eng.join(n).id for n in names]


def test_join_requires_name_and_trims(eng):
    with pytest.raises(RuleError) as e:
        eng.join("   ")
    assert e.value.code == "bad_name"
    g = eng.join("  Santa   Claus  " + "x" * 50)
    assert g.name.startswith("Santa Claus")
    assert len(g.name) <= 24


def test_rejoin_keeps_id(eng):
    g = eng.join("Ana")
    g2 = eng.join("Ana B", guest_id=g.id)
    assert g2.id == g.id and g2.name == "Ana B"


def test_per_guest_limit(eng, clock):
    (a,) = guests(eng, "A")
    for i in range(5):
        clock.tick()
        eng.add(a, T(i))
    with pytest.raises(RuleError) as e:
        eng.add(a, T(99))
    assert e.value.code == "limit"
    eng.update_rules({"max_waiting_per_guest": 6})
    eng.add(a, T(99))


def test_limit_frees_up_after_play(eng, clock):
    eng.update_rules({"max_waiting_per_guest": 1})
    (a,) = guests(eng, "A")
    eng.add(a, T(1))
    track, source, item = eng.take_next()
    eng.track_started(track)
    clock.tick()
    eng.add(a, T(2))  # allowed: the first one is now playing


def test_locked_song_still_counts_toward_limit_in_dupe_check(eng):
    (a, b) = guests(eng, "A", "B")
    eng.add(a, T(1))
    eng.take_next()
    with pytest.raises(RuleError) as e:
        eng.add(b, T(1))
    assert e.value.code == "duplicate_queued"


def test_order_by_votes_then_time(eng, clock):
    a, b, c, d = guests(eng, "A", "B", "C", "D")
    i1 = eng.add(a, T(1)); clock.tick()
    i2 = eng.add(b, T(2)); clock.tick()
    i3 = eng.add(c, T(3)); clock.tick()
    eng.vote(d, i3.id, 1)
    eng.vote(a, i3.id, 1)
    eng.vote(c, i2.id, 1)
    order = [q.id for q in eng.ordered_queue()]
    assert order == [i3.id, i2.id, i1.id]


def test_tie_goes_to_earlier(eng, clock):
    a, b, c = guests(eng, "A", "B", "C")
    i1 = eng.add(a, T(1)); clock.tick()
    i2 = eng.add(b, T(2)); clock.tick()
    eng.vote(c, i2.id, 1)
    eng.vote(c, i1.id, 1)
    assert [q.id for q in eng.ordered_queue()] == [i1.id, i2.id]


def test_downvotes_and_vote_change(eng, clock):
    a, b, c = guests(eng, "A", "B", "C")
    i1 = eng.add(a, T(1)); clock.tick()
    i2 = eng.add(b, T(2)); clock.tick()
    eng.vote(c, i1.id, -1)
    assert [q.id for q in eng.ordered_queue()] == [i2.id, i1.id]
    eng.vote(c, i1.id, 1)  # change mind
    assert i1.score == 1
    eng.vote(c, i1.id, 0)  # clear
    assert i1.score == 0
    eng.update_rules({"allow_downvotes": False})
    with pytest.raises(RuleError):
        eng.vote(c, i1.id, -1)


def test_fairness_one_guest_cannot_fill_top(eng, clock):
    a, b, c = guests(eng, "A", "B", "C")
    hog = []
    for i in range(5):
        hog.append(eng.add(a, T(i))); clock.tick()
    eng.add(b, T(10)); clock.tick()
    eng.add(c, T(11)); clock.tick()
    eng.add(b, T(12)); clock.tick()
    # Hog's songs get lots of votes
    for q in hog:
        eng.vote(b, q.id, 1)
        eng.vote(c, q.id, 1)
    order = eng.ordered_queue()
    top5 = [q.guest_id for q in order[:5]]
    assert top5.count(a) <= 2
    # never two of A's songs in a row while others are available
    for x, y in zip(top5, top5[1:]):
        assert not (x == a and y == a)
    # everyone's songs still present, and the hog's best songs are still ahead of others' unvoted ones
    assert len(order) == 8
    assert order[0].guest_id == a


def test_fairness_when_only_one_guest(eng, clock):
    (a,) = guests(eng, "A")
    for i in range(4):
        eng.add(a, T(i)); clock.tick()
    assert len(eng.ordered_queue()) == 4  # nothing dropped


def test_duplicate_blocked_by_id_and_by_normalised_title(eng, clock):
    a, b = guests(eng, "A", "B")
    eng.add(a, Track("x1", "Last Christmas", "Wham!", 260))
    with pytest.raises(RuleError) as e:
        eng.add(b, Track("x1", "Last Christmas", "Wham!", 260))
    assert e.value.code == "duplicate_queued"
    with pytest.raises(RuleError):
        eng.add(b, Track("x2", "Last Christmas (Remastered)", "Wham!", 262))
    # different artist's cover is fine
    eng.add(b, Track("x3", "Last Christmas", "Taylor Swift", 230))


def test_recently_played_blocked_then_allowed(eng, clock):
    (a,) = guests(eng, "A")
    eng.add(a, T(1))
    t, _, _ = eng.take_next()
    eng.track_started(t)
    with pytest.raises(RuleError) as e:
        eng.add(a, T(1))
    assert e.value.code == "duplicate_playing"
    eng.track_started(T(2))  # moves song 1 to history
    with pytest.raises(RuleError) as e:
        eng.add(a, T(1))
    assert e.value.code == "duplicate_recent"
    clock.tick(91 * 60)
    eng.touch(a)
    eng.add(a, T(1))


def test_max_length(eng):
    (a,) = guests(eng, "A")
    with pytest.raises(RuleError) as e:
        eng.add(a, T(1, duration=9 * 60))
    assert e.value.code == "too_long"
    eng.update_rules({"max_song_seconds": 10 * 60})
    eng.add(a, T(1, duration=9 * 60))


def test_skip_requires_majority_of_active(eng, clock):
    ids = guests(eng, "A", "B", "C", "D")
    eng.track_started(T(1))
    assert eng.skip_needed() == 3  # more than half of 4
    assert not eng.vote_skip(ids[0])
    assert not eng.vote_skip(ids[1])
    assert eng.vote_skip(ids[2])


def test_skip_ignores_inactive_guests(eng, clock):
    ids = guests(eng, "A", "B", "C", "D", "E", "F")
    clock.tick(11 * 60)  # everyone idle
    eng.touch(ids[0]); eng.touch(ids[1]); eng.touch(ids[2])
    eng.track_started(T(1))
    assert eng.skip_needed() == 2
    eng.vote_skip(ids[0])
    assert eng.vote_skip(ids[1])


def test_skip_votes_reset_on_new_track(eng):
    a, b, c = guests(eng, "A", "B", "C")
    eng.track_started(T(1))
    eng.vote_skip(a)
    eng.track_started(T(2))
    assert eng.skip_votes == set()


def test_unvote_skip(eng):
    a, b, c = guests(eng, "A", "B", "C")
    eng.track_started(T(1))
    eng.vote_skip(a)
    eng.vote_skip(a, on=False)
    assert not eng.skip_votes


def test_host_move_to_top_and_remove(eng, clock):
    a, b = guests(eng, "A", "B")
    i1 = eng.add(a, T(1)); clock.tick()
    i2 = eng.add(b, T(2)); clock.tick()
    eng.vote(a, i1.id, 1)
    eng.move_to_top(i2.id)
    assert eng.ordered_queue()[0].id == i2.id
    eng.remove(i1.id, as_host=True)
    assert [q.id for q in eng.ordered_queue()] == [i2.id]


def test_guest_can_only_remove_own(eng):
    a, b = guests(eng, "A", "B")
    i1 = eng.add(a, T(1))
    with pytest.raises(RuleError) as e:
        eng.remove(i1.id, guest_id=b)
    assert e.value.code == "not_yours"
    eng.remove(i1.id, guest_id=a)


def test_mute_and_ban(eng, clock):
    a, b = guests(eng, "A", "B")
    ib = eng.add(b, T(5))
    eng.vote(b, ib.id, 1)
    eng.set_muted(a, True)
    with pytest.raises(RuleError) as e:
        eng.add(a, T(1))
    assert e.value.code == "muted"
    eng.vote(a, ib.id, 1)  # muted guests can still vote
    eng.set_muted(a, False)
    eng.add(a, T(1))
    eng.set_banned(a, True)
    assert all(q.guest_id != a for q in eng.queue.values())
    assert a not in ib.up
    with pytest.raises(RuleError) as e:
        eng.vote(a, ib.id, 1)
    assert e.value.code == "banned"
    with pytest.raises(RuleError):
        eng.join("A again", guest_id=a)


def test_adds_paused(eng):
    (a,) = guests(eng, "A")
    eng.update_rules({"adds_paused": True})
    with pytest.raises(RuleError) as e:
        eng.add(a, T(1))
    assert e.value.code == "adds_paused"


def test_take_next_prefers_queue_then_filler(eng, clock):
    (a,) = guests(eng, "A")
    eng.filler.tracks = [T("f1"), T("f2")]
    eng.add(a, T(1))
    t, src, item = eng.take_next()
    assert src == "guest" and t.video_id == "vid1"
    # idempotent until it starts
    assert eng.take_next()[0].video_id == "vid1"
    eng.track_started(t)
    t2, src2, _ = eng.take_next()
    assert src2 == "filler" and t2.video_id == "vidf1"
    eng.track_started(t2)
    assert eng.now_playing.source == "filler"
    assert eng.take_next()[0].video_id == "vidf2"


def test_take_next_none_when_empty(eng):
    assert eng.take_next() is None


def test_release_locked_returns_to_queue(eng):
    (a,) = guests(eng, "A")
    eng.add(a, T(1))
    eng.take_next()
    assert not eng.queue
    eng.release_locked()
    assert len(eng.queue) == 1 and eng.locked_next is None


def test_external_track_is_shown(eng):
    np = eng.track_started(T("ext"))
    assert np.source == "external"


def test_external_start_of_a_queued_song_consumes_it(eng):
    (a,) = guests(eng, "A")
    item = eng.add(a, T(1))
    np = eng.track_started(T(1))
    assert np.item_id == item.id and not eng.queue


def test_votes_on_locked_song_rejected(eng):
    a, b = guests(eng, "A", "B")
    item = eng.add(a, T(1))
    eng.take_next()
    with pytest.raises(RuleError):
        eng.vote(b, item.id, 1)


def test_snapshot_roundtrip(eng, clock):
    a, b = guests(eng, "A", "B")
    i1 = eng.add(a, T(1)); clock.tick()
    eng.add(b, T(2)); clock.tick()
    eng.vote(b, i1.id, 1)
    eng.filler.tracks = [T("f1")]
    eng.take_next()  # locks i1
    eng.update_rules({"max_waiting_per_guest": 3, "tv_mode": "lyrics"})
    snap = eng.snapshot()
    other = PartyEngine(clock=clock)
    other.restore(snap)
    assert other.rules.max_waiting_per_guest == 3
    assert other.rules.tv_mode == "lyrics"
    # locked item is safely back in the queue, on top
    assert other.ordered_queue()[0].id == i1.id
    assert len(other.queue) == 2
    assert other.guests[a].name == "A"
    assert other.filler.tracks[0].video_id == "vidf1"


def test_public_state_shape(eng):
    a, b = guests(eng, "A", "B")
    item = eng.add(a, T(1))
    eng.vote(b, item.id, 1)
    st = eng.public_state(viewer=b)
    assert st["queue"][0]["added_by"] == "A"
    assert st["queue"][0]["my_vote"] == 1
    assert st["queue"][0]["mine"] is False
    assert st["now_playing"] is None


def test_rules_clamped(eng):
    eng.update_rules({"max_waiting_per_guest": 0, "max_song_seconds": 5, "tv_mode": "nope", "lyrics_size": "xl"})
    assert eng.rules.max_waiting_per_guest == 1
    assert eng.rules.max_song_seconds == 60
    assert eng.rules.tv_mode == "video_lyrics"
    assert eng.rules.lyrics_size == "xl"
