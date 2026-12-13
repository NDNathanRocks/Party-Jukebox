import pytest

from app.catalog.links import find_link
from app.catalog.matcher import Candidate, SourceTrack, choose
from app.lyrics.lrclib import acceptable, parse_lrc
from app.models import Track
from app.textnorm import core_title, song_key


@pytest.mark.parametrize("text,kind,id_", [
    ("https://open.spotify.com/track/0bYg9bo50gSsH3LtXe2SQn?si=abc123", "spotify_track", "0bYg9bo50gSsH3LtXe2SQn"),
    ("Check this out! https://open.spotify.com/intl-de/track/0bYg9bo50gSsH3LtXe2SQn", "spotify_track", "0bYg9bo50gSsH3LtXe2SQn"),
    ("spotify:track:0bYg9bo50gSsH3LtXe2SQn", "spotify_track", "0bYg9bo50gSsH3LtXe2SQn"),
    ("https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV?si=x&pi=y", "spotify_playlist", "37i9dQZF1DX0Yxoavh5qJV"),
    ("https://open.spotify.com/album/1ATL5GLyefJaxhQzSPVrLX", "spotify_album", "1ATL5GLyefJaxhQzSPVrLX"),
    ("https://open.spotify.com/embed/track/0bYg9bo50gSsH3LtXe2SQn", "spotify_track", "0bYg9bo50gSsH3LtXe2SQn"),
    ("https://youtu.be/aAkMkVFwAoo?si=XyZ", "yt_video", "aAkMkVFwAoo"),
    ("https://www.youtube.com/watch?v=aAkMkVFwAoo&list=RDaAkMkVFwAoo&start_radio=1", "yt_video", "aAkMkVFwAoo"),
    ("https://m.youtube.com/watch?v=dQw4w9WgXcQ", "yt_video", "dQw4w9WgXcQ"),
    ("https://music.youtube.com/watch?v=fRyhqobl0sk&feature=share", "yt_video", "fRyhqobl0sk"),
    ("https://youtube.com/shorts/dQw4w9WgXcQ?feature=share", "yt_video", "dQw4w9WgXcQ"),
    ("https://music.youtube.com/playlist?list=PL4fGSI1pDJn6puJdseH2Rt9sMvt9E2M4i", "yt_playlist", "PL4fGSI1pDJn6puJdseH2Rt9sMvt9E2M4i"),
    ("https://www.youtube.com/playlist?list=PLFgquLnL59alCl_2TQvOiD5Vgm1hCaGSI", "yt_playlist", "PLFgquLnL59alCl_2TQvOiD5Vgm1hCaGSI"),
    ("https://music.youtube.com/browse/MPREb_JCxqCCAndci", "yt_album", "MPREb_JCxqCCAndci"),
    ("https://spotify.link/AbCdEf123", "spotify_short", "https://spotify.link/AbCdEf123"),
])
def test_find_link(text, kind, id_):
    ref = find_link(text)
    assert ref is not None and ref.kind == kind and ref.id == id_


@pytest.mark.parametrize("text", ["mariah carey", "https://example.com/x", "https://open.spotify.com/artist/abc",
                                  "https://youtube.com/watch?v=short", "", "x" * 5000])
def test_find_link_none(text):
    assert find_link(text) is None


def test_core_title_strips_decorations():
    assert core_title("Happy Xmas (War Is Over) - Remastered 2010") == "happy xmas"
    assert core_title("You Make It Feel Like Christmas (feat. Blake Shelton)") == "you make it feel like christmas"
    assert core_title("Let It Snow! Let It Snow! Let It Snow!") == "let it snow let it snow let it snow"
    assert song_key("Last Christmas - Remastered", "Wham!") == song_key("Last Christmas", "Wham!, George Michael")


def C(vid, title, artist, dur, vtype="MUSIC_VIDEO_TYPE_ATV", rtype="song"):
    return Candidate(Track(vid, title, artist, dur), rtype, vtype)


def test_prefers_official_audio_over_video_live_cover():
    src = SourceTrack("All I Want for Christmas Is You", ["Mariah Carey"], 241)
    cands = [
        C("live", "All I Want for Christmas Is You (Live at the Cathedral)", "Mariah Carey", 300),
        C("omv", "All I Want for Christmas Is You (Official Video)", "Mariah Carey", 243, "MUSIC_VIDEO_TYPE_OMV", "video"),
        C("cover", "All I Want for Christmas Is You", "Fifth Harmony", 230, "MUSIC_VIDEO_TYPE_OMV", "video"),
        C("kara", "All I Want for Christmas Is You (Karaoke Version)", "Mariah Carey", 241),
        C("atv", "All I Want for Christmas Is You", "Mariah Carey", 242),
    ]
    m = choose(src, cands)
    assert m.best.track.video_id == "atv" and m.confident


def test_live_source_matches_live_candidate():
    src = SourceTrack("Santa Claus Is Comin' to Town - Live at C.W. Post College, Greenvale, NY - December 1975",
                      ["Bruce Springsteen"], 268)
    cands = [C("studio", "Santa Claus Is Comin' to Town", "Bruce Springsteen", 230),
             C("live", "Santa Claus Is Comin' to Town (Live at C.W. Post College, Greenvale, NY - December 1975)",
               "Bruce Springsteen", 268)]
    assert choose(src, cands).best.track.video_id == "live"


def test_ambiguous_match_asks_guest():
    src = SourceTrack("Hallelujah", ["Pentatonix"], 269)
    cands = [C("a", "Hallelujah", "Leonard Cohen", 280), C("b", "Hallelujah", "Jeff Buckley", 414)]
    m = choose(src, cands)
    assert not m.confident
    assert len(m.candidates) >= 1


def test_duration_mismatch_not_confident():
    src = SourceTrack("Mistletoe", ["Justin Bieber"], 183)
    m = choose(src, [C("x", "Mistletoe", "Justin Bieber", 240)])
    assert not m.confident


def test_featured_artist_and_remaster_suffix():
    src = SourceTrack("Fairytale of New York (feat. Kirsty MacColl) - Edit", ["The Pogues", "Kirsty MacColl"], 276)
    m = choose(src, [C("x", "Fairytale of New York (feat. Kirsty MacColl)", "The Pogues", 274),
                     C("y", "Fairytale of New York", "Ed Sheeran, Anne-Marie", 250)])
    assert m.best.track.video_id == "x" and m.confident


LRC = """[ar: test]
[00:12.00]First line
[00:15.50]Second line
[00:15.50][01:02.25]Repeated chorus
[00:20.00]<00:20.00>Word <00:20.50>by <00:21.00>word
"""


def test_parse_lrc_and_enhanced_words():
    lines = parse_lrc(LRC)
    assert [l["t"] for l in lines] == [12.0, 15.5, 15.5, 20.0, 62.25]
    w = next(l for l in lines if l.get("words"))
    assert [x["w"] for x in w["words"]] == ["Word", "by", "word"]
    assert w["words"][1]["t"] == 20.5


def test_lyrics_never_accept_wrong_song():
    t = Track("v", "Last Christmas", "Wham!", 262)
    assert acceptable(t, {"trackName": "Last Christmas", "artistName": "Wham!", "duration": 263})
    assert not acceptable(t, {"trackName": "Last Christmas", "artistName": "Taylor Swift", "duration": 262})
    assert not acceptable(t, {"trackName": "Last Christmas", "artistName": "Wham!", "duration": 300})
    assert not acceptable(t, {"trackName": "Everything She Wants", "artistName": "Wham!", "duration": 262})
