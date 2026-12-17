"""Post to Status ("status_share" switch, app 2.3.74).

WhatsApp Status is where people in Uganda share video, and a link isn't a
video. The share sheet's "Post to your Status" asks the server for a copy of
the post that carries Wano's name: a small "Wano · @creator" mark in a corner,
then a 2-second card at the end (@creator, "Watch more on Wano",
wanoafrica.com). The phone downloads that file and hands it to the phone's own
share sheet (WhatsApp Status, TikTok, Instagram, or saving it).

- Who: signed-in people, for public, live, video posts (not photo posts, not
  Wano TV) of at most MAX_SECONDS. The copy is the first CLIP_SECONDS (WhatsApp
  Status takes 90 seconds) plus the card.
- Creators: an adult with a known birthday (18+) only; under-18 and
  unknown-age creators' videos never leave Wano this way. A creator can turn it
  off for all their videos (Settings).
- Making it: ffmpeg on this server, one at a time, at low priority, capped in
  time and by how many can wait. The finished file is kept on Spaces and reused
  for everyone (per post and creator handle) until the post changes.
- Source: the post's Cloudflare Stream MP4 (Stream makes it when asked), or an
  MP4 on Spaces for older posts.

Switch off: the endpoints answer 404 and the app shows no button.
"""

import asyncio
import logging
import re
import subprocess
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from bson import ObjectId

logger = logging.getLogger(__name__)

SWITCH = "status_share"
MAX_SECONDS = 600            # longer posts get the link instead
CLIP_SECONDS = 90            # WhatsApp Status's own limit: the copy is the first 90 s
OUT_W, OUT_H = 720, 1280
CARD_SECONDS = 2
FOLDER = "status"
WORK_TIMEOUT = 240           # ffmpeg's own limit, seconds
STALE_MINUTES = 6            # a job "working" longer than this has died
MAX_WAITING = 4              # more than this in the queue: "busy, try again"
PER_USER_HOUR = 12           # files asked for per person per hour
DOWNLOAD_WAIT = 90           # seconds to wait for Stream to make the MP4

_lock: Optional[asyncio.Lock] = None


def _gate() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


class StatusError(Exception):
    def __init__(self, code: str, message: str, http: int = 422):
        super().__init__(message)
        self.code, self.message, self.http = code, message, http


async def on(db) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, SWITCH)


def _uid(video: dict) -> Optional[str]:
    from app.services.upload_DO import extract_stream_uid
    sid = video.get("stream_uid")
    if isinstance(sid, str) and re.fullmatch(r"[a-f0-9]{32}", sid):
        return sid
    urls = video.get("urls") or {}
    for u in (video.get("remoteUrl_CF"), video.get("remoteUrl"), urls.get("original"), urls.get("hls_playlist")):
        uid = extract_stream_uid(u or "")
        if uid and re.fullmatch(r"[a-f0-9]{32}", uid):
            return uid
    return None


def safe_source(url) -> bool:
    """Only an https MP4 on Wano's own Spaces (CDN or origin) or Cloudflare
    Stream. The post's URLs come from the phone, so anything else (another
    host, a look-alike path, a port, a login in the URL) is refused: the server
    must never fetch an address someone chose."""
    from urllib.parse import urlparse
    from app.core.config import settings
    if not isinstance(url, str) or len(url) > 2000:
        return False
    try:
        p = urlparse(url)
        host = (p.hostname or "").lower()
        port = p.port
    except ValueError:
        return False
    if p.scheme != "https" or p.username or p.password or port not in (None, 443):
        return False
    cdn = (urlparse(settings.DO_SPACES_CDN_URL or "").hostname or "").lower()
    bucket = (settings.DO_SPACES_BUCKET_NAME or "").lower()
    # Spaces: only Wano's own bucket (its CDN, bucket.region.…, or region/…/bucket/), not anyone's.
    ours = bool(bucket) and host.endswith(".digitaloceanspaces.com") and (
        host.startswith(bucket + ".") or p.path.lower().startswith(f"/{bucket}/"))
    ok_host = (host == cdn and bool(cdn)) or ours or host == "videodelivery.net" or host.endswith(".cloudflarestream.com")
    return ok_host and p.path.lower().endswith(".mp4")


def _spaces_mp4(video: dict) -> Optional[str]:
    urls = video.get("urls") or {}
    for u in (video.get("remoteUrl"), urls.get("download"), urls.get("original")):
        if safe_source(u) and "cloudflarestream" not in u and "videodelivery" not in u:
            return u
    return None


def is_video_post(video: dict) -> bool:
    if video.get("images") or video.get("media_type") == "photo":
        return False
    return bool(_uid(video) or _spaces_mp4(video))


def creator_ok(creator: Optional[dict]) -> bool:
    """Adults with a known birthday who haven't turned it off."""
    if not creator or creator.get("status_share_off") is True:
        return False
    from app.services import staff
    return staff.is_adult(creator)


async def check(db, video_id: str, user_id: str) -> tuple:
    """(video, creator) when this post may be made into a Status file, else StatusError."""
    if not await on(db):
        raise StatusError("off", "Not found", 404)
    if not ObjectId.is_valid(str(video_id)):
        raise StatusError("missing", "Video not found", 404)
    from app.services.creators import _showable
    video = await db.videos.find_one({"_id": ObjectId(video_id), **_showable(),
                                      "moderation.state": {"$nin": ["held", "removed"]}})
    if not video:
        raise StatusError("missing", "Video not found", 404)
    if not is_video_post(video):
        raise StatusError("not_video", "Only videos can go to Status. Share the link instead.")
    dur = (video.get("metadata") or {}).get("duration")
    if isinstance(dur, (int, float)) and dur > MAX_SECONDS:
        raise StatusError("too_long", "This video is too long for Status. Share the link instead.")
    creator = await db.users.find_one({"_id": video.get("creator_id")},
                                      {"username": 1, "date_of_birth": 1, "status_share_off": 1})
    if not creator_ok(creator):
        raise StatusError("creator_off", "This creator keeps their videos on Wano. Share the link instead.", 403)
    return video, creator


# How the file is encoded: what WhatsApp Status (and iPhone's own player and
# TikTok/Instagram) accept everywhere. Without -profile/-level x264 picked High
# @ level 6.2 with a microsecond timescale, and WhatsApp on iPhone answered
# "Couldn't add" (Dec 2026). Main @ 3.1, 30 fps on a 30k timescale, capped bitrate.
ENCODE = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-threads", "2",
          "-profile:v", "main", "-level:v", "3.1", "-pix_fmt", "yuv420p", "-r", "30",
          "-video_track_timescale", "30000", "-maxrate", "2500k", "-bufsize", "5000k",
          "-c:a", "aac", "-b:a", "96k", "-ar", "44100", "-ac", "2", "-movflags", "+faststart"]
# Bump when ENCODE or the look changes: copies made the old way are made again.
RECIPE = 2


def _key(video_id: str, handle: str) -> str:
    return f"{video_id}:{handle.lower()}:r{RECIPE}"


async def request(db, video_id: str, user_id: str, now: Optional[datetime] = None) -> dict:
    """Ask for the Status file: {state: ready, url} | {state: working} | {state: busy}."""
    now = now or datetime.utcnow()
    video, creator = await check(db, video_id, user_id)
    from app.services import adoption
    await adoption.used(db, user_id, "status_share")
    handle = creator.get("username") or "wano"
    key = _key(str(video["_id"]), handle)
    doc = await db.status_files.find_one({"_id": key})
    if doc and doc.get("state") == "ready" and doc.get("url"):
        return {"state": "ready", "url": doc["url"]}
    if doc and doc.get("state") == "working" and doc.get("started_at") and \
            now - doc["started_at"] < timedelta(minutes=STALE_MINUTES):
        return {"state": "working"}
    # Failed twice lately: stop trying (the app offers the link instead).
    if doc and doc.get("state") == "failed" and (doc.get("tries") or 0) >= 2 and doc.get("failed_at") and \
            now - doc["failed_at"] < timedelta(minutes=30):
        raise StatusError("failed", "Couldn't make this video for Status. Share the link instead.", 502)
    # Limits: per person, and how many can wait at once.
    hour = now - timedelta(hours=1)
    asked = await db.status_asks.count_documents({"user": str(user_id), "at": {"$gte": hour}})
    if asked >= PER_USER_HOUR:
        raise StatusError("limit", "You've posted a lot to Status. Try again in a while.", 429)
    waiting = await db.status_files.count_documents(
        {"state": "working", "started_at": {"$gte": now - timedelta(minutes=STALE_MINUTES)}})
    if waiting >= MAX_WAITING:
        return {"state": "busy"}
    await db.status_asks.insert_one({"user": str(user_id), "at": now, "video": str(video["_id"])})
    try:
        await db.status_asks.create_index("at", expireAfterSeconds=2 * 3600)
    except Exception:
        pass
    # Claim the job atomically: two taps at once start one job, not two.
    from pymongo.errors import DuplicateKeyError
    stale = now - timedelta(minutes=STALE_MINUTES)
    try:
        claimed = await db.status_files.find_one_and_update(
            {"_id": key, "$or": [{"state": {"$ne": "working"}}, {"started_at": {"$lt": stale}}]},
            {"$set": {"state": "working", "started_at": now, "video_id": str(video["_id"]), "handle": handle},
             "$inc": {"tries": 1}},
            upsert=True)
    except DuplicateKeyError:
        return {"state": "working"}          # someone else claimed it a moment ago
    if claimed is not None and claimed.get("state") == "working" and claimed.get("started_at") and \
            claimed["started_at"] >= stale:
        return {"state": "working"}
    _start(db, video, handle, key)
    return {"state": "working"}


def _start(db, video: dict, handle: str, key: str) -> None:
    """Runs the job in the background (tests replace this)."""
    asyncio.get_running_loop().create_task(_job(db, video, handle, key))


async def _job(db, video: dict, handle: str, key: str) -> None:
    try:
        async with _gate():
            src = await _source(video)
            blob = await asyncio.to_thread(make_file, src, handle)
            url = await asyncio.to_thread(_store, str(video["_id"]), blob)
        await db.status_files.update_one({"_id": key}, {"$set": {"state": "ready", "url": url,
                                                                  "made_at": datetime.utcnow()}})
    except Exception as e:
        logger.warning("status file for %s failed: %s", video.get("_id"), str(e)[:300])
        await db.status_files.update_one({"_id": key}, {"$set": {"state": "failed", "error": str(e)[:200],
                                                                  "failed_at": datetime.utcnow()}})


async def _source(video: dict) -> str:
    """A URL ffmpeg can read: Stream's MP4 (made when asked) or a Spaces MP4."""
    uid = _uid(video)
    if not uid:
        mp4 = _spaces_mp4(video)
        if not mp4:
            raise StatusError("not_video", "No video file")
        return mp4
    from app.services import tv_cf
    st = await asyncio.to_thread(tv_cf.enable_download, uid)
    waited = 0
    while not st.get("ready"):
        if waited >= DOWNLOAD_WAIT:
            raise StatusError("slow", "Stream didn't make the MP4 in time")
        await asyncio.sleep(3)
        waited += 3
        st = await asyncio.to_thread(tv_cf.download_status, uid)
    url = await asyncio.to_thread(tv_cf.download_url, uid)
    if not safe_source(url):
        raise StatusError("not_video", "Unexpected video address")
    return url


# ---------------------------------------------------------------- pictures
DARK = (15, 17, 17)
LOGO = Path(__file__).resolve().parent.parent / "static" / "admin" / "logo.png"
LIGHT = (238, 239, 240)


def _font(size: int):
    from PIL import ImageFont
    return ImageFont.load_default(size=size)


def _centre(draw, y: int, text: str, size: int, fill, width: int = OUT_W) -> int:
    f = _font(size)
    box = draw.textbbox((0, 0), text, font=f)
    w, h = box[2] - box[0], box[3] - box[1]
    draw.text(((width - w) // 2, y), text, font=f, fill=fill)
    return y + h


def clean_handle(handle: str) -> str:
    h = re.sub(r"[^A-Za-z0-9_.]", "", handle or "")[:30]
    return h or "wano"


def card_png(handle: str) -> bytes:
    """The 2-second end card: Wano, @creator, and how to get the app."""
    from io import BytesIO
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (OUT_W, OUT_H), DARK)
    d = ImageDraw.Draw(img)
    y = 640
    try:
        logo = Image.open(LOGO).convert("RGBA")
        w = 480
        logo = logo.resize((w, round(logo.height * w / logo.width)), Image.LANCZOS)
        img.paste(logo, ((OUT_W - w) // 2, 470), logo)
        y = 470 + logo.height + 30
    except Exception:
        y = _centre(d, 520, "Wano", 88, LIGHT)
    y = _centre(d, y + 20, f"@{clean_handle(handle)}", 44, (185, 191, 193))
    # People watching a Status can't tap a link: the card names the app and
    # where to find it (Dec 2026, Eilmer: "Get Wano App", not just the website).
    y = _centre(d, y + 90, "Get Wano App", 52, LIGHT)
    y = _centre(d, y + 24, "Free on Play Store & App Store", 36, (58, 181, 134))
    _centre(d, y + 40, "Search \u201cWano\u201d", 34, (185, 191, 193))
    out = BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def mark_png(handle: str) -> bytes:
    """The small corner mark shown while the video plays."""
    from io import BytesIO
    from PIL import Image, ImageDraw
    text = f"Wano · @{clean_handle(handle)}"
    f = _font(28)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    box = probe.textbbox((0, 0), text, font=f)
    w, h = box[2] - box[0] + 28, box[3] - box[1] + 18
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2, fill=(15, 17, 17, 150))
    d.text((14, 6 - box[1]), text, font=f, fill=(255, 255, 255, 235))
    out = BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


# ---------------------------------------------------------------- ffmpeg
def _input(src: str) -> list:
    """Options for reading the post: web only (https) for real posts, a local
    file only in tests; and always read as MP4, so a file that is really a
    playlist (which could point ffmpeg at the server's own files) is refused."""
    proto = "https,tls,tcp" if src.startswith("https://") else "file"
    return ["-protocol_whitelist", proto, "-f", "mov", "-t", str(CLIP_SECONDS), "-i", src]


def probe(src: str) -> tuple:
    """(has sound, length in seconds or None), read with ffmpeg itself (the
    server may not have ffprobe): `ffmpeg -i` lists the streams and the
    length, then stops because no output is given."""
    try:
        r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", *_input(src)],
                           capture_output=True, text=True, timeout=30)
        log = r.stderr or ""
    except Exception:
        return True, None          # unknown: try with sound first (make_file falls back)
    audio = bool(re.search(r"Stream #\d+:\d+.*: Audio:", log))
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", log)
    length = None
    if m:
        length = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        length = min(length, CLIP_SECONDS) if length > 0 else None
    return audio, length


def ffmpeg_args(src: str, card: str, mark: str, out: str) -> list:
    """A post with sound. Inputs: 0 the post, 1 the card, 2 the mark, 3 the
    card's silence. Kept separate so tests can check it without running it."""
    graph = (f"[0:v]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease,"
             f"pad={OUT_W}:{OUT_H}:(ow-iw)/2:(oh-ih)/2:color=0x0F1111,setsar=1,fps=30[base];"
             f"[base][2:v]overlay=24:H-h-160,format=yuv420p,setpts=PTS-STARTPTS[v0];"
             f"[1:v]scale={OUT_W}:{OUT_H},setsar=1,fps=30,format=yuv420p[vc];"
             f"[0:a]aresample=44100,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[a0];"
             f"[3:a]atrim=0:{CARD_SECONDS}[ac];"
             "[v0][a0][vc][ac]concat=n=2:v=1:a=1[v][a]")
    return ["nice", "-n", "19", "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y",
            *_input(src),
            "-loop", "1", "-t", str(CARD_SECONDS), "-i", card,
            "-i", mark,
            "-f", "lavfi", "-t", str(CARD_SECONDS), "-i", "anullsrc=r=44100:cl=stereo",
            "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
            *ENCODE, out]


def make_file(src: str, handle: str) -> bytes:
    """Runs ffmpeg; returns the finished MP4."""
    with tempfile.TemporaryDirectory() as tmp:
        card, mark, out = Path(tmp) / "card.png", Path(tmp) / "mark.png", Path(tmp) / "status.mp4"
        card.write_bytes(card_png(handle))
        mark.write_bytes(mark_png(handle))
        audio, length = probe(src)
        run = lambda a: subprocess.run(a, check=True, timeout=WORK_TIMEOUT, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE)
        if audio:
            try:
                run(ffmpeg_args(src, str(card), str(mark), str(out)))
            except subprocess.CalledProcessError:
                # The probe was wrong (no sound after all): silence instead.
                run(_silent_args(src, str(card), str(mark), str(out), length))
        else:
            run(_silent_args(src, str(card), str(mark), str(out), length))
        data = out.read_bytes()
        if len(data) < 1000:
            raise StatusError("empty", "The file came out empty")
        return data


def _silent_args(src: str, card: str, mark: str, out: str, length: Optional[float] = None) -> list:
    """A post without sound: silence exactly as long as the video, then the
    card with its own silence. Without a known length it can't be done (the
    silence would outlast the video), so it refuses."""
    if not length:
        raise StatusError("unreadable", "Couldn't read this video")
    vf = (f"[0:v]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease,"
          f"pad={OUT_W}:{OUT_H}:(ow-iw)/2:(oh-ih)/2:color=0x0F1111,setsar=1,fps=30[base];"
          f"[base][2:v]overlay=24:H-h-160,format=yuv420p,setpts=PTS-STARTPTS[v0];"
          f"[1:v]scale={OUT_W}:{OUT_H},setsar=1,fps=30,format=yuv420p[vc];"
          f"[4:a]atrim=0:{CARD_SECONDS}[ac];")
    # The first part's silence must match the video's length: ffmpeg's concat
    # pads a short audio stream, so a long enough silence trimmed by -t works.
    graph = vf + "[3:a]asetpts=PTS-STARTPTS[a0];[v0][a0][vc][ac]concat=n=2:v=1:a=1[v][a]"
    return ["nice", "-n", "19", "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y",
            *_input(src),
            "-loop", "1", "-t", str(CARD_SECONDS), "-i", card,
            "-i", mark,
            "-f", "lavfi", "-t", str(length), "-i", "anullsrc=r=44100:cl=stereo",
            "-f", "lavfi", "-t", str(CARD_SECONDS), "-i", "anullsrc=r=44100:cl=stereo",
            "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
            *ENCODE, out]


def _store(video_id: str, data: bytes) -> str:
    from app.core.config import settings
    from app.services import small_images
    key = f"{FOLDER}/{video_id}-{uuid.uuid4().hex[:12]}.mp4"
    small_images._client().put_object(Bucket=settings.DO_SPACES_BUCKET_NAME, Key=key, Body=data, ACL="public-read",
                                      ContentType="video/mp4", CacheControl="public, max-age=31536000, immutable")
    return f"{settings.DO_SPACES_CDN_URL}/{settings.DO_SPACES_BUCKET_NAME}/{key}"


# ---------------------------------------------------------------- creators
async def setting(db, user_id: str) -> dict:
    u = await db.users.find_one({"_id": ObjectId(user_id)}, {"status_share_off": 1, "date_of_birth": 1})
    from app.services import staff
    return {"on": not (u or {}).get("status_share_off"), "eligible": bool(u and staff.is_adult(u))}


async def set_setting(db, user_id: str, value: bool) -> dict:
    await db.users.update_one({"_id": ObjectId(user_id)}, {"$set": {"status_share_off": not value}})
    if not value:
        # Files already made stay usable by nobody new: drop them from the cache.
        mine = [str(v["_id"]) async for v in db.videos.find({"creator_id": ObjectId(user_id)}, {"_id": 1})]
        if mine:
            await db.status_files.delete_many({"video_id": {"$in": mine}})
    return await setting(db, user_id)
