"""'Your video is live: share it?' (switch "post_share_ask", app 2.3.84 build 264+).

Right after posting, the app keeps the new video's id and asks this, every few
seconds at first, until the video can be watched. It then offers the creator
the shares that will actually work, and nothing else:

- status: the Status file can be made (the status_share switch, a video post no
  longer than Status allows, a creator 18+ with a known birthday who hasn't
  turned it off). Same rules as status_share.check.
- link: someone without Wano can open the share page (the creator passes the
  public rule: a known birthday, 16+, guest_safe.public_ok).

Only the creator may ask, about their own post. Asking never counts a view.
A post that is held or removed by moderation, private, scheduled or deleted
is never "ready". Nothing here writes anything.
"""
from typing import Optional

from bson import ObjectId
from fastapi import HTTPException

SWITCH = "post_share_ask"
NOT_FOUND = HTTPException(status_code=404, detail="Not found")


async def on(db) -> bool:
    from app.services import creator_push
    try:
        return await creator_push.on(db, SWITCH)
    except Exception:
        return False


async def card(db, video_id: str, user_id: str) -> dict:
    """{ready: False} | {ready: True, status: bool, link: bool, title: str}; 404 otherwise."""
    if not await on(db):
        raise NOT_FOUND
    if not ObjectId.is_valid(str(video_id or "")) or not ObjectId.is_valid(str(user_id or "")):
        raise NOT_FOUND
    video = await db.videos.find_one({"_id": ObjectId(video_id)})
    if not video or video.get("creator_id") != ObjectId(user_id):
        raise NOT_FOUND
    # Gone for good: tell the app to stop asking.
    if video.get("is_active") is False or video.get("deleted_at") or video.get("status") == "cancelled":
        raise NOT_FOUND
    if ((video.get("moderation") or {}).get("state") or "") in ("held", "removed"):
        return {"ready": False, "gone": True}
    from app.services.creators import _showable
    watchable = await db.videos.find_one({"_id": video["_id"], **_showable()}, {"_id": 1})
    if not watchable:
        return {"ready": False}

    creator = await db.users.find_one({"_id": video["creator_id"]},
                                      {"username": 1, "date_of_birth": 1, "status_share_off": 1,
                                       "is_active": 1, "is_banned": 1, "deleted_at": 1})
    from app.services import birthday_gate, guest_safe, status_share
    # A birthday that can't be real (e.g. 1880) is no birthday, as in the
    # birthday question: no public page, no Status from here.
    real = bool(creator) and birthday_gate.usable(creator.get("date_of_birth"))
    link = real and guest_safe.public_ok(creator)
    status = False
    try:
        if real and await status_share.on(db) and status_share.is_video_post(video) and status_share.creator_ok(creator):
            dur = (video.get("metadata") or {}).get("duration")
            if dur is None:
                dur = video.get("duration")
            status = not (isinstance(dur, (int, float)) and dur > status_share.MAX_SECONDS)
    except Exception:
        status = False
    title = video.get("title") or video.get("description") or ""
    return {"ready": True, "status": bool(status), "link": bool(link),
            "title": str(title)[:100] if isinstance(title, str) else ""}
