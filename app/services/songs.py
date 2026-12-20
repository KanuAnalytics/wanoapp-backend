"""
app/services/songs.py

The song library behind GET /api/v1/music/songs, favourites and the sound
saved on a post.

Songs come from the `songs` collection:
    { _id: ObjectId, id: "6adf...", title, uri, thumbnail, duration: "2:23",
      duration_sec: 143.2, category: ["kizomba", "semba"], order: 1, is_active }
and genres from `song_genres`:
    { _id: ObjectId, key: "kizomba", name: "Kizomba", order: 14, createdAt, is_active }

A song can be in several genres, so `category` is a list of genre keys. Older
documents hold a single key as a string; both are read.

`id` is the id the app sees, so ids stored in favourites and on posts never
change. Songs are listed by genre order, then by their order inside the genre.
This code only reads both collections. If `songs` is empty or can't be read,
songs.json is used.
"""

import json
import logging
import os
import math
from typing import List, Optional

from app.core.database import get_database

logger = logging.getLogger(__name__)

SONGS_FILE = os.path.join(os.path.dirname(__file__), "..", "api", "v1", "json", "songs.json")

_json_songs: Optional[List[dict]] = None

MOODS = [
    {"id": "chill-aesthetic", "name": "Chill & Aesthetic"},
    {"id": "diaspora-caribbean", "name": "Diaspora & Caribbean"},
    {"id": "emotional-story", "name": "Emotional & Story"},
    {"id": "hype-energy", "name": "Hype & Energy"},
    {"id": "culture-roots", "name": "Culture & Roots"},
]


def song_moods(doc: dict) -> List[str]:
    raw = doc.get("source_categories") or []
    if not isinstance(raw, list):
        return []
    out = []
    for value in raw:
        if not isinstance(value, str):
            continue
        for mood in MOODS:
            if (value.strip().endswith(mood["name"].upper()) or value == mood["id"]) and mood["id"] not in out:
                out.append(mood["id"])
    return out


def duration_to_seconds(duration) -> Optional[float]:
    """'2:23' -> 143.0. Anything unreadable becomes None."""
    if duration is None or isinstance(duration, bool):
        return None
    if isinstance(duration, (int, float)):
        value = float(duration)
        return value if math.isfinite(value) and value >= 0 else None
    try:
        parts = [float(p) for p in str(duration).strip().split(":")]
    except ValueError:
        return None
    seconds = 0.0
    for part in parts:
        if not math.isfinite(part) or part < 0:
            return None
        seconds = seconds * 60 + part
    return seconds if math.isfinite(seconds) else None


def load_json_songs() -> List[dict]:
    """songs.json in the same shape as a `songs` document, read once per process."""
    global _json_songs
    if _json_songs is None:
        with open(SONGS_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        _json_songs = [
            {
                "id": str(s.get("id")),
                "title": s.get("title") or "",
                "uri": s.get("uri"),
                "duration": s.get("duration"),
                "category": None,
            }
            for s in raw
            if s.get("id") is not None and s.get("uri")
        ]
    return _json_songs


def song_genres(doc: dict) -> List[str]:
    """Genre keys of a song; `category` may be one key or a list of keys."""
    category = doc.get("category")
    if isinstance(category, str):
        category = [category]
    if not isinstance(category, list):
        return []
    return [c for c in category if isinstance(c, str) and c]


def song_out(doc: dict) -> dict:
    """
    API shape of a song. id/title/uri/duration are the fields older app
    versions read and must keep their meaning; the rest are additions.
    """
    seconds = duration_to_seconds(doc.get("duration_sec"))
    if seconds is None:
        seconds = duration_to_seconds(doc.get("duration"))
    return {
        "id": str(doc.get("id")),
        "title": (doc.get("title") or "").strip(),
        "uri": doc.get("uri"),
        "duration": doc.get("duration") if duration_to_seconds(doc.get("duration")) is not None else None,
        "duration_sec": seconds,
        "artist": doc.get("artist") or None,
        "cover_url": doc.get("thumbnail") or None,
        "genres": song_genres(doc),
        "moods": song_moods(doc),
        "ai_generated": doc.get("ai_generated") is True,
        # Artist credit (Admin > Music library): their Wano profile, where to
        # stream the song, and where its catchiest part starts.
        "artist_username": doc.get("artist_username") or None,
        "artist_links": artist_links(doc.get("artist_links")),
        "hook_sec": hook_sec(doc.get("hook_sec"), seconds),
    }


# Where people can stream an artist's music. Only these sites, https only.
LINK_SITES = {
    "spotify": ("open.spotify.com", "spotify.link"),
    "apple_music": ("music.apple.com",),
    "audiomack": ("audiomack.com",),
    "boomplay": ("boomplay.com", "www.boomplay.com", "boomplay.page.link"),
    "youtube": ("youtube.com", "www.youtube.com", "music.youtube.com", "youtu.be"),
    "instagram": ("instagram.com", "www.instagram.com"),
}


def clean_link(site: str, url) -> "Optional[str]":
    from urllib.parse import urlparse
    if not isinstance(url, str) or len(url) > 300:
        return None
    url = url.strip()
    p = urlparse(url)
    if p.scheme != "https" or p.username or p.password or p.port:
        return None
    return url if (p.hostname or "").lower() in LINK_SITES.get(site, ()) else None


def artist_links(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    out = {}
    for site in LINK_SITES:
        url = clean_link(site, raw.get(site))
        if url:
            out[site] = url
    return out


def hook_sec(value, length=None) -> "Optional[float]":
    """Seconds where the song's best part starts, inside the song, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if not math.isfinite(v) or v <= 0:
        return None
    if length and v >= length:
        return None
    return round(v, 1)


def _active_songs_query(extra: Optional[dict] = None) -> dict:
    query = {"id": {"$ne": None}, "uri": {"$ne": None}, "is_active": {"$ne": False}}
    if extra:
        query.update(extra)
    return query


async def _genre_docs() -> List[dict]:
    db = get_database()
    return await db.song_genres.find(
        {"key": {"$ne": None}, "is_active": {"$ne": False}},
    ).sort([("order", 1), ("createdAt", 1), ("_id", 1)]).to_list(length=None)


async def list_songs() -> List[dict]:
    """Songs grouped by genre (in genre order), each genre's songs in their own order."""
    db = get_database()
    try:
        docs = await db.songs.find(_active_songs_query()).sort([("order", 1), ("_id", 1)]).to_list(length=None)
        if docs:
            try:
                genre_rank = {g["key"]: i for i, g in enumerate(await _genre_docs())}
            except Exception:
                logger.exception("Reading song genres failed; songs keep their own order")
                genre_rank = {}
            # A song sorts under its earliest genre. sorted() is stable, so
            # songs keep their in-genre order.
            docs.sort(key=lambda d: min(
                (genre_rank.get(g, len(genre_rank)) for g in song_genres(d)),
                default=len(genre_rank),
            ))
            return [song_out(d) for d in docs]
        # An intentionally empty/retired managed library is not a missing library.
        if await db.songs.estimated_document_count() > 0:
            return []
    except Exception:
        logger.exception("Reading songs from the database failed")
        raise
    return [song_out(s) for s in load_json_songs()]


async def list_genres() -> List[dict]:
    """Genres in their display order."""
    try:
        docs = await _genre_docs()
    except Exception:
        logger.exception("Reading song genres failed")
        return []
    return [{"id": d["key"], "name": d.get("name") or d["key"]} for d in docs]


async def find_song(song_id: Optional[str]) -> Optional[dict]:
    """An active song by its app-facing id, or None."""
    if not song_id:
        return None
    song_id = str(song_id)
    db = get_database()
    try:
        doc = await db.songs.find_one(_active_songs_query({"id": song_id}))
        if doc:
            return doc
        if await db.songs.estimated_document_count() > 0:
            return None
    except Exception:
        logger.exception("Looking up song %s failed", song_id)
        raise
    return next((s for s in load_json_songs() if s["id"] == song_id), None)


async def is_retired(song_id: Optional[str]) -> bool:
    """True only when the catalog says this song id was taken down.

    Unknown ids and database hiccups are NOT retired: those posts go up without
    a song (as before), instead of losing the creator's post.
    """
    if not song_id:
        return False
    try:
        return bool(await get_database().songs.find_one({"id": str(song_id), "is_active": False}, {"_id": 1}))
    except Exception:
        logger.exception("Checking whether song %s is retired failed", song_id)
        return False


def post_sound(song: Optional[dict]) -> Optional[dict]:
    """
    The copy of a song saved on a post as `sound`. It is a copy so the post
    keeps showing its song even if the song is renamed or removed later.
    """
    if not song or not song.get("uri") or song.get("id") is None:
        return None
    return {
        "id": str(song["id"]),
        "title": (song.get("title") or "").strip(),
        "uri": song.get("uri"),
        "artist": song.get("artist") or None,
        # The credited artist's Wano username, so the post can link to them.
        "artist_username": song.get("artist_username") or None,
    }


async def sound_for_post(song_id: Optional[str] = None, audio_uri: Optional[str] = None) -> Optional[dict]:
    """
    Resolve the sound to save on a post: by id first, then by the audio URL
    (older app versions only send the URL to /videos/stitch). Never raises --
    a post is still created when its sound can't be resolved.
    """
    try:
        song = await find_song(song_id)
        # An explicit id is authoritative. Never silently switch recordings.
        if song is None and audio_uri and not song_id:
            db = get_database()
            song = await db.songs.find_one(_active_songs_query({"uri": audio_uri}))
            if song is None and await db.songs.estimated_document_count() == 0:
                song = next((s for s in load_json_songs() if s["uri"] == audio_uri), None)
        return post_sound(song)
    except Exception:
        logger.exception("Resolving the sound for a post failed (song_id=%s)", song_id)
        return None
