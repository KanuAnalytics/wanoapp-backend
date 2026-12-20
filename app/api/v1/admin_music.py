"""Authenticated, switch-gated music import for the existing library."""
import logging
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from app.api.deps import require_admin
from app.core.database import get_database
from app.services import admin_log, features, music_import

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post('/music/import')
async def import_music(manifest: str = Form(..., max_length=10000),
                       audio: UploadFile = File(...), cover: UploadFile = File(...),
                       admin: str = Depends(require_admin)):
    db = get_database()
    try:
        if not (await features.current(db)).get('music_import'):
            raise HTTPException(409, 'Turn on music_import first')
        row = music_import.metadata(manifest)
        result = await music_import.import_song(db, row, audio, cover, admin)
        if result['created']:
            await admin_log.record(db, admin, 'music_import', {'id': result['id'], 'title': result['title'], 'genres': row['genres']})
        return result
    except music_import.ImportErrorDetail as exc:
        raise HTTPException(exc.status, exc.detail)
    except HTTPException:
        raise
    except Exception:
        logger.exception('Music import failed')
        raise HTTPException(503, 'Music import failed. Retry this track; existing songs are unchanged.')
    finally:
        await audio.close()
        await cover.close()


# ---------------------------------------------------------------- artist credit
from typing import Optional  # noqa: E402

from pydantic import BaseModel, ConfigDict, Field  # noqa: E402

from app.services import songs as songs_service  # noqa: E402


class ArtistCredit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    artist: Optional[str] = Field(None, max_length=80)
    # The artist's Wano username, without the @. Empty removes the link.
    artist_username: Optional[str] = Field(None, max_length=40)
    # site -> https link; sites: spotify, apple_music, audiomack, boomplay, youtube, instagram
    artist_links: dict = Field(default_factory=dict)
    # Seconds where the best part (the chorus) starts; the app starts there.
    hook_sec: Optional[float] = Field(None, ge=0, le=900)


@router.put('/music/songs/{song_id}/credit')
async def set_artist_credit(song_id: str, body: ArtistCredit, admin: str = Depends(require_admin)):
    """Credit the artist on a library song: name, Wano profile, streaming links, chorus start."""
    db = get_database()
    song = await db.songs.find_one({"id": str(song_id)[:64]})
    if not song:
        raise HTTPException(404, "Song not found")
    username = (body.artist_username or "").strip().lstrip("@")
    if username:
        user = await db.users.find_one({"username": username, "is_active": {"$ne": False}}, {"username": 1, "date_of_birth": 1})
        if not user:
            raise HTTPException(400, f"No active Wano account @{username}")
        from app.services import home_ground
        years = home_ground.age_of(user.get("date_of_birth"))
        if years is not None and years < 16:
            raise HTTPException(400, "That account belongs to someone under 16 and can't be shown as an artist")
        username = user["username"]
        user_id = user["_id"]
    else:
        user_id = None
    links = {}
    for site, url in (body.artist_links or {}).items():
        if site not in songs_service.LINK_SITES:
            raise HTTPException(400, f"Unknown link type: {site}")
        if url in (None, ""):
            continue
        clean = songs_service.clean_link(site, url)
        if not clean:
            raise HTTPException(400, f"That {site.replace('_', ' ')} link isn't a valid https link to {songs_service.LINK_SITES[site][0]}")
        links[site] = clean
    length = songs_service.duration_to_seconds(song.get("duration_sec")) or songs_service.duration_to_seconds(song.get("duration"))
    hook = body.hook_sec or None
    if hook is not None and length and hook >= length:
        raise HTTPException(400, "The chorus start is after the end of the song")
    update = {"artist_username": username or None, "artist_user_id": user_id, "artist_links": links,
              "hook_sec": round(hook, 1) if hook else None}
    if body.artist is not None:
        update["artist"] = body.artist.strip() or None
    await db.songs.update_one({"_id": song["_id"]}, {"$set": update})
    await admin_log.record(db, admin, 'music_credit', {'id': song.get("id"), 'title': song.get("title"),
                                                        'artist_username': update["artist_username"], 'links': sorted(links)})
    return {"id": song.get("id"), **{k: v for k, v in update.items() if k != "artist_user_id"}}
