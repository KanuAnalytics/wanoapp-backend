"""install_source (Dec 2026, app 2.3.84): which store each account's app came from
(Google Play, Palm Store on TECNO/Infinix/itel, or the App Store), so the Admin page can
show what each store brings and every partner pitch is backed by real numbers.

The app knows its store from its build (the Palm Store APK is built with its own tag) and
sends it once after sign-in. The first store an account reports is kept and never changed:
a troll re-sending a different store can't move an account, and a made-up store is refused.
Only counts: nothing here changes what anyone sees in the app.
"""

from datetime import datetime, timedelta
from typing import Dict, List

from bson import ObjectId

SWITCH = "install_source"
STORES = ("play", "palmstore", "appstore")
NAMES = {"play": "Google Play", "palmstore": "Palm Store (TECNO, Infinix, itel)", "appstore": "App Store"}


def clean(store) -> str:
    s = str(store or "").strip().lower()
    if s not in STORES:
        raise ValueError("Unknown store")
    return s


async def record(db, user_id: str, store) -> bool:
    """Keep the account's first store. True when this call recorded it."""
    s = clean(store)
    if not ObjectId.is_valid(str(user_id)):
        return False
    res = await db.users.update_one(
        {"_id": ObjectId(str(user_id)), "install_source": {"$exists": False}},
        {"$set": {"install_source": s, "install_source_at": datetime.utcnow()}})
    return bool(getattr(res, "modified_count", 0))


async def counts(db, days: int = 7) -> List[Dict]:
    """Per store: accounts, new in the last `days`, and how many have posted a video."""
    since = datetime.utcnow() - timedelta(days=days)
    out = []
    for s in STORES:
        q = {"install_source": s}
        total = await db.users.count_documents(q)
        new = await db.users.count_documents({**q, "install_source_at": {"$gte": since}})
        posted = await db.users.count_documents({**q, "videos_count": {"$gt": 0}})
        out.append({"store": s, "name": NAMES[s], "accounts": total, "new": new, "posted": posted})
    return out
