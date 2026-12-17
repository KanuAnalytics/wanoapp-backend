"""Did people try a feature after What's new told them about it? (Dec 2026)

used(): the first time someone uses a feature, one small row is saved
(feature_use: "<feature>:<user id>" -> first_at). Later uses write nothing.
Feature names are the switch names (show_me, find_friends, groups,
status_share), the same name an announcement's "Only while this is on" uses.

tried(): for one announcement, of the people it was shown to, how many first
used its feature within 7 days after seeing it, and how many had already used
it before (they didn't need telling).

Best effort: a failure here never breaks the feature itself.
"""

import logging
from datetime import datetime, timedelta
from typing import Optional

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

logger = logging.getLogger(__name__)

WINDOW = timedelta(days=7)
FEATURES = ("show_me", "find_friends", "groups", "status_share")
SCAN_MAX = 50000


def _now() -> datetime:
    return datetime.utcnow()


async def used(db, uid, feature: str, now: Optional[datetime] = None) -> None:
    if feature not in FEATURES:
        return
    try:
        oid = uid if isinstance(uid, ObjectId) else ObjectId(str(uid))
        await db.feature_use.insert_one({"_id": f"{feature}:{oid}", "f": feature, "u": oid, "first_at": now or _now()})
    except DuplicateKeyError:
        pass
    except Exception:
        logger.exception("feature_use write failed")


async def tried(db, a: dict, now: Optional[datetime] = None) -> Optional[dict]:
    feature = a.get("feature")
    if feature not in FEATURES:
        return None
    now = now or _now()
    shown = {}
    async for s in db.announce_seen.find({"a": a["_id"]}, {"at": 1}).limit(SCAN_MAX):
        uid = s["_id"].split(":", 1)[1] if isinstance(s["_id"], str) and ":" in s["_id"] else None
        if uid and isinstance(s.get("at"), datetime):
            shown[f"{feature}:{uid}"] = s["at"]
    if not shown:
        return {"shown": 0, "tried_7d": 0, "already": 0, "waiting": 0, "rate": None}
    after = already = waiting = 0
    firsts = {}
    keys = list(shown)
    for i in range(0, len(keys), 2000):
        async for r in db.feature_use.find({"_id": {"$in": keys[i:i + 2000]}}, {"first_at": 1}):
            firsts[r["_id"]] = r["first_at"]
    for k, seen_at in shown.items():
        first = firsts.get(k)
        if first is not None and first < seen_at:
            already += 1
        elif first is not None and first <= seen_at + WINDOW:
            after += 1
        elif seen_at > now - WINDOW:
            waiting += 1  # still inside their 7 days
    judged = len(shown) - already - waiting
    return {"shown": len(shown), "tried_7d": after, "already": already, "waiting": waiting,
            "rate": round(after / judged, 3) if judged > 0 else None}


async def ensure_indexes(db):
    await db.feature_use.create_index([("f", 1), ("first_at", -1)])
