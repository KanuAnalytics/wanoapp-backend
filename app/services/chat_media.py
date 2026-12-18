"""Photos and short clips in chats: groups and DMs (app 2.3.78, "chat_media"
switch, OFF). Built after the 2.3.78 pressure test, so every protection is in
the server, not the app:

- The real file type is checked (Pillow / ffprobe), never the name or the
  phone's word for it. Pictures are re-saved as clean JPEGs: no location or
  camera data, no hidden payloads, at most PHOTO_SIDE pixels. Clips are
  re-encoded with ffmpeg (H.264, 720p at most, no metadata) and must be
  CLIP_MIN_S to CLIP_MAX_S seconds.
- Each file gets a long random name (chat-media/<32 hex>.jpg), so nobody can
  guess the address of a private group's photo.
- Checks before anyone sees it:
  * Wano's nudity check (NudeNet): a clear nude picture is refused.
  * Known child-abuse pictures (abuse_hash.py): refused, kept as evidence and
    reported. Until the hash service is set up (PhotoDNA), photos and clips can
    only be sent by Wano's staff, so nothing reaches the public unchecked.
  * The words in a picture (tesseract OCR, English and French) and any QR code
    go through the scam shield: "send money", phone numbers and payment QR codes
    get the red warning, like a text message would.
- Limits: no photos or clips in a group member's first 24 hours; PHOTOS_PER_HOUR
  pictures and CLIPS_PER_HOUR clips an hour for everyone.
- Files are deleted from storage when the message is unsent or deleted, when
  Wano removes it, and when the account is deleted.
- Apps before 2.3.78 get "📷 Photo (update Wano to see)" as text.
"""

import asyncio
import io
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import tempfile
from datetime import datetime
from typing import List, Optional, Tuple

from fastapi import HTTPException

logger = logging.getLogger(__name__)

SWITCH = "chat_media"
PHOTO_SIDE = 1600
THUMB_SIDE = 480
JPEG_QUALITY = 82
PHOTO_MAX_BYTES = 15 * 1024 * 1024
CLIP_MAX_BYTES = 60 * 1024 * 1024
TOTAL_MAX_BYTES = 64 * 1024 * 1024          # one request, all files together
CLIP_MIN_S, CLIP_MAX_S = 1.0, 60.0
MAX_PHOTOS = 10
PHOTOS_PER_HOUR = 30
CLIPS_PER_HOUR = 6
FOLDER = "chat-media"
OLD_APP_PHOTO = "\U0001F4F7 Photo (update Wano to see)"
OLD_APP_CLIP = "\U0001F3AC Video (update Wano to see)"
SCAM_LABEL = ("Be careful: this picture asks for money, shows a phone number or a payment code. "
              "Wano never asks for money in chats.")


def _now() -> datetime:
    return datetime.utcnow()


# ------------------------------------------------------------------ who may send
async def allowed_for(db, user: dict) -> bool:
    """chat_media on, the account isn't locked from media, and either the
    abuse-hash check is running or the sender is Wano staff."""
    from app.services import abuse_hash, creator_push, staff
    if not user or user.get("media_locked") or not await creator_push.on(db, SWITCH):
        return False
    return await abuse_hash.refresh(db) or staff.is_staff(user)


async def require(db, user: dict):
    if not await allowed_for(db, user):
        raise HTTPException(status_code=403, detail="Photos and videos in chats are coming soon")


# ------------------------------------------------------------------ pictures
def clean_photo(data: bytes) -> Tuple[bytes, bytes, int, int]:
    """Returns (jpeg, thumbnail jpeg, width, height). Raises 400 for anything that isn't a picture."""
    from PIL import Image, ImageOps
    try:
        import pillow_heif  # iPhone HEIC
        pillow_heif.register_heif_opener()
    except Exception:
        pass
    if not data or len(data) > PHOTO_MAX_BYTES:
        raise HTTPException(status_code=413, detail="That photo is too big")
    Image.MAX_IMAGE_PIXELS = 60_000_000          # decompression bombs
    try:
        im = Image.open(io.BytesIO(data))
        if im.format not in ("JPEG", "PNG", "WEBP", "HEIF", "HEIC", "GIF", "MPO"):
            raise ValueError(im.format)
        im.load()
        im = ImageOps.exif_transpose(im)        # turn it the right way up, then drop the EXIF
        if getattr(im, "n_frames", 1) > 1:
            im.seek(0)
        im = im.convert("RGB")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="That isn't a photo")
    w, h = im.size
    if w < 32 or h < 32 or w / h > 8 or h / w > 8:
        raise HTTPException(status_code=400, detail="That photo can't be sent")
    im.thumbnail((PHOTO_SIDE, PHOTO_SIDE))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)   # no exif= : nothing carried over
    th = im.copy()
    th.thumbnail((THUMB_SIDE, THUMB_SIDE))
    tout = io.BytesIO()
    th.save(tout, "JPEG", quality=70, optimize=True)
    return out.getvalue(), tout.getvalue(), im.size[0], im.size[1]


_TESS = {"path": None, "checked": False}


def _tesseract() -> Optional[str]:
    if not _TESS["checked"]:
        _TESS["path"], _TESS["checked"] = shutil.which("tesseract"), True
    return _TESS["path"]


def words_in(jpeg: bytes) -> str:
    """The words in a picture (English and French), "" when OCR isn't installed or finds nothing."""
    exe = _tesseract()
    if not exe:
        if not _TESS.get("warned"):
            _TESS["warned"] = True
            logger.error("chat_media: tesseract isn't installed; words in pictures aren't checked")
        return ""
    try:
        r = subprocess.run([exe, "stdin", "stdout", "-l", "eng+fra", "--psm", "11"], input=jpeg,
                           capture_output=True, timeout=20)
        return r.stdout.decode("utf-8", "ignore") if r.returncode == 0 else ""
    except Exception:
        return ""


def qr_in(jpeg: bytes) -> Optional[str]:
    """The text of a QR code in the picture ("" if there's one we can't read), None if none."""
    try:
        import cv2
        import numpy as np
        arr = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            return None
        found, pts = cv2.QRCodeDetector().detect(arr)
        if not found:
            return None
        text, _, _ = cv2.QRCodeDetector().detectAndDecode(arr)
        return text or ""
    except Exception:
        return None


def scam_in_picture(jpeg: bytes) -> Optional[str]:
    """money | phone | qr | None, from the words and QR codes in a picture."""
    from app.services import groups
    words = " ".join(words_in(jpeg).split())
    why = groups.scam_reason(words) if words else None
    if why:
        return why
    return "qr" if qr_in(jpeg) is not None else None


# ------------------------------------------------------------------ clips
def _probe(path: str) -> dict:
    exe = shutil.which("ffprobe")
    if not exe:
        raise HTTPException(status_code=503, detail="Videos can't be sent right now")
    r = subprocess.run([exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                       capture_output=True, timeout=30)
    if r.returncode != 0:
        raise HTTPException(status_code=400, detail="That isn't a video")
    return json.loads(r.stdout or b"{}")


def clean_clip(data: bytes) -> Tuple[bytes, bytes, float, int, int]:
    """Returns (mp4, poster jpeg, seconds, width, height). Re-encoded, no metadata."""
    if not data or len(data) > CLIP_MAX_BYTES:
        raise HTTPException(status_code=413, detail="That video is too big")
    ff = shutil.which("ffmpeg")
    if not ff:
        raise HTTPException(status_code=503, detail="Videos can't be sent right now")
    with tempfile.TemporaryDirectory() as d:
        src, dst, poster = os.path.join(d, "in"), os.path.join(d, "out.mp4"), os.path.join(d, "p.jpg")
        with open(src, "wb") as f:
            f.write(data)
        info = _probe(src)
        fmt = (info.get("format") or {}).get("format_name") or ""
        if not any(x in fmt for x in ("mp4", "mov", "3gp", "matroska", "webm")):
            raise HTTPException(status_code=400, detail="That isn't a video")
        if not any(s.get("codec_type") == "video" for s in info.get("streams") or []):
            raise HTTPException(status_code=400, detail="That isn't a video")
        secs = float((info.get("format") or {}).get("duration") or 0)
        if not (CLIP_MIN_S <= secs <= CLIP_MAX_S + 0.5):
            raise HTTPException(status_code=400, detail=f"Videos in chats are 1 to {int(CLIP_MAX_S)} seconds")
        r = subprocess.run([ff, "-v", "error", "-y", "-i", src, "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1",
                            "-vf", "scale='min(720,iw)':'-2'", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
                            "-t", str(CLIP_MAX_S), dst], capture_output=True, timeout=240)
        if r.returncode != 0 or not os.path.exists(dst):
            raise HTTPException(status_code=400, detail="That video can't be sent")
        subprocess.run([ff, "-v", "error", "-y", "-ss", str(min(1.0, secs / 2)), "-i", dst, "-frames:v", "1",
                        "-vf", f"scale='min({THUMB_SIDE},iw)':'-2'", poster], capture_output=True, timeout=60)
        out = open(dst, "rb").read()
        pic = open(poster, "rb").read() if os.path.exists(poster) else b""
        vinfo = next((s for s in _probe(dst).get("streams") or [] if s.get("codec_type") == "video"), {})
        return out, pic, secs, int(vinfo.get("width") or 0), int(vinfo.get("height") or 0)


def clip_frames(mp4: bytes, n: int = 3) -> List[bytes]:
    """A few frames for the nudity check."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return []
    frames = []
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "c.mp4")
        open(src, "wb").write(mp4)
        try:
            secs = float((_probe(src).get("format") or {}).get("duration") or 1)
        except Exception:
            secs = 1.0
        for i in range(n):
            p = os.path.join(d, f"f{i}.jpg")
            subprocess.run([ff, "-v", "error", "-y", "-ss", str(secs * (i + 1) / (n + 1)), "-i", src, "-frames:v", "1", p],
                           capture_output=True, timeout=60)
            if os.path.exists(p):
                frames.append(open(p, "rb").read())
    return frames


# ------------------------------------------------------------------ storage
def _key(ext: str) -> str:
    return f"{FOLDER}/{secrets.token_hex(16)}.{ext}"


def _url(key: str) -> str:
    from app.core.config import settings
    return f"{settings.DO_SPACES_CDN_URL}/{settings.DO_SPACES_BUCKET_NAME}/{key}"


def _put(key: str, data: bytes, ctype: str) -> None:
    from app.core.config import settings
    from app.services.upload_DO import _spaces_client
    _spaces_client().put_object(Bucket=settings.DO_SPACES_BUCKET_NAME, Key=key, Body=data, ACL="public-read",
                                ContentType=ctype, CacheControl="public, max-age=86400")


def _delete(key: str) -> None:
    from app.core.config import settings
    from app.services.upload_DO import _spaces_client
    _spaces_client().delete_object(Bucket=settings.DO_SPACES_BUCKET_NAME, Key=key)


async def drop(items) -> int:
    """Delete a message's files from storage (photos, thumbnails, clips, posters)."""
    n = 0
    for it in items or []:
        if not isinstance(it, dict) or it.get("borrowed"):
            continue
        for k in ("key", "thumb_key", "poster_key"):
            key = it.get(k)
            if isinstance(key, str) and key.startswith(FOLDER + "/"):
                try:
                    await asyncio.to_thread(_delete, key)
                    n += 1
                except Exception:
                    logger.warning("chat_media: couldn't delete %s", key)
    return n


def out(items) -> Optional[list]:
    """What the app gets for a message's media."""
    if not isinstance(items, list) or not items:
        return None
    res = []
    for it in items:
        if not isinstance(it, dict):
            continue
        res.append({k: it.get(k) for k in ("type", "url", "thumb", "w", "h", "seconds") if it.get(k) is not None})
    return res or None


def old_app_text(items) -> str:
    if not isinstance(items, list) or not items:
        return ""
    return OLD_APP_CLIP if any(isinstance(i, dict) and i.get("type") == "clip" for i in items) else OLD_APP_PHOTO


# ------------------------------------------------------------------ the whole check, for one upload
async def _take(db, key: str, cap: int) -> bool:
    from app.services import groups
    return await groups._take(db, key, cap, 3600)


async def prepare(db, me: dict, files: List[Tuple[bytes, str]]) -> Tuple[list, Optional[str]]:
    """files = [(bytes, "photo"|"clip")]. Checks, cleans and stores them.
    Returns (items to keep on the message, scam reason or None). Refuses nudity
    and known abuse pictures; nothing is stored when anything is refused."""
    from app.services import abuse_hash, nudity_check
    if not files or len(files) > MAX_PHOTOS:
        raise HTTPException(status_code=400, detail=f"Send 1 to {MAX_PHOTOS} photos at a time")
    clips = [f for f in files if f[1] == "clip"]
    if len(clips) > 1 or (clips and len(files) > 1):
        raise HTTPException(status_code=400, detail="Send one video at a time")
    if clips:
        if not await _take(db, f"clips:{me['_id']}", CLIPS_PER_HOUR):
            raise HTTPException(status_code=429, detail=f"You can send {CLIPS_PER_HOUR} videos an hour")
    else:
        for _ in files:
            if not await _take(db, f"photos:{me['_id']}", PHOTOS_PER_HOUR):
                raise HTTPException(status_code=429, detail=f"You can send {PHOTOS_PER_HOUR} photos an hour")
    ready, pictures = [], []
    for data, kind in files:
        if kind == "clip":
            mp4, poster, secs, w, h = await asyncio.to_thread(clean_clip, data)
            frames = await asyncio.to_thread(clip_frames, mp4)
            ready.append({"type": "clip", "data": mp4, "thumb_data": poster, "seconds": round(secs, 1), "w": w, "h": h})
            pictures += frames or ([poster] if poster else [])
        else:
            jpeg, thumb, w, h = await asyncio.to_thread(clean_photo, data)
            ready.append({"type": "photo", "data": jpeg, "thumb_data": thumb, "w": w, "h": h})
            pictures.append(jpeg)
    # known child-abuse pictures: refused, kept as evidence, reported
    for p in pictures:
        hit = await abuse_hash.check(db, p, me)
        if hit:
            raise HTTPException(status_code=422, detail="This can't be sent")
    # nudity: a clear nude picture is refused
    try:
        found = await asyncio.to_thread(nudity_check._detect_many, pictures)
        if found is not None and nudity_check.verdict(found)[0] == "strong":
            raise HTTPException(status_code=422, detail="That photo or video breaks Wano's rules")
    except HTTPException:
        raise
    except Exception:
        logger.warning("chat_media: nudity check unavailable for this upload")
    scam = None
    for it in ready:
        if it["type"] == "photo":
            scam = scam or await asyncio.to_thread(scam_in_picture, it["data"])
    items = []
    try:
        for it in ready:
            ext, ctype = ("mp4", "video/mp4") if it["type"] == "clip" else ("jpg", "image/jpeg")
            key, tkey = _key(ext), _key("jpg")
            await asyncio.to_thread(_put, key, it["data"], ctype)
            stored = {"type": it["type"], "key": key, "url": _url(key), "w": it["w"], "h": it["h"]}
            if it["thumb_data"]:
                await asyncio.to_thread(_put, tkey, it["thumb_data"], "image/jpeg")
                stored.update({"thumb_key": tkey, "thumb": _url(tkey)})
            if it["type"] == "clip":
                stored["seconds"] = it["seconds"]
            items.append(stored)
    except Exception:
        await drop(items)
        logger.exception("chat_media: upload failed")
        raise HTTPException(status_code=502, detail="Couldn't send that. Try again.")
    return items, scam
