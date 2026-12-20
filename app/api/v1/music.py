"""
Music endpoints

app/api/v1/music.py
"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from bson import ObjectId
import logging

from app.api.deps import get_current_active_user
from app.services import guest_safe as _guest_safe
from app.core.database import get_database
from app.services.songs import MOODS, find_song, list_genres, list_songs, song_out

logger = logging.getLogger(__name__)

router = APIRouter()

# Song ids are short app-facing strings (not ObjectIds); anything longer is junk.
MAX_SONG_ID_LENGTH = 64


def _song_id(song_id: str) -> str:
    song_id = str(song_id)
    if not song_id or len(song_id) > MAX_SONG_ID_LENGTH:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid song ID")
    return song_id


@router.get("/songs")
async def get_songs():
    """
    Return every active song and the genre list. The app fetches this once and
    filters by genre and search on the device.
    """
    try:
        songs = await list_songs()
    except Exception as e:
        logger.error(f"Unexpected error reading songs: {e}")
        raise HTTPException(status_code=503, detail="Music is temporarily unavailable. Try again.")
    genres = await list_genres()
    import hashlib
    import json
    version = hashlib.sha256(json.dumps([songs, genres], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
    # Counts change all day, so they sit outside the catalog (and its version).
    return {"songs": songs, "genres": genres, "moods": MOODS, "catalog_version": version,
            "uses": await sound_uses()}


@router.get("/songs/{song_id}/preview")
async def song_preview(song_id: str, part: str = Query("chorus", pattern="^(chorus|start)$"),
                       current_user: str = Depends(get_current_active_user)):
    """A light 15-second preview of a library song for the sound list (music_plus).
    part=chorus starts at the song's chorus when Admin set one, else at 0:00.
    Only these two starts exist, so previews can't be used to fill storage."""
    from app.services import features, music_cut
    from app.services.songs import duration_to_seconds, hook_sec
    db = get_database()
    if not (await features.current(db)).get("music_plus"):
        raise HTTPException(status_code=404, detail="Not available")
    song = await db.songs.find_one({"id": _song_id(song_id), "is_active": {"$ne": False}, "uri": {"$ne": None}})
    if not song:
        raise HTTPException(status_code=404, detail="Song not found")
    length = duration_to_seconds(song.get("duration_sec")) or duration_to_seconds(song.get("duration"))
    start = (hook_sec(song.get("hook_sec"), length) or 0.0) if part == "chorus" else 0.0
    url = await music_cut.preview(song["uri"], start)
    if not url:
        raise HTTPException(status_code=503, detail="Preview not ready; play the song instead")
    return {"url": url, "start": start, "seconds": music_cut.PREVIEW_SECONDS}


# How many public posts use each sound, counted at most every 15 minutes.
_USES_TTL = 900
_uses_cache: dict = {"at": None, "data": {}}


async def sound_uses() -> dict:
    now = datetime.utcnow()
    at = _uses_cache["at"]
    if at and (now - at).total_seconds() < _USES_TTL:
        return _uses_cache["data"]
    db = get_database()
    try:
        rows = await db.videos.aggregate([
            {"$match": {**_visible_posts(), "sound.id": {"$type": "string"}}},
            {"$group": {"_id": "$sound.id", "n": {"$sum": 1}}},
        ], maxTimeMS=5000).to_list(None)
        data = {str(r["_id"]): int(r["n"]) for r in rows if r.get("_id")}
    except Exception:
        logger.exception("Counting sound uses failed; the list shows no counts")
        data = _uses_cache["data"]
    _uses_cache.update(at=now, data=data)
    return data


@router.get("/favorites")
async def get_favorite_songs(current_user: str = Depends(get_current_active_user)):
    """Ids of the songs the current user has saved, most recent first."""
    db = get_database()
    user = await db.users.find_one({"_id": ObjectId(current_user)}, {"favorite_songs": 1})
    song_ids = (user or {}).get("favorite_songs") or []
    return {"song_ids": [str(s) for s in reversed(song_ids)]}


@router.post("/songs/{song_id}/favorite")
async def add_favorite_song(song_id: str, current_user: str = Depends(get_current_active_user)):
    song_id = _song_id(song_id)
    song = await find_song(song_id)
    if song is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Song not found")
    db = get_database()
    await db.users.update_one(
        {"_id": ObjectId(current_user)},
        {"$addToSet": {"favorite_songs": str(song_id)}},
    )
    return {"message": "Song added to favorites", "song_id": str(song_id)}


@router.delete("/songs/{song_id}/favorite")
async def remove_favorite_song(song_id: str, current_user: str = Depends(get_current_active_user)):
    song_id = _song_id(song_id)
    db = get_database()
    await db.users.update_one(
        {"_id": ObjectId(current_user)},
        {"$pull": {"favorite_songs": str(song_id)}},
    )
    return {"message": "Song removed from favorites", "song_id": str(song_id)}


# ---------------------------------------------------------------- trending sounds

from datetime import datetime, timedelta  # noqa: E402
from typing import Optional  # noqa: E402

from fastapi import Query  # noqa: E402

from app.api.deps import get_optional_active_user  # noqa: E402

TRENDING_SOUND_DAYS = 7


def _visible_posts() -> dict:
    from app.services.creators import _showable
    return {**_showable(), "moderation.state": {"$nin": ["held", "removed"]}}


def _with_visible_creator(query):
    # Filter owners before paging, counting or ranking, so hidden owners cannot
    # consume a page or contribute popularity while their faces disappear.
    return [
        {"$match": query},
        {"$lookup": {"from": "users", "localField": "creator_id", "foreignField": "_id", "as": "_sound_creator"}},
        {"$match": {"_sound_creator.0": {"$exists": True}, "_sound_creator.is_active": {"$ne": False}}},
    ]


def _sound_metadata(song, *, available=True):
    data = song_out(song)
    return {k: data[k] for k in ("id", "title", "artist", "uri", "cover_url", "duration", "duration_sec", "genres", "moods", "ai_generated",
                                 "artist_username", "artist_links", "hook_sec")} | {"available": available, **({"uri": None} if not available else {})}


async def _artist_profile(db, username, user_id=None) -> Optional[dict]:
    """The artist's Wano account for a credited song: only an active, public-safe one.
    Found by account id first, so it survives the artist changing their username."""
    if not username and not user_id:
        return None
    fields = {"username": 1, "display_name": 1, "profile_picture": 1, "date_of_birth": 1, "verified": 1}
    u = None
    if isinstance(user_id, ObjectId):
        u = await db.users.find_one({"_id": user_id, "is_active": {"$ne": False}}, fields)
    elif username:
        u = await db.users.find_one({"username": username, "is_active": {"$ne": False}}, fields)
    if not u:
        return None
    from app.services import home_ground
    years = home_ground.age_of(u.get("date_of_birth"))
    if years is not None and years < 16:
        # Public pages never show an under-16's name or face.
        return None
    return {"id": str(u["_id"]), "username": u.get("username"), "display_name": u.get("display_name"),
            "profile_picture": u.get("profile_picture"), "verified": u.get("verified") is True}


@router.get("/trending")
@_guest_safe.adults_only_for_guests
async def trending_sounds(
    country: Optional[str] = Query(None, pattern=r"^[A-Za-z]{2}$"),
    limit: int = Query(20, ge=1, le=50),
    current_user: Optional[str] = Depends(get_optional_active_user),
):
    """Sounds used by the most different creators in the last 7 days (one creator
    posting a sound 50 times counts once), then by views. Logged out: authenticated=false."""
    db = get_database()
    q = {**_visible_posts(), "created_at": {"$gte": datetime.utcnow() - timedelta(days=TRENDING_SOUND_DAYS)},
         "sound.id": {"$type": "string"}}
    if country:
        q["country"] = {"$in": [country.upper(), country.lower()]}
    rows = await db.videos.aggregate([
        *_with_visible_creator(q),
        {"$sort": {"created_at": -1}},
        {"$group": {"_id": "$sound.id", "sound": {"$first": "$sound"}, "creators": {"$addToSet": "$creator_id"},
                    "posts": {"$sum": 1}, "views": {"$sum": {"$ifNull": ["$views_count", 0]}}}},
        {"$project": {"sound": 1, "posts": 1, "views": 1, "creators": {"$size": "$creators"}}},
        {"$sort": {"creators": -1, "views": -1, "_id": 1}},
        {"$limit": limit},
    ], maxTimeMS=5000).to_list(limit)
    # A cover (the most-watched post using it) and a few creator faces, so the
    # list has pictures rather than the same music note on every row.
    from app.services import thumbnails
    sids = [r["_id"] for r in rows]
    covers, faces = {}, {}
    if sids:
        tops = await db.videos.aggregate([
            *_with_visible_creator({**q, "sound.id": {"$in": sids}}),
            {"$sort": {"views_count": -1, "_id": -1}},
            {"$group": {"_id": "$sound.id", "top": {"$first": "$$ROOT"}, "creators": {"$addToSet": "$creator_id"}}},
        ], maxTimeMS=5000).to_list(len(sids))
        people = {c for t in tops for c in t["creators"][:3]}
        users = {u["_id"]: u async for u in db.users.find(
            {"_id": {"$in": list(people)}, "is_active": {"$ne": False}}, {"profile_picture": 1, "username": 1})}
        for t in tops:
            covers[t["_id"]] = {"post_id": str(t["top"]["_id"]), "thumbnail": thumbnails.best_thumbnail(t["top"])}
            faces[t["_id"]] = [{"id": str(c), "profile_picture": users[c].get("profile_picture"),
                                "username": users[c].get("username")} for c in t["creators"][:3] if c in users]
    catalog = {str(song["id"]): song async for song in db.songs.find({"id": {"$in": sids}})} if sids else {}
    result = []
    for row in rows:
        catalog_song = catalog.get(row["_id"])
        if catalog_song and catalog_song.get("is_active") is False:
            continue
        sound = (_sound_metadata(catalog_song) if catalog_song else
                 {k: (row.get("sound") or {}).get(k) for k in ("id", "title", "artist", "uri")})
        result.append({"sound": sound, "creators": row["creators"], "posts": row["posts"], "views": row["views"],
                       "cover": covers.get(row["_id"]), "faces": faces.get(row["_id"], [])})
    return result


@router.get("/sounds/{sound_id}/posts")
@_guest_safe.adults_only_for_guests
async def sound_posts(
    sound_id: str,
    skip: int = Query(0, ge=0, le=5000),
    limit: int = Query(20, ge=1, le=50),
    current_user: Optional[str] = Depends(get_optional_active_user),
):
    """Public posts using a sound, most watched first, and the sound itself."""
    from app.services import thumbnails
    db = get_database()
    sid = _song_id(sound_id)
    page = await db.videos.aggregate([
        *_with_visible_creator({**_visible_posts(), "sound.id": sid}),
        {"$facet": {
            "items": [{"$sort": {"views_count": -1, "_id": -1}}, {"$skip": skip}, {"$limit": limit}],
            "posts": [{"$count": "value"}],
            "creators": [{"$group": {"_id": "$creator_id"}}, {"$count": "value"}],
        }},
    ], maxTimeMS=5000).to_list(1)
    page = page[0] if page else {}
    docs = page.get("items", [])
    catalog_song = await db.songs.find_one({"id": sid})
    sound = None
    if catalog_song:
        sound = _sound_metadata(catalog_song, available=catalog_song.get("is_active") is not False)
    else:
        legacy = await find_song(sid)
        if legacy:
            sound = _sound_metadata(legacy)
        elif docs:
            # Original sounds not in the managed library keep their legacy shape.
            sound = {k: (docs[0].get("sound") or {}).get(k) for k in ("id", "title", "artist", "uri")}
    items = []
    for d in docs:
        u = d["_sound_creator"][0]
        items.append({"id": str(d["_id"]), "thumbnail": thumbnails.best_thumbnail(d),
                      "views_count": d.get("views_count", 0), "likes_count": d.get("likes_count", 0),
                      "creator": {"id": str(u["_id"]), "username": u.get("username"),
                                  "display_name": u.get("display_name"), "profile_picture": u.get("profile_picture")}})
    total_posts = (page.get("posts") or [{"value": 0}])[0]["value"]
    total_creators = (page.get("creators") or [{"value": 0}])[0]["value"]
    if sound and (sound.get("artist_username") or (catalog_song or {}).get("artist_user_id")):
        sound["artist_profile"] = await _artist_profile(db, sound.get("artist_username"),
                                                        (catalog_song or {}).get("artist_user_id"))
        if sound["artist_profile"]:
            sound["artist_username"] = sound["artist_profile"]["username"]
    return {"sound": sound, "items": items, "stats": {"posts": total_posts, "creators": total_creators},
            "has_more": skip + len(items) < total_posts}
