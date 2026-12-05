"""The same post sent twice makes one post ("post_offline" switch).

App 2.3.71 keeps a post made with no signal on the phone and sends it by
itself later. On a weak signal the post can reach the server while the reply
never gets back (or the app is closed at that moment); the phone then sends it
again. In a simulation of Ugandan networks that made 4.5% (Kampala Wi-Fi) to
22% (in a taxi, signal in and out) of posts appear twice.

A retry always carries what the first try had: a video's Cloudflare upload
(the app saves its upload address before posting) or the exact list of photo
addresses (each upload makes a new address, so the same list only comes back
from a retry). So: the same person, the same video, or the same photos in the
last few days -> the post they already have, not a new one. Never legitimate
twice anyway: two posts on one video share its file, and deleting one would
take down the other.

Switch off: nothing changes.
"""

from datetime import datetime, timedelta
from typing import Optional

from bson import ObjectId

from app.services import features
from app.services.video_posts import stream_uid_exact_query

PHOTO_DAYS = 4          # the queue gives up after 3 days


async def existing(db, user_id: str, *, stream_uid: Optional[str] = None, images: Optional[list] = None) -> Optional[str]:
    """The id of this person's post already made from the same video or photos, if any."""
    if not (await features.current(db)).get("post_offline"):
        return None
    try:
        creator = ObjectId(user_id)
    except Exception:
        return None
    if stream_uid:
        doc = await db.videos.find_one({"$and": [stream_uid_exact_query(stream_uid), {"creator_id": creator}]}, {"_id": 1})
        return str(doc["_id"]) if doc else None
    if images:
        doc = await db.videos.find_one({
            "creator_id": creator, "media_type": "photo", "images": list(images),
            "created_at": {"$gte": datetime.utcnow() - timedelta(days=PHOTO_DAYS)},
        }, {"_id": 1})
        return str(doc["_id"]) if doc else None
    return None
