"""
app/services/stitch_jobs.py

Multi-clip posts. A job waits in `pending_videos` until Cloudflare Stream has
processed every clip, then the editVideo Lambda stitches them into one video
and the result is saved as a normal post.
"""

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlparse

import boto3
from botocore.config import Config
from bson import ObjectId

from app.core.config import settings
from app.core.database import get_database
from app.services.upload_DO import (
    delete_stream_video,
    extract_stream_uid,
    get_stream_video_name,
    get_stream_video_status,
)
from app.services.songs import load_json_songs
from app.services.video_posts import DEFAULT_THUMBNAIL, create_video_post, stream_uid_exact_query

from app.services import music_cut
logger = logging.getLogger(__name__)

STATUS_WAITING = "waiting"
STATUS_PROCESSING = "processing"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"

# Only videos uploaded under this folder are ever deleted after stitching. Posts are
# uploaded under "videos/", so a post passed in as a clip can never be removed.

STITCHED_WIDTH = 1080
STITCHED_HEIGHT = 1920

MAX_CLIPS = 20
# How long stitching itself may run before the job is written off.
STALE_JOB_MINUTES = 30
# How long a job may wait for its clips to finish uploading. The app uploads
# in the background and resumes after a relaunch, so this has to be generous.
STALE_WAITING_MINUTES = 24 * 60

_STREAM_HOSTS = ("videodelivery.net",)
_STREAM_HOST_SUFFIXES = (".cloudflarestream.com",)
_STREAM_UID_RE = re.compile(r"^[a-f0-9]{32}$")


class StitchValidationError(ValueError):
    """The request names a clip or song the Lambda must not fetch."""


def _is_stream_host(host: str) -> bool:
    host = (host or "").lower()
    return host in _STREAM_HOSTS or any(host.endswith(sfx) for sfx in _STREAM_HOST_SUFFIXES)


def validate_clip_url(url: str) -> str:
    """Clips must be Cloudflare Stream playback URLs: https, a Stream host, and
    a 32-hex UID as the first path segment. Returns the UID."""
    parsed = urlparse(url or "")
    if parsed.scheme != "https" or not _is_stream_host(parsed.hostname or "") or parsed.username or parsed.port:
        raise StitchValidationError("Clips must be Cloudflare Stream videos")
    parts = [p for p in parsed.path.split("/") if p]
    if not parts or not _STREAM_UID_RE.match(parts[0]):
        raise StitchValidationError("Clip URL has no valid Cloudflare Stream id")
    return parts[0]


# Folders on our storage that hold music (library imports, older songs).
MUSIC_FOLDERS = ("songs/", "audio/", "music/")


async def validate_audio_uri(db, uri: str) -> None:
    """Music must be on our Spaces CDN, or be the uri of a song in the library."""
    parsed = urlparse(uri or "")
    if parsed.scheme != "https" or parsed.username or parsed.port:
        raise StitchValidationError("Audio must be an https URL")
    # Retired catalog audio is unavailable even if it lives on our own CDN.
    known = await db.songs.find_one({"uri": uri, "is_active": {"$ne": False}}, {"_id": 1})
    if known:
        return
    if await db.songs.find_one({"uri": uri}, {"_id": 1}):
        raise StitchValidationError("This sound is no longer available")
    # Our own storage also holds private things (voice notes, chat photos,
    # Wano TV films, evidence). Only the music folders count as music, so a
    # voice note someone received can't become the sound of a public post.
    cdn_prefix = settings.DO_SPACES_CDN_URL.rstrip("/") + "/"
    if uri.startswith(cdn_prefix):
        rest = uri[len(cdn_prefix):].split("?", 1)[0]
        bucket = settings.DO_SPACES_BUCKET_NAME.strip("/") + "/"
        if rest.startswith(bucket):
            rest = rest[len(bucket):]
        if ".." not in rest and "%" not in rest and rest.startswith(MUSIC_FOLDERS):
            return
    if any(s.get("uri") == uri for s in load_json_songs()):
        return
    raise StitchValidationError("Audio must be a song from the library")


async def fail_stale_jobs(db, minutes: int = STALE_JOB_MINUTES,
                          waiting_minutes: int = STALE_WAITING_MINUTES) -> int:
    """Jobs whose stitching stopped responding (a lost webhook, a crashed
    worker) are marked failed so they stop holding clips.

    A job stays "waiting" for as long as its clips are still uploading, and
    the app uploads them in the background, carrying on across app launches,
    so a post on a slow connection can legitimately sit there for hours.
    That state therefore gets its own, far longer limit: sweeping it after
    half an hour threw away posts whose upload was merely slow, and the
    clips arriving afterwards could no longer start them.
    """
    now = datetime.utcnow()
    result = await db.pending_videos.update_many(
        {"$or": [
            {"status": STATUS_PROCESSING,
             "updated_at": {"$lt": now - timedelta(minutes=minutes)}},
            {"status": STATUS_WAITING,
             "updated_at": {"$lt": now - timedelta(minutes=waiting_minutes)}},
        ]},
        {"$set": {
            "status": STATUS_FAILED,
            "error": "timed out",
            "updated_at": now,
        }},
    )
    return result.modified_count

# asyncio only keeps weak references to tasks, so running jobs are held here until they finish.
_running_tasks = set()


async def create_stitch_job(
    user_id: str,
    clips: list,
    audio_url: Optional[str],
    keep_original_sound: bool,
    post: dict,
    video_volume: float = 1.0,
    music_volume: float = 1.0,
    music_start: float = 0.0,
) -> str:
    """
    clips: [{"url", "start", "end"}] in playback order; end=None means to the end of the clip.
    post: {"title", "description", "sound", "privacy", "thumbnail", "categoryId", "subcategoryId", "comments_enabled"}
    """
    db = get_database()

    try:
        await fail_stale_jobs(db, STALE_JOB_MINUTES)
    except Exception:
        logger.exception("Could not fail stale stitch jobs")

    if not clips or len(clips) > MAX_CLIPS:
        raise StitchValidationError(f"A post can have 1 to {MAX_CLIPS} clips")

    clip_docs = []
    for clip in clips:
        stream_uid = validate_clip_url(clip["url"])
        clip_docs.append({
            "url": clip["url"],
            "stream_uid": stream_uid,
            "start": clip.get("start") or 0.0,
            "end": clip.get("end"),
            "ready": False,
        })

    if audio_url:
        await validate_audio_uri(db, audio_url)

    now = datetime.utcnow()
    result = await db.pending_videos.insert_one({
        "creator_id": ObjectId(user_id),
        "status": STATUS_WAITING,
        "clips": clip_docs,
        "audio_url": audio_url,
        "keep_original_sound": keep_original_sound,
        "video_volume": video_volume,
        "music_volume": music_volume,
        "music_start": music_cut.clean_start(music_start) if audio_url else 0.0,
        "post": post,
        "error": None,
        "result": None,
        "clips_cleaned_at": None,
        "clip_cleanup": None,
        "created_at": now,
        "updated_at": now,
    })
    job_id = result.inserted_id

    try:
        # The job is saved before the clips are checked, so a webhook that arrives
        # during the check still finds it. A clip that finished earlier sends no
        # further webhook, which is why each one is also asked for directly here.
        for stream_uid in {c["stream_uid"] for c in clip_docs if c["stream_uid"]}:
            status = await asyncio.to_thread(get_stream_video_status, stream_uid)
            if status.get("readyToStream"):
                await _mark_clip_ready(stream_uid)

        await _start_if_all_ready(job_id)
    except Exception as e:
        # Never leave a job "waiting" forever because the checks above broke.
        logger.exception("Stitch job %s failed while starting", job_id)
        await db.pending_videos.update_one(
            {"_id": job_id, "status": {"$in": [STATUS_WAITING, STATUS_PROCESSING]}},
            {"$set": {"status": STATUS_FAILED, "error": f"could not start: {e}", "updated_at": datetime.utcnow()}},
        )
        raise
    return str(job_id)


async def handle_stream_video_ready(stream_uid: str) -> None:
    """Called by the Cloudflare webhook when any Stream video becomes ready."""
    db = get_database()
    await _mark_clip_ready(stream_uid)
    cursor = db.pending_videos.find(
        {"status": STATUS_WAITING, "clips.stream_uid": stream_uid},
        {"_id": 1},
    )
    async for job in cursor:
        await _start_if_all_ready(job["_id"])

    await _delete_clips_once_stitched_video_is_ready(stream_uid)


async def handle_stream_video_failed(stream_uid: str, reason: str) -> None:
    """Called by the Cloudflare webhook when Stream could not process a video."""
    db = get_database()
    await db.pending_videos.update_many(
        {"status": STATUS_WAITING, "clips.stream_uid": stream_uid},
        {"$set": {
            "status": STATUS_FAILED,
            "error": f"Cloudflare could not process clip {stream_uid}: {reason}",
            "updated_at": datetime.utcnow(),
        }},
    )


async def _delete_clips_once_stitched_video_is_ready(stitched_uid: str) -> None:
    """
    Source clips are only removed after Cloudflare has processed the stitched
    video, so a result that fails to process never costs the user their footage.
    """
    db = get_database()
    # Claimed in a single update, so a repeated webhook cannot run the cleanup twice.
    job = await db.pending_videos.find_one_and_update(
        {"status": STATUS_COMPLETED, "result.stream_uid": stitched_uid, "clips_cleaned_at": None},
        {"$set": {"clips_cleaned_at": datetime.utcnow()}},
    )
    if job is None:
        return

    outcomes = []
    for stream_uid in dict.fromkeys(c["stream_uid"] for c in job["clips"] if c["stream_uid"]):
        try:
            kept_because = await _reason_to_keep_clip(stream_uid, job["_id"])
            if kept_because is None:
                await asyncio.to_thread(delete_stream_video, stream_uid)
        except Exception as e:
            logger.exception("Could not clean up clip %s of stitch job %s", stream_uid, job["_id"])
            kept_because = f"error: {e}"
        outcomes.append({"stream_uid": stream_uid, "deleted": kept_because is None, "kept_because": kept_because})

    await db.pending_videos.update_one({"_id": job["_id"]}, {"$set": {"clip_cleanup": outcomes}})


async def _reason_to_keep_clip(stream_uid: str, job_id: ObjectId) -> Optional[str]:
    db = get_database()

    name = await asyncio.to_thread(get_stream_video_name, stream_uid)
    if name is None:
        return "already gone from Cloudflare"
    # No check on the clip's Stream name here. There used to be one ("must
    # start with clips/") as a guard against deleting an ordinary upload, but
    # the app's presigns named clips videos/... for a long time, so the guard
    # only ever kept clips that should have gone. What actually protects
    # footage is the two checks below: a video attached to a post, or still
    # needed by another job, is never deleted.

    if await db.videos.find_one(stream_uid_exact_query(stream_uid), {"_id": 1}):
        return "it is the video of a post"

    loose = {"$regex": re.escape(stream_uid)}
    if await db.drafts.find_one(
        {"is_active": True, "$or": [{"clips.remoteUrl": loose}, {"clips.trimmedUri": loose}]},
        {"_id": 1},
    ):
        return "a draft still uses it"

    other_job = await db.pending_videos.find_one(
        {
            "_id": {"$ne": job_id},
            "status": {"$in": [STATUS_WAITING, STATUS_PROCESSING]},
            "clips.stream_uid": stream_uid,
        },
        {"_id": 1},
    )
    if other_job:
        return "another stitch job still needs it"

    return None


async def _mark_clip_ready(stream_uid: str) -> None:
    db = get_database()
    await db.pending_videos.update_many(
        {"status": STATUS_WAITING, "clips.stream_uid": stream_uid},
        {"$set": {"clips.$[clip].ready": True, "updated_at": datetime.utcnow()}},
        array_filters=[{"clip.stream_uid": stream_uid}],
    )


async def _start_if_all_ready(job_id: ObjectId) -> None:
    db = get_database()
    # Moving the job from waiting to processing in a single update means only
    # one caller can start it, even if two webhooks arrive together.
    job = await db.pending_videos.find_one_and_update(
        {"_id": job_id, "status": STATUS_WAITING, "clips.ready": {"$ne": False}},
        {"$set": {"status": STATUS_PROCESSING, "updated_at": datetime.utcnow()}},
    )
    if job is None:
        return

    task = asyncio.create_task(_run_job(job))
    _running_tasks.add(task)
    task.add_done_callback(_running_tasks.discard)


async def _run_job(job: dict) -> None:
    db = get_database()
    try:
        # The part of the song the creator picked: the server cuts the song
        # there first, since the editor always plays music from its start.
        music_url = await music_cut.from_start(job.get("audio_url"), job.get("music_start"))
        stitched = await asyncio.to_thread(_invoke_edit_video_lambda, _build_lambda_payload(job, music_url))
        video_id = await _create_post(job, stitched)
        try:   # the joined video's upload became a post (Admin > Posting attempts)
            from app.services import upload_attempts
            await upload_attempts.note_posted(db, [stitched.get("stream_uid")])
        except Exception:
            logger.warning("Stitch job %s: upload attempt not marked posted", job["_id"], exc_info=True)
        await db.pending_videos.update_one(
            {"_id": job["_id"]},
            {"$set": {
                "status": STATUS_COMPLETED,
                "result": {
                    "stream_uid": stitched["stream_uid"],
                    "file_url": stitched["file_url"],
                    "video_id": video_id,
                },
                "updated_at": datetime.utcnow(),
            }},
        )
    except Exception as e:
        logger.exception("Stitch job %s failed", job["_id"])
        await db.pending_videos.update_one(
            {"_id": job["_id"]},
            {"$set": {"status": STATUS_FAILED, "error": str(e), "updated_at": datetime.utcnow()}},
        )


def _build_lambda_payload(job: dict, music_url: Optional[str] = None) -> dict:
    video_urls = []
    for clip in job["clips"]:
        item = {"url": clip["url"], "start": clip["start"]}
        if clip.get("end") is not None:
            item["end"] = clip["end"]
        video_urls.append(item)

    payload = {
        "videoUrls": video_urls,
        "filename": f"stitched_{job['_id']}.mp4",
        # Jobs saved before volumes existed have neither key; 1 is unchanged.
        "videoVolume": job.get("video_volume", 1.0),
    }
    if job.get("audio_url"):
        payload["audio"] = {"uri": music_url or job["audio_url"]}
        payload["keepOriginalSound"] = bool(job.get("keep_original_sound"))
        payload["musicVolume"] = job.get("music_volume", 1.0)
    return payload


def _invoke_edit_video_lambda(payload: dict) -> dict:
    client = boto3.client(
        "lambda",
        region_name=settings.EDIT_VIDEO_LAMBDA_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        # A retry would stitch and upload the video a second time, so there are none.
        config=Config(read_timeout=900, connect_timeout=10, retries={"total_max_attempts": 1}),
    )
    response = client.invoke(
        FunctionName=settings.EDIT_VIDEO_LAMBDA_NAME,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode(),
    )
    body = json.loads(response["Payload"].read())

    if response.get("FunctionError"):
        raise RuntimeError(f"editVideo failed: {body.get('errorMessage', body)}")

    result = json.loads(body["body"])
    if not result.get("stream_uid") or not result.get("file_url"):
        raise RuntimeError(f"editVideo returned an unexpected result: {result}")
    return result


def _requested_duration(job: dict) -> float:
    return float(sum((clip["end"] - clip["start"]) for clip in job["clips"] if clip.get("end") is not None))


async def _create_post(job: dict, stitched: dict) -> str:
    post = job.get("post") or {}
    duration = float(stitched.get("duration") or _requested_duration(job))
    reply_to = post.get("reply_to") if isinstance(post.get("reply_to"), dict) else None
    scheduled_at = post.get("scheduled_at")
    spread_at = None
    if scheduled_at is None and reply_to is None and post.get("trial") is not True \
            and (post.get("privacy") or "public") == "public":
        from app.services import paid_creators
        spread_at = await paid_creators.spread_slot(get_database(), job["creator_id"])
        if spread_at is not None:
            scheduled_at = spread_at
            post = {**post, "scheduled_at": spread_at}
    video_id = await create_video_post(
        job["creator_id"],
        remote_url=stitched["file_url"],
        remote_url_cf=stitched["file_url"],
        title=post.get("title"),
        description=post.get("description"),
        privacy=post.get("privacy") or "public",
        thumbnail=post.get("thumbnail") or DEFAULT_THUMBNAIL,
        duration=duration,
        end=duration,
        # The Cloudflare webhook flips this once Stream has processed the stitched video.
        is_ready_to_stream=False,
        width=STITCHED_WIDTH,
        height=STITCHED_HEIGHT,
        comments_enabled=post.get("comments_enabled", True),
        category_id=post.get("categoryId"),
        subcategory_id=post.get("subcategoryId"),
        supports_landscape=False,
        sound=post.get("sound"),
        scheduled_at=scheduled_at,
        scheduled_timezone=post.get("scheduled_timezone"),
        reply_to=reply_to,
        spread=spread_at is not None,
        points_category=post.get("points_category"),
        trial=post.get("trial") is True,
        ai_generated=post.get("ai_generated") is True,
        challenge_id=post.get("challenge_id") if isinstance(post.get("challenge_id"), str) else None,
    )
    from app.services import paid_creators
    await paid_creators.after_post(get_database(), job["creator_id"], spread_at)
    if not post.get("scheduled_at") and post.get("trial") is not True and (post.get("privacy") or "public") == "public":
        from app.services import mentions
        mentions.notify_later(get_database(), str(job["creator_id"]), post.get("description"), video_id)
    if reply_to:
        from app.services import replies
        await replies.after_create(get_database(), reply_to, str(video_id), str(job["creator_id"]),
                                   bool(post.get("scheduled_at")))
    return video_id
