"""
app/services/music_cut.py

A song that should start part-way in ("use the chorus"): the server cuts the
song from that point and hands the cut file to the video editor (the Lambda),
which always plays music from its first second. The Lambda doesn't change.

- Only songs already allowed for posts reach here (stitch_jobs validates the
  URL before the job is saved): our own Spaces CDN or the song library.
- The cut is a stream copy (no re-encode), so it takes well under a second.
- Cuts are kept on Spaces under a name made from the song and the start, so
  the same part of the same song is cut once and reused.
- Any failure returns None and the post goes ahead with the song from its
  start, as before. A post never fails because of this.
"""

import asyncio
import hashlib
import logging
import os
import subprocess
import tempfile
from typing import Optional

from app.core.config import settings

logger = logging.getLogger(__name__)

FOLDER = "music-cuts"
MAX_START = 900.0          # seconds; nothing sensible starts later than 15 minutes in
CUT_LENGTH = 180           # seconds kept after the start; the editor loops the song if a video is longer
WORK_TIMEOUT = 60

_lock: Optional[asyncio.Lock] = None
_preview_lock: Optional[asyncio.Lock] = None


def _gate() -> asyncio.Lock:
    """One cut at a time for posts."""
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


def _preview_gate() -> asyncio.Lock:
    """Previews queue separately, so a slow preview never holds up a post."""
    global _preview_lock
    if _preview_lock is None:
        _preview_lock = asyncio.Lock()
    return _preview_lock


def clean_start(value) -> float:
    """A start in whole seconds; anything odd becomes 0 (the song's start).
    Whole seconds keep the number of stored cuts per song small (at most
    MAX_START of them), so nobody can fill storage by asking for 45.1, 45.2…"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    if v != v or v <= 0:
        return 0.0
    return float(round(min(v, MAX_START)))


def cut_key(uri: str, start: float) -> str:
    ext = os.path.splitext(uri.split("?", 1)[0])[1].lower()
    ext = ext if ext in (".m4a", ".mp3", ".aac", ".wav") else ".m4a"
    digest = hashlib.sha256(f"{uri}|{start:.1f}".encode()).hexdigest()[:24]
    return f"{FOLDER}/{digest}{ext}"


def cut_url(key: str) -> str:
    return f"{settings.DO_SPACES_CDN_URL.rstrip('/')}/{settings.DO_SPACES_BUCKET_NAME}/{key}"


def ffmpeg_args(src: str, start: float, out: str) -> list:
    return ["nice", "-n", "19", "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-protocol_whitelist", "https,tls,tcp,file",
            "-ss", f"{start:.1f}", "-i", src, "-t", str(CUT_LENGTH),
            "-map", "0:a:0", "-c", "copy", "-movflags", "+faststart", out]


def _client():
    from app.services.upload_DO import _spaces_client
    return _spaces_client()


def _exists(key: str) -> bool:
    try:
        _client().head_object(Bucket=settings.DO_SPACES_BUCKET_NAME, Key=key)
        return True
    except Exception:
        return False


def _make(uri: str, start: float, key: str) -> str:
    if _exists(key):
        return cut_url(key)
    ext = os.path.splitext(key)[1]
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, f"cut{ext}")
        subprocess.run(ffmpeg_args(uri, start, out), check=True, timeout=WORK_TIMEOUT,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        with open(out, "rb") as f:
            data = f.read()
    if len(data) < 1000:
        raise ValueError("cut came out empty (start past the end of the song?)")
    content_type = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".aac": "audio/aac"}.get(ext, "audio/mp4")
    _client().put_object(Bucket=settings.DO_SPACES_BUCKET_NAME, Key=key, Body=data, ACL="public-read",
                         ContentType=content_type, CacheControl="public, max-age=31536000, immutable")
    return cut_url(key)


async def from_start(uri: Optional[str], start) -> Optional[str]:
    """The URL of the song cut from `start`, or None to use the song as it is."""
    s = clean_start(start)
    if not uri or s <= 0:
        return None
    try:
        async with _gate():
            return await asyncio.to_thread(_make, uri, s, cut_key(uri, s))
    except Exception as e:
        logger.warning("Music cut failed (%s at %.1fs); using the song from its start: %s", uri, s, e)
        return None


# ---------------------------------------------------------------- light previews
# A 15-second taste of a song, small enough for mobile data (about 120 KB at
# 64 kbps instead of a 3–5 MB song). Made once per song and start, then reused
# from Spaces by everyone. Only a song's start or its chorus are offered, so
# there are at most two per song.
PREVIEW_FOLDER = "music-previews"
PREVIEW_SECONDS = 15
PREVIEW_BITRATE = "64k"


def preview_key(uri: str, start: float) -> str:
    digest = hashlib.sha256(f"preview|{uri}|{start:.1f}|{PREVIEW_SECONDS}|{PREVIEW_BITRATE}".encode()).hexdigest()[:24]
    return f"{PREVIEW_FOLDER}/{digest}.m4a"


def preview_args(src: str, start: float, out: str) -> list:
    fade_out = PREVIEW_SECONDS - 1
    return ["nice", "-n", "19", "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-protocol_whitelist", "https,tls,tcp,file",
            "-ss", f"{start:.1f}", "-i", src, "-t", str(PREVIEW_SECONDS), "-vn", "-map", "0:a:0",
            "-af", f"afade=t=in:d=0.3,afade=t=out:st={fade_out}:d=1",
            "-c:a", "aac", "-b:a", PREVIEW_BITRATE, "-ac", "2", "-movflags", "+faststart", out]


def _make_preview(uri: str, start: float, key: str) -> str:
    if _exists(key):
        return cut_url(key)
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "preview.m4a")
        subprocess.run(preview_args(uri, start, out), check=True, timeout=WORK_TIMEOUT,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        with open(out, "rb") as f:
            data = f.read()
    if len(data) < 1000:
        raise ValueError("preview came out empty")
    _client().put_object(Bucket=settings.DO_SPACES_BUCKET_NAME, Key=key, Body=data, ACL="public-read",
                         ContentType="audio/mp4", CacheControl="public, max-age=31536000, immutable")
    return cut_url(key)


async def preview(uri: Optional[str], start) -> Optional[str]:
    """URL of a light 15-second preview from `start`, or None (use the song itself)."""
    if not uri:
        return None
    s = clean_start(start)
    try:
        async with _preview_gate():
            return await asyncio.to_thread(_make_preview, uri, s, preview_key(uri, s))
    except Exception as e:
        logger.warning("Music preview failed (%s at %.0fs): %s", uri, s, e)
        return None
