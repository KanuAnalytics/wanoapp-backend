"""Automatic nudity check for posts and profile pictures (Dec 2026).

Wano had no automatic check: adult pictures were found only when someone
reported them, and signed-out people now open straight into the feed. A
background loop looks at every new post (a few frames of a video, every photo
of a photo post) and every new profile picture with an open-source detector
(NudeNet, MIT licence, runs on our own server: no per-picture fees).

Two switches, both start OFF:
- nudity_check: look and record. A post that looks like nudity shows in
  Admin > Reported posts with what the checker saw; nothing is hidden.
- nudity_hold: also hide. A "strong" post is held for review exactly like a
  post with 3 reports (moderation.hold: private everywhere until a person
  decides); a "strong" profile picture is swapped for the plain avatar until
  restored. "Possible" ones are only listed.

Porn is also looked for in words: captions, hashtags and bios with porn
terms or addresses of adult sites (TEXT_STRONG / TEXT_POSSIBLE, plus extra
words admins keep in config "nudity_words"). A creator with REPEAT posts
hidden by the checker within 30 days can't post for LIMIT_HOURS (lifted
early from Admin); nothing is frozen or deleted automatically.

The detector makes mistakes (traditional dress, breastfeeding, a swimming
pool), so it never removes or bans anyone: a person decides. Wano has no
adult content at all; "18+" elsewhere is only about who may join.

Pictures are fetched only from our own CDN and Cloudflare Stream (no other
hosts, no redirects), at most MAX_BYTES each, and decompression bombs are
refused. Each item is claimed in `nudity_checks` so several server processes
never check the same one twice.
"""

import asyncio
import hashlib
import io
import logging
import re
import threading
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple
from urllib.parse import urlparse

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

logger = logging.getLogger(__name__)

SWITCH = "nudity_check"
HOLD_SWITCH = "nudity_hold"
MODEL = "nudenet-3.4-320n"
VERSION = 1                      # bump to check everything again with new rules

BATCH = 20
RECENT = timedelta(hours=48)
RETRY_FAILED_AFTER = timedelta(days=1)
WORKING_STALE = timedelta(minutes=10)
MAX_BYTES = 6 * 1024 * 1024
MAX_PIXELS = 40_000_000
SIDE = 640                       # pictures are shrunk to this before checking
FRAME_EVERY = 4                  # seconds between video frames looked at
MAX_FRAMES = 15
MAX_PHOTOS = 10
REPEAT = 2                       # posts hidden by the checker in 30 days...
LIMIT_HOURS = 24                 # ...pause posting this long

# Porn in words. Matched as whole words after lowercasing, accents, lookalike
# letters and hidden characters are taken out. Kept to terms that are almost
# never innocent; "sex" alone is not here (sex education, sexual health).
TEXT_STRONG = (
    "porn", "porno", "pornography", "xxx", "sex tape", "sextape", "sex video", "sex videos",
    "nudes", "nude pics", "nude photos", "nude video", "naked pics", "naked video",
    "blowjob", "dick pic", "dick pics", "pussy", "onlyfans", "only fans", "fansly",
    "pornhub", "xvideos", "x videos", "xnxx", "xhamster", "redtube", "youporn", "brazzers",
    "chaturbate", "stripchat", "spankbang", "eporner", "hentai",
)
TEXT_POSSIBLE = ("escort", "escorts", "call girl", "call girls", "hookup", "hook up", "nsfw",
                 "18+ videos", "adult videos", "sexy video", "sexy videos", "dm for videos")
ADULT_SITES = re.compile(r"\b(?:pornhub|xvideos|xnxx|xhamster|redtube|youporn|brazzers|chaturbate|stripchat|"
                         r"spankbang|eporner|onlyfans|fansly)\s*(?:\.|dot)\s*(?:com|tv|net|org)\b")

# What the detector names, and how sure it must be. STRONG = held (with the hold
# switch); MEDIUM twice, or once very sure, is also strong; anything else listed
# here above POSSIBLE is only shown to admins.
#
# Dec 17 2026 (v2): stricter after the first days. Most flags were 0.35-0.5 on
# one still (dark clothes, dancing, babies): not shown any more. A video needs
# the same kind of thing on 2+ stills, or one very sure still, to count as
# sure. Photos (one picture) need the very sure score.
STRONG = {"FEMALE_GENITALIA_EXPOSED": 0.65, "MALE_GENITALIA_EXPOSED": 0.65, "ANUS_EXPOSED": 0.65}
MEDIUM = {"FEMALE_BREAST_EXPOSED": 0.7, "BUTTOCKS_EXPOSED": 0.75}
VERY_SURE = 0.88
POSSIBLE = 0.5
WATCHED = set(STRONG) | set(MEDIUM)

STREAM_HOST_SUFFIX = ".cloudflarestream.com"
STREAM_HOSTS = {"videodelivery.net"}


# ------------------------------------------------------------------ verdict

def verdict(found: List[List[dict]]) -> Tuple[str, List[dict]]:
    """found = one list of detections per picture. Returns ("strong" |
    "possible" | "clean", the detections worth showing an admin)."""
    shown, strong, strong_frames, medium_frames = [], False, 0, 0
    for i, dets in enumerate(found):
        strong_here = medium_here = False
        for d in dets or []:
            label, score = d.get("class"), float(d.get("score") or 0)
            if label not in WATCHED or score < POSSIBLE:
                continue
            shown.append({"label": label, "score": round(score, 2), "picture": i})
            if label in STRONG and score >= STRONG[label]:
                strong_here = True
            if label in MEDIUM and score >= MEDIUM[label]:
                medium_here = True
            if score >= VERY_SURE:
                strong = True
        strong_frames += 1 if strong_here else 0
        medium_frames += 1 if medium_here else 0
    if strong or strong_frames >= 2 or medium_frames >= 3:
        return "strong", shown
    return ("possible" if shown else "clean"), shown


_SPACED = re.compile(r"(?<![a-z0-9])(?:[a-z0-9][\s.\-_*]){2,}[a-z0-9](?![a-z0-9])")


def normal_text(text, digits: bool = False) -> str:
    """Lowercase, no accents, no hidden characters, lookalike letters made
    plain, and "p.o.r.n" / "p o r n" joined up. digits=True also reads 0 as o,
    1 as i and so on (p0rn); it is a second reading, since it spoils "18+"."""
    if not isinstance(text, str):
        return ""
    from app.services.reserved_names import _CONFUSABLE, _INVISIBLE
    t = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    table = _CONFUSABLE if digits else {k: v for k, v in _CONFUSABLE.items() if not chr(k).isdigit()}
    t = t.translate(table).lower()
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    return _SPACED.sub(lambda m: re.sub(r"[\s.\-_*]", "", m.group(0)), t)


def _has(t: str, term: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + r"[\s.\-_*]*".join(re.escape(w) for w in term.split()) + r"(?![a-z0-9])", t) is not None


def text_verdict(texts: List[str], extra: Optional[dict] = None) -> Tuple[str, List[dict]]:
    """Porn in words: ("strong" | "possible" | "clean", what matched)."""
    parts = [x for x in texts if isinstance(x, str)]
    t = " \n ".join([normal_text(x) for x in parts] + [normal_text(x, digits=True) for x in parts])
    if not t.strip():
        return "clean", []
    extra = extra or {}
    strong = list(TEXT_STRONG) + [w for w in extra.get("strong", []) if isinstance(w, str)]
    possible = list(TEXT_POSSIBLE) + [w for w in extra.get("possible", []) if isinstance(w, str)]
    shown = [{"label": "TEXT", "term": w, "score": 1.0} for w in strong if w.strip() and _has(t, w.lower())]
    if ADULT_SITES.search(t):
        shown.append({"label": "ADULT_SITE", "term": ADULT_SITES.search(t).group(0), "score": 1.0})
    if shown:
        return "strong", shown[:6]
    shown = [{"label": "TEXT", "term": w, "score": 0.5} for w in possible if w.strip() and _has(t, w.lower())]
    return ("possible" if shown else "clean"), shown[:6]


def worst(*verdicts: str) -> str:
    order = {"clean": 0, "possible": 1, "strong": 2}
    return max(verdicts, key=lambda v: order.get(v, 0))


async def extra_words(db) -> dict:
    doc = await db.config.find_one({"_id": "nudity_words"}) or {}
    return {k: [w.lower()[:60] for w in doc.get(k, []) if isinstance(w, str)][:500] for k in ("strong", "possible")}


# ------------------------------------------------------------------ the detector

_detector = None
_detector_lock = threading.Lock()
_unavailable = {"why": None}


def _get_detector():
    global _detector
    if _detector is not None:
        return _detector
    with _detector_lock:
        if _detector is None:
            from nudenet import NudeDetector        # heavy; only loaded once the switch is on
            _detector = NudeDetector()
    return _detector


def _decode(data: bytes):
    """Bytes -> an RGBA array at most SIDE wide, or None (not a picture, too big)."""
    from PIL import Image
    try:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:
            pass
        im = Image.open(io.BytesIO(data))
        if im.width * im.height > MAX_PIXELS:
            return None
        im.draft("RGB", (SIDE, SIDE))
        im = im.convert("RGBA")
        im.thumbnail((SIDE, SIDE))
        import numpy as np
        return np.array(im)
    except Exception:
        return None


def _detect_many(pictures: List[bytes]) -> Optional[List[List[dict]]]:
    """Runs in a thread. None if no picture could be read."""
    det = _get_detector()
    out, read = [], 0
    for data in pictures:
        arr = _decode(data)
        if arr is None:
            out.append([])
            continue
        read += 1
        out.append(det.detect(arr))
    return out if read else None


# ------------------------------------------------------------------ where pictures come from

def _cdn_hosts() -> set:
    from app.services.photo_checks import _hosts
    return _hosts()


def allowed(url: Optional[str]) -> bool:
    if not isinstance(url, str) or len(url) > 2048:
        return False
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme != "https" or p.username or p.password or p.port not in (None, 443):
        return False
    return host in STREAM_HOSTS or host.endswith(STREAM_HOST_SUFFIX) or host in _cdn_hosts()


def frame_urls(video: dict) -> List[str]:
    """The pictures to check for one post: photos, or a few video frames."""
    urls: List[str] = []
    imgs = video.get("images")
    if isinstance(imgs, list) and imgs:
        urls += [u for u in imgs[:MAX_PHOTOS] if isinstance(u, str)]
    from app.routes.share import _stream
    host, uid = _stream(video)
    if uid:
        d = video.get("duration") or (video.get("metadata") or {}).get("duration")
        try:
            d = float(d)
        except (TypeError, ValueError):
            d = 0.0
        if d >= FRAME_EVERY:
            n = max(3, min(MAX_FRAMES, int(d // FRAME_EVERY)))
            times = [max(1, round(d * (i + 0.5) / n)) for i in range(n)]
        else:
            times = [1, 3, 6] if d <= 0 else [1]
        urls += [f"https://{host}/{uid}/thumbnails/thumbnail.jpg?time={t}s&height=480"
                 for t in dict.fromkeys(times)]
    thumb = (video.get("urls") or {}).get("thumbnail") if isinstance(video.get("urls"), dict) else None
    if isinstance(thumb, str):
        urls.append(thumb)
    return [u for u in dict.fromkeys(urls) if allowed(u)]


async def _fetch(url: str) -> Optional[bytes]:
    """One picture, or None. No redirects, size-capped."""
    import httpx
    if not allowed(url):
        return None
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            async with client.stream("GET", url) as r:
                if r.status_code != 200:
                    return None
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BYTES:
                        return None
                return bytes(buf)
    except Exception:
        return None


# ------------------------------------------------------------------ claims

def _now() -> datetime:
    return datetime.utcnow()


def video_key(vid) -> str:
    return f"v:{vid}"


def avatar_key(uid, url: str) -> str:
    return f"u:{uid}:{hashlib.sha1(url.encode()).hexdigest()[:12]}"


async def claim(db, key: str) -> bool:
    now = _now()
    try:
        await db.nudity_checks.insert_one({"_id": key, "state": "working", "at": now, "v": VERSION})
        return True
    except DuplicateKeyError:
        pass
    r = await db.nudity_checks.update_one(
        {"_id": key, "$or": [{"state": "failed", "at": {"$lt": now - RETRY_FAILED_AFTER}},
                             {"state": "working", "at": {"$lt": now - WORKING_STALE}},
                             {"v": {"$not": {"$gte": VERSION}}}]},
        {"$set": {"state": "working", "at": now, "v": VERSION}})
    return r.modified_count == 1


async def _finish(db, key: str, state: str, **extra) -> None:
    await db.nudity_checks.update_one({"_id": key}, {"$set": {"state": state, "at": _now(), **extra}})


# ------------------------------------------------------------------ checking

async def _pictures(urls: List[str]) -> List[bytes]:
    got = await asyncio.gather(*[_fetch(u) for u in urls])
    return [g for g in got if g]


async def check_video(db, video: dict, hold_on: bool, words: Optional[dict] = None) -> str:
    key = video_key(video["_id"])
    if not await claim(db, key):
        return "skipped"
    tags = video.get("hashtags") if isinstance(video.get("hashtags"), list) else []
    tv, tshown = text_verdict([video.get("title"), video.get("description"), " ".join(str(h) for h in tags)], words)
    pics = await _pictures(frame_urls(video))
    found = await asyncio.to_thread(_detect_many, pics) if pics else None
    if found is None and tv == "clean":
        await _finish(db, key, "failed")
        return "failed"
    pv, shown = verdict(found or [])
    v, shown = worst(pv, tv), shown + tshown
    auto = {"verdict": v, "found": shown[:12], "at": _now(), "model": MODEL, "v": VERSION}
    await db.videos.update_one({"_id": video["_id"]}, {"$set": {"moderation.auto": auto}})
    held = False
    if v == "strong" and hold_on and not await _staff(db, video.get("creator_id")):
        from app.services import moderation
        mod = video.get("moderation") or {}
        if mod.get("state") not in (moderation.CLEARED, moderation.REMOVED):   # a person already decided
            held = await moderation.hold(db, video["_id"])
            if held:
                await db.videos.update_one({"_id": video["_id"]}, {"$set": {"moderation.held_by": "nudity_check"}})
                await _maybe_limit(db, video.get("creator_id"))
    await _finish(db, key, "done", verdict=v, held=held, kind="video")
    if v != "clean":
        logger.warning("nudity_check: post %s %s%s", video["_id"], v, " (held)" if held else "")
    return v


async def _staff(db, uid) -> bool:
    """Wano's own and staff accounts are listed for review but never hidden or
    paused automatically (the checker paused @WanoTeam on 15 Dec)."""
    if not isinstance(uid, ObjectId):
        return False
    from app.services import staff
    u = await db.users.find_one({"_id": uid}, {"user_type": 1, "staff_role": 1})
    return staff.is_staff(u)


async def _maybe_limit(db, creator_id) -> bool:
    """REPEAT posts hidden by the checker in 30 days: no posting for LIMIT_HOURS.
    Never touches an account already limited or frozen by a person."""
    if not isinstance(creator_id, ObjectId) or await _staff(db, creator_id):
        return False
    since = datetime.now(timezone.utc) - timedelta(days=30)
    n = await db.videos.count_documents({"creator_id": creator_id, "moderation.held_by": "nudity_check",
                                         "moderation.state": {"$in": ["held", "removed"]},
                                         "moderation.held_at": {"$gte": since}})
    if n < REPEAT:
        return False
    until = datetime.now(timezone.utc) + timedelta(hours=LIMIT_HOURS)
    r = await db.users.update_one(
        {"_id": creator_id, "mod_state": {"$exists": False}},
        {"$set": {"mod_state": {"state": "limited", "since": datetime.now(timezone.utc), "until": until,
                                "reason": "nudity", "by": "nudity_check"}}})
    if r.modified_count:
        await db.nudity_checks.update_one(
            {"_id": f"limit:{creator_id}:{_now():%Y%m%d}"},
            {"$setOnInsert": {"kind": "limit", "user_id": creator_id, "state": "done", "verdict": "strong",
                              "held": True, "at": _now(), "found": [{"label": "REPEAT", "term": f"{n} posts hidden",
                                                                     "score": 1.0}]}}, upsert=True)
        logger.warning("nudity_check: %s can't post for %sh (%s posts hidden)", creator_id, LIMIT_HOURS, n)
        return True
    return False


async def check_bio(db, user: dict, hold_on: bool, words: Optional[dict] = None) -> str:
    bio = user.get("bio")
    if not isinstance(bio, str) or not bio.strip():
        return "skipped"
    key = f"b:{user['_id']}:{hashlib.sha1(bio.encode()).hexdigest()[:12]}"
    if not await claim(db, key):
        return "skipped"
    v, shown = text_verdict([bio, user.get("display_name")], words)
    hidden = False
    if v == "strong" and hold_on:
        r = await db.users.update_one({"_id": user["_id"], "bio": bio},
                                      {"$set": {"bio": "", "bio_held": bio, "bio_held_at": _now()}})
        hidden = r.modified_count == 1
    await _finish(db, key, "done", verdict=v, held=hidden, kind="bio", user_id=user["_id"], found=shown,
                  url=None)
    return v


async def check_avatar(db, user: dict, hold_on: bool) -> str:
    url = user.get("profile_picture")
    if not isinstance(url, str) or not allowed(url):
        return "skipped"
    key = avatar_key(user["_id"], url)
    if not await claim(db, key):
        return "skipped"
    data = await _fetch(url)
    found = await asyncio.to_thread(_detect_many, [data]) if data else None
    if found is None:
        await _finish(db, key, "failed")
        return "failed"
    v, shown = verdict(found)
    hidden = False
    if v == "strong" and hold_on:
        # Swap for the plain avatar; the picture is kept so an admin can put it back.
        r = await db.users.update_one({"_id": user["_id"], "profile_picture": url},
                                      {"$set": {"profile_picture": None, "profile_picture_held": url,
                                                "profile_picture_held_at": _now()}})
        hidden = r.modified_count == 1
    await _finish(db, key, "done", verdict=v, held=hidden, kind="avatar", user_id=user["_id"],
                  found=shown[:12], url=url if v != "clean" else None)
    if v != "clean":
        logger.warning("nudity_check: profile picture of %s %s%s", user["_id"], v, " (hidden)" if hidden else "")
    return v


async def _backfill_videos(db, want: int) -> List[dict]:
    """Older public posts, newest first, from a saved place."""
    state = await db.config.find_one({"_id": "nudity_check:videos"}) or {}
    before = state.get("before") if isinstance(state.get("before"), ObjectId) else None
    q = {"is_active": True, "privacy": "public"}
    if before:
        q["_id"] = {"$lt": before}
    docs = await db.videos.find(q, _VIDEO_FIELDS).sort("_id", -1).limit(want).to_list(want)
    upd = {"before": docs[-1]["_id"] if docs else before, "at": _now()}
    if not docs:
        upd["finished"] = True
    await db.config.update_one({"_id": "nudity_check:videos"}, {"$set": upd}, upsert=True)
    return docs


_VIDEO_FIELDS = {"images": 1, "remoteUrl": 1, "remoteUrl_CF": 1, "urls.thumbnail": 1, "duration": 1,
                 "metadata.duration": 1, "media_type": 1, "moderation": 1, "is_active": 1, "creator_id": 1,
                 "title": 1, "description": 1, "hashtags": 1}


async def _unchecked(db, docs: List[dict], kind: str) -> List[dict]:
    keys = {video_key(d["_id"]) if kind == "v" else None: d for d in docs}
    done = {d["_id"] async for d in db.nudity_checks.find(
        {"_id": {"$in": [k for k in keys if k]}, "state": {"$in": ["done", "working"]}, "v": {"$gte": VERSION}},
        {"_id": 1})}
    return [d for k, d in keys.items() if k and k not in done]


async def sweep(db, batch: int = BATCH) -> dict:
    """One round: new posts and new profile pictures first, then older posts."""
    from app.services import creator_push
    if not await creator_push.on(db, SWITCH):
        return {"off": True}
    hold_on = await creator_push.on(db, HOLD_SWITCH)
    since = _now() - RECENT
    recent = await db.videos.find({"created_at": {"$gte": since}, "is_active": True}, _VIDEO_FIELDS) \
        .sort("_id", -1).limit(300).to_list(300)
    videos = await _unchecked(db, recent, "v")
    if len(videos) < batch:
        videos += [d for d in await _unchecked(db, await _backfill_videos(db, batch * 2), "v")
                   if d["_id"] not in {x["_id"] for x in videos}]
    words = await extra_words(db)
    out = {"strong": 0, "possible": 0, "clean": 0, "failed": 0, "skipped": 0}
    for v in videos[:batch]:
        out[await check_video(db, v, hold_on, words)] += 1
    async for u in db.users.find({"updated_at": {"$gte": since},
                                  "$or": [{"profile_picture": {"$type": "string"}}, {"bio": {"$type": "string"}}]},
                                 {"profile_picture": 1, "bio": 1, "display_name": 1}).limit(batch):
        out[await check_avatar(db, u, hold_on)] += 1
        out[await check_bio(db, u, hold_on, words)] += 1
    return out


async def summary(db) -> dict:
    """Admin: how many were checked, and what was found."""
    counts = {}
    async for r in db.nudity_checks.aggregate([{"$group": {"_id": {"kind": "$kind", "state": "$state", "verdict": "$verdict"},
                                                           "n": {"$sum": 1}}}]):
        k = r["_id"]
        counts[f"{k.get('kind') or '?'}:{k.get('state')}:{k.get('verdict') or '-'}"] = r["n"]
    walk = await db.config.find_one({"_id": "nudity_check:videos"}) or {}
    avatars = [{"user_id": str(a.get("user_id")), "kind": a.get("kind"), "verdict": a.get("verdict"),
                "hidden": bool(a.get("held")),
                "found": a.get("found") or [], "at": a.get("at")}
               async for a in db.nudity_checks.find({"kind": {"$in": ["avatar", "bio", "limit"]},
                                                     "verdict": {"$in": ["strong", "possible"]},
                                                     "reviewed": {"$ne": True}}).sort("at", -1).limit(50)]
    return {"counts": counts, "older_posts_walked": bool(walk.get("finished")), "avatars": avatars}


async def decide_avatar(db, user_id: str, action: str) -> dict:
    """Admin, for an account the checker listed: 'restore' puts back a hidden
    profile picture and bio and lifts a posting pause the checker set; 'keep'
    leaves them hidden (or hides a listed picture still showing)."""
    uid = ObjectId(user_id)
    rows = await db.nudity_checks.find({"kind": {"$in": ["avatar", "bio", "limit"]}, "user_id": uid,
                                        "reviewed": {"$ne": True}}).to_list(20)
    u = await db.users.find_one({"_id": uid}, {"profile_picture": 1, "profile_picture_held": 1, "bio": 1,
                                              "bio_held": 1, "mod_state": 1}) or {}
    if action == "restore":
        if u.get("profile_picture_held") and not u.get("profile_picture"):
            await db.users.update_one({"_id": uid}, {"$set": {"profile_picture": u["profile_picture_held"]},
                                                     "$unset": {"profile_picture_held": "", "profile_picture_held_at": ""}})
        if u.get("bio_held") and not u.get("bio"):
            await db.users.update_one({"_id": uid}, {"$set": {"bio": u["bio_held"]},
                                                     "$unset": {"bio_held": "", "bio_held_at": ""}})
        if (u.get("mod_state") or {}).get("by") == "nudity_check":
            await db.users.update_one({"_id": uid, "mod_state.by": "nudity_check"}, {"$unset": {"mod_state": ""}})
    elif action == "keep" and u.get("profile_picture") and any(r.get("url") == u.get("profile_picture") for r in rows):
        await db.users.update_one({"_id": uid}, {"$set": {"profile_picture": None,
                                                          "profile_picture_held": u["profile_picture"],
                                                          "profile_picture_held_at": _now()}})
    await db.nudity_checks.update_many({"_id": {"$in": [r["_id"] for r in rows]}},
                                       {"$set": {"reviewed": True, "reviewed_action": action, "reviewed_at": _now()}})
    return {"user_id": user_id, "action": action}


RESCORE_MARK = "nudity_rescore_v2"


def _rescored(found: list) -> Tuple[str, list]:
    """The verdict the current rules give to what was saved under older ones."""
    pics: dict = {}
    terms = [f for f in found or [] if isinstance(f, dict) and f.get("term")]
    for f in found or []:
        if isinstance(f, dict) and not f.get("term") and isinstance(f.get("picture"), int):
            pics.setdefault(f["picture"], []).append({"class": f.get("label"), "score": f.get("score")})
    v, shown = verdict([pics[i] for i in sorted(pics)])
    if terms:                                  # words in captions or bios keep their own verdict
        return ("strong" if any(t.get("score", 0) >= 1 for t in terms) else worst(v, "possible")), shown + terms
    return v, shown


async def rescore_once(db) -> int:
    """Once: re-judge everything already checked with the stricter rules, so
    the Reported posts list drops the weak flags. Never hides anything."""
    if await db.config.find_one({"_id": RESCORE_MARK}):
        return 0
    n = 0
    async for v in db.videos.find({"moderation.auto.verdict": {"$in": ["strong", "possible"]}},
                                  {"moderation.auto": 1}):
        auto = (v.get("moderation") or {}).get("auto") or {}
        nv, shown = _rescored(auto.get("found") or [])
        if nv != auto.get("verdict"):
            await db.videos.update_one({"_id": v["_id"]}, {"$set": {"moderation.auto.verdict": nv,
                                                                    "moderation.auto.found": shown[:12],
                                                                    "moderation.auto.rescored": True}})
            n += 1
    async for c in db.nudity_checks.find({"verdict": {"$in": ["strong", "possible"]}, "kind": {"$in": ["avatar", "video"]}},
                                         {"found": 1, "verdict": 1}):
        nv, _ = _rescored(c.get("found") or [])
        if nv != c.get("verdict"):
            await db.nudity_checks.update_one({"_id": c["_id"]}, {"$set": {"verdict": nv, "rescored": True}})
    await db.config.update_one({"_id": RESCORE_MARK}, {"$set": {"at": _now(), "changed": n}}, upsert=True)
    logger.warning("nudity_check: re-judged %s posts with the v2 rules", n)
    return n


class NudityLoop:
    def __init__(self):
        self._task: Optional[asyncio.Task] = None

    async def _run(self):
        from app.core.database import get_database
        try:
            await rescore_once(get_database())
        except Exception:
            logger.exception("nudity_check rescore failed")
        while True:
            pause = 20
            try:
                r = await sweep(get_database())
                if r.get("off") or not any(r.get(k) for k in ("strong", "possible", "clean", "failed")):
                    pause = 120
            except asyncio.CancelledError:
                raise
            except ImportError as e:
                if _unavailable["why"] is None:
                    logger.error("nudity_check: the detector isn't installed (%s); checking is paused", e)
                _unavailable["why"] = str(e)
                pause = 600
            except Exception:
                logger.exception("nudity_check sweep failed")
                pause = 120
            await asyncio.sleep(pause)

    def start(self):
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            self._task = None


nudity_loop = NudityLoop()
