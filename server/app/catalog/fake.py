"""Offline catalogue + Spotify for tests, the party simulation and local demos (CATALOG=fake)."""
from __future__ import annotations

import hashlib

from ..models import Track
from ..textnorm import fold
from .base import Playlist, SourcePlaylist, VideoInfo
from .matcher import Candidate, SourceTrack

SONGS = [
    ("All I Want for Christmas Is You", "Mariah Carey", 241),
    ("Last Christmas", "Wham!", 262),
    ("Jingle Bell Rock", "Bobby Helms", 131),
    ("Rockin' Around the Christmas Tree", "Brenda Lee", 126),
    ("Feliz Navidad", "José Feliciano", 182),
    ("Santa Tell Me", "Ariana Grande", 204),
    ("Underneath the Tree", "Kelly Clarkson", 230),
    ("It's Beginning to Look a Lot like Christmas", "Michael Bublé", 207),
    ("Let It Snow! Let It Snow! Let It Snow!", "Dean Martin", 118),
    ("Sleigh Ride", "The Ronettes", 186),
    ("Mistletoe", "Justin Bieber", 183),
    ("Christmas Tree Farm", "Taylor Swift", 228),
    ("Step Into Christmas", "Elton John", 272),
    ("Holly Jolly Christmas", "Michael Bublé", 120),
    ("Fairytale of New York", "The Pogues, Kirsty MacColl", 276),
    ("Do They Know It's Christmas?", "Band Aid", 223),
    ("Blue Christmas", "Elvis Presley", 130),
    ("Happy Xmas (War Is Over)", "John Lennon, Yoko Ono", 214),
    ("Wonderful Christmastime", "Paul McCartney", 228),
    ("Merry Christmas Everyone", "Shakin' Stevens", 220),
    ("Run Rudolph Run", "Chuck Berry", 165),
    ("White Christmas", "Bing Crosby", 177),
    ("The Christmas Song", "Nat King Cole", 192),
    ("Santa Baby", "Eartha Kitt", 206),
    ("Driving Home for Christmas", "Chris Rea", 240),
    ("Thank God It's Christmas", "Queen", 259),
    ("My Only Wish (This Year)", "Britney Spears", 255),
    ("Last Friday Night", "Katy Perry", 230),
    ("Mr. Brightside", "The Killers", 222),
    ("Dancing Queen", "ABBA", 231),
    ("September", "Earth, Wind & Fire", 215),
    ("Uptown Funk", "Mark Ronson, Bruno Mars", 270),
    ("Bohemian Rhapsody", "Queen", 355),
    ("Shut Up and Dance", "WALK THE MOON", 199),
    ("Levitating", "Dua Lipa", 203),
    ("Valerie", "Mark Ronson, Amy Winehouse", 219),
    ("Hey Ya!", "Outkast", 235),
    ("I Wanna Dance with Somebody", "Whitney Houston", 291),
    ("Don't Stop Me Now", "Queen", 209),
    ("Wannabe", "Spice Girls", 173),
    ("Sweet Caroline", "Neil Diamond", 203),
    ("Africa", "TOTO", 295),
    ("Livin' on a Prayer", "Bon Jovi", 249),
    ("Total Eclipse of the Heart", "Bonnie Tyler", 420),
    ("Dancing On My Own", "Robyn", 287),
    ("Toxic", "Britney Spears", 199),
    ("Take On Me", "a-ha", 225),
    ("Murder On The Dancefloor", "Sophie Ellis-Bextor", 230),
    ("Espresso", "Sabrina Carpenter", 175),
    ("Super Long Jam Session", "The Noodlers", 720),
]


def vid_for(title: str, artist: str) -> str:
    return hashlib.sha1(f"{title}|{artist}".encode(), usedforsecurity=False).hexdigest()[:11]


def track_for(title: str, artist: str, duration: int) -> Track:
    v = vid_for(title, artist)
    return Track(v, title, artist, duration, thumbnail=f"https://i.ytimg.com/vi/{v}/hqdefault.jpg")


TRACKS = [track_for(*s) for s in SONGS]
BY_ID = {t.video_id: t for t in TRACKS}


class FakeCatalog:
    fail = False

    def search_songs(self, query: str, limit: int = 10) -> list[Candidate]:
        if self.fail:
            raise RuntimeError("catalog down")
        words = set(fold(query).split())
        scored = []
        for t in TRACKS:
            hay = set(fold(f"{t.title} {t.artist}").split())
            s = len(words & hay)
            if s:
                scored.append((-s, t.title, t))
        scored.sort()
        return [Candidate(t, "song", "MUSIC_VIDEO_TYPE_ATV") for _, _, t in scored[:limit]]

    def search_videos(self, query: str, limit: int = 10) -> list[Candidate]:
        return []

    def get_video(self, video_id: str) -> VideoInfo | None:
        t = BY_ID.get(video_id)
        if not t:
            return None
        return VideoInfo(t.video_id, t.title, t.artist, t.duration, "MUSIC_VIDEO_TYPE_ATV", True, t.thumbnail)

    def get_playlist(self, playlist_id: str, limit: int = 200) -> Playlist | None:
        return Playlist("Fake Party Mix", TRACKS[:limit])


class FakeSpotify:
    def get_track(self, track_id: str) -> SourceTrack | None:
        i = int(hashlib.sha1(track_id.encode(), usedforsecurity=False).hexdigest(), 16) % 27
        t = TRACKS[i]
        return SourceTrack(t.title, [a.strip() for a in t.artist.split(",")], t.duration + 1, source_id=track_id)

    def get_collection(self, kind: str, collection_id: str) -> SourcePlaylist | None:
        return SourcePlaylist("Fake Christmas Hits", [
            SourceTrack(t.title, [a.strip() for a in t.artist.split(",")], t.duration, source_id=f"fake{i:018d}")
            for i, t in enumerate(TRACKS[:27])
        ])

    def expand_short_link(self, url: str) -> str | None:
        return None
