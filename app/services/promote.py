"""Promote: a business pays to show one of its posts to more people ("promote" switch, off by default).

A business buys people reached (a package from its country's prices, see
app/services/business.py), not days. The flow:

    review -> (approved) unpaid -> claimed -> live -> done | ended
           -> rejected                     (credit: approved -> live directly)

- Only an approved business account; only its own public, ready post that
  moderation isn't holding; at most OPEN_MAX promotions at once.
- Wano reviews every promotion (the post itself) before anyone pays.
- Paid with credit (from the Business plan, or reach a promotion didn't use)
  it goes live once approved. Otherwise the business pays by mobile money,
  types the transaction ID, and staff confirm the money arrived.
- Live until `people` different people were shown it, or LIVE_DAYS. What
  wasn't reached becomes credit: never lost.

Who sees a promoted post (decided here, never by the app):
- For You, signed in, an app that asks for sponsored posts (2.3.82+ sends
  sponsored=1 and shows the "Sponsored" label; older apps never get one);
- the viewer's country is the promotion's, and their Home Ground city when the
  promotion names one;
- not in their first FIRST_DAY_HOURS on Wano, never under-18s by saved
  birthday, alcohol ("drinks" businesses) only to known adults;
- at most one sponsored post in every GAP posts they're shown, the same
  promotion at most PER_DAY times a day, never their own, and never a business
  they said "Not interested" to in the last HIDE_DAYS days.
"""

import random
from datetime import datetime, timedelta
from typing import List, Optional

from bson import ObjectId
from fastapi import HTTPException
from pymongo import ReturnDocument

SWITCH = "promote"
OPEN_MAX = 3
LIVE_DAYS = 14
GAP = 8
PER_DAY = 2
HIDE_DAYS = 30
FIRST_DAY_HOURS = 24
CACHE_SECONDS = 30
OPEN_STATES = ("review", "unpaid", "claimed", "live")
REASONS = {
    "misleading": "The post makes claims we can't accept",
    "scam": "The post asks people for money or personal details",
    "category": "Wano doesn't accept this kind of business",
    "quality": "The video is hard to see or hear",
    "not_business": "The post isn't about your business",
    "other": "Something else",
}
_cache: dict = {"at": 0.0, "db": None, "rows": []}


def _now() -> datetime:
    return datetime.utcnow()


def _oid(x, what="Promotion not found") -> ObjectId:
    try:
        return ObjectId(str(x))
    except Exception:
        raise HTTPException(status_code=404, detail=what)


async def on(db) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, SWITCH)


async def require(db):
    from app.services import business, creator_push
    await creator_push.require(db, SWITCH)
    await business.require(db)


def clear_cache():
    _cache.update({"at": 0.0, "db": None, "rows": []})


def out(p: dict) -> dict:
    pay = p.get("payment") or {}
    return {"id": str(p["_id"]), "video_id": str(p["video_id"]), "state": p["state"], "people": p["people"],
            "reached": p.get("reached", 0), "price": p.get("price"), "currency": p.get("currency"),
            "with_credit": bool(p.get("with_credit")), "city": p.get("city_name"), "country": p.get("country"),
            "reference": pay.get("reference"), "reason": p.get("reason"), "created_at": p.get("created_at"),
            "starts_at": p.get("starts_at"), "ends_at": p.get("ends_at"), "thumbnail": p.get("thumbnail")}


async def _video(db, owner: ObjectId, vid: str) -> dict:
    from app.services.creators import _showable
    v = await db.videos.find_one({"_id": _oid(vid, "Post not found"), "creator_id": owner, **_showable()},
                                 {"urls": 1, "moderation": 1, "status": 1})
    if not v:
        raise HTTPException(status_code=404, detail="Pick one of your own public posts")
    mod = v.get("moderation") if isinstance(v.get("moderation"), dict) else {}
    if mod.get("state") in ("held", "removed") or (mod.get("flags") or 0) > 0:
        raise HTTPException(status_code=409, detail="This post is still being checked")
    return v


async def create(db, me_id: str, *, video_id: str, package: int, city_key: Optional[str] = None,
                 with_credit: bool = False) -> dict:
    from app.services import business, home_ground
    me = await business._user(db, me_id)
    if not business.approved(me):
        raise HTTPException(status_code=403, detail="Your business account isn't approved yet")
    country = business.biz(me).get("country")
    row = await business.country_prices(db, country)
    packs = (row or {}).get("promote") or []
    if not packs:
        raise HTTPException(status_code=409, detail="Promote isn't available in your country yet")
    if isinstance(package, bool) or not isinstance(package, int) or not 0 <= package < len(packs):
        raise HTTPException(status_code=422, detail="Pick a package")
    pack = packs[package]
    v = await _video(db, me["_id"], video_id)
    if await db.promos.count_documents({"by": me["_id"], "state": {"$in": list(OPEN_STATES)}}) >= OPEN_MAX:
        raise HTTPException(status_code=429, detail=f"You can have {OPEN_MAX} promotions at once")
    if await db.promos.find_one({"video_id": v["_id"], "state": {"$in": list(OPEN_STATES)}}):
        raise HTTPException(status_code=409, detail="This post is already being promoted")
    city_name = None
    if city_key:
        c = home_ground.CITY.get(city_key) if isinstance(city_key, str) else None
        if not c or (c.get("country") or "").upper() != country:
            raise HTTPException(status_code=422, detail="Pick a city in your country")
        city_name = c.get("name")
    if with_credit and business.credit(me) < pack["people"]:
        raise HTTPException(status_code=409, detail="Not enough Promote credit for this package")
    doc = {"by": me["_id"], "business": business.biz(me).get("name"), "category": business.biz(me).get("category"),
           "video_id": v["_id"], "thumbnail": (v.get("urls") or {}).get("thumbnail"), "country": country,
           "city_key": city_key or None, "city_name": city_name, "people": pack["people"],
           "price": None if with_credit else pack["price"], "currency": row["currency"],
           "with_credit": bool(with_credit), "state": "review", "reached": 0, "created_at": _now()}
    res = await db.promos.insert_one(doc)
    doc["_id"] = res.inserted_id
    return out(doc)


async def mine(db, me_id: str) -> List[dict]:
    from app.services import business
    me = await business._user(db, me_id)
    await settle(db)
    rows = [p async for p in db.promos.find({"by": me["_id"]}).sort("created_at", -1).limit(30)]
    return [{**out(p), "stats": await stats(db, p)} for p in rows]


async def claim_paid(db, me_id: str, pid: str, reference) -> dict:
    from app.services import business, show_me
    me = await business._user(db, me_id)
    ref = business.clean_ref(reference)
    if not await show_me._take(db, f"bizclaim:{me['_id']}", business.CLAIMS_PER_DAY, 24):
        raise HTTPException(status_code=429, detail="Too many tries today")
    if await db.promos.find_one({"payment.reference": ref, "_id": {"$ne": _oid(pid)}, "payment.state": {"$ne": "rejected"}}) or \
            await db.biz_orders.find_one({"reference": ref, "state": {"$ne": "rejected"}}):
        raise HTTPException(status_code=409, detail="That transaction ID was already used")
    p = await db.promos.find_one_and_update(
        {"_id": _oid(pid), "by": me["_id"], "state": {"$in": ["unpaid", "claimed"]}},
        {"$set": {"state": "claimed", "payment": {"reference": ref, "state": "claimed", "at": _now()}}},
        return_document=ReturnDocument.AFTER)
    if not p:
        raise HTTPException(status_code=404, detail="Promotion not found")
    return out(p)


async def cancel(db, me_id: str, pid: str) -> dict:
    """Before it's paid or live, a business may cancel. Credit put aside comes back."""
    from app.services import business
    me = await business._user(db, me_id)
    p = await db.promos.find_one_and_update({"_id": _oid(pid), "by": me["_id"], "state": {"$in": ["review", "unpaid"]}},
                                            {"$set": {"state": "cancelled", "ended_at": _now()}},
                                            return_document=ReturnDocument.AFTER)
    if not p:
        raise HTTPException(status_code=409, detail="This promotion can't be cancelled now")
    return out(p)


async def _go_live(db, p: dict) -> None:
    now = _now()
    await db.promos.update_one({"_id": p["_id"]}, {"$set": {"state": "live", "starts_at": now,
                                                           "ends_at": now + timedelta(days=LIVE_DAYS)}})
    clear_cache()
    from app.services import business
    await business.notify(db, p["by"], "Your promotion is live",
                          f"Wano is showing your post to {p['people']:,} people. Watch the numbers on wanoafrica.com/business.",
                          {"type": "business", "promo_id": str(p["_id"])})


async def admin_review(db, admin: str, pid: str, action: str, reason: str = "") -> dict:
    from app.services import business
    p = await db.promos.find_one({"_id": _oid(pid)})
    if not p or p["state"] != "review":
        raise HTTPException(status_code=409, detail="Only promotions waiting for review")
    now = _now()
    if action == "reject":
        if reason not in REASONS:
            raise HTTPException(status_code=422, detail="Pick a reason")
        await db.promos.update_one({"_id": p["_id"]}, {"$set": {"state": "rejected", "reason": REASONS[reason],
                                                               "decided_by": admin, "decided_at": now}})
        await business.notify(db, p["by"], "Your promotion wasn't approved", REASONS[reason])
        return {"ok": True, "state": "rejected"}
    if action != "approve":
        raise HTTPException(status_code=422, detail="approve or reject")
    if p.get("with_credit"):
        if not await business.take_credit(db, p["by"], p["people"]):
            await db.promos.update_one({"_id": p["_id"]}, {"$set": {"with_credit": False, "state": "unpaid",
                                                                   "decided_by": admin, "decided_at": now}})
            return {"ok": True, "state": "unpaid"}
        await db.promos.update_one({"_id": p["_id"]}, {"$set": {"decided_by": admin, "decided_at": now}})
        await _go_live(db, p)
        return {"ok": True, "state": "live"}
    await db.promos.update_one({"_id": p["_id"]}, {"$set": {"state": "unpaid", "decided_by": admin, "decided_at": now}})
    await business.notify(db, p["by"], "Your promotion is approved",
                          "Pay on wanoafrica.com/business and it goes live once we see the payment.")
    return {"ok": True, "state": "unpaid"}


async def admin_confirm(db, admin: str, pid: str, ok: bool, reason: str = "") -> dict:
    from app.services import business
    p = await db.promos.find_one({"_id": _oid(pid)})
    if not p or p["state"] != "claimed":
        raise HTTPException(status_code=409, detail="Only promotions marked paid")
    if not ok:
        await db.promos.update_one({"_id": p["_id"]}, {"$set": {"state": "unpaid", "payment.state": "rejected",
                                                               "payment.reason": (reason or "")[:200],
                                                               "payment.by": admin}})
        await business._fake_ref(db, p["by"])
        await business.notify(db, p["by"], "We couldn't find your payment",
                              "Check the transaction ID and type it again on wanoafrica.com/business.")
        return {"ok": True, "state": "unpaid"}
    res = await db.promos.update_one({"_id": p["_id"], "state": "claimed"},
                                     {"$set": {"payment.state": "paid", "payment.by": admin, "payment.confirmed_at": _now()}})
    if not getattr(res, "modified_count", 1):
        raise HTTPException(status_code=409, detail="Already decided")
    await _go_live(db, p)
    return {"ok": True, "state": "live"}


async def admin_pause(db, admin: str, pid: str) -> dict:
    """Pull a live promotion (reports, a mistake). What wasn't reached goes back as credit."""
    p = await db.promos.find_one({"_id": _oid(pid), "state": "live"})
    if not p:
        raise HTTPException(status_code=409, detail="Only live promotions")
    await _finish(db, p, "ended", by=admin)
    return {"ok": True}


async def admin_list(db) -> dict:
    await settle(db)
    q = {"$or": [{"state": {"$in": ["review", "claimed", "live"]}},
                 {"created_at": {"$gte": _now() - timedelta(days=30)}}]}
    rows = [p async for p in db.promos.find(q).sort("created_at", -1).limit(300)]
    users = {u["_id"]: u async for u in db.users.find({"_id": {"$in": list({p["by"] for p in rows})}},
                                                      {"username": 1})}
    return {"promos": [{**out(p), "business": p.get("business"), "category": p.get("category"),
                        "username": (users.get(p["by"]) or {}).get("username"), "user_id": str(p["by"]),
                        "stats": await stats(db, p) if p["state"] in ("live", "done", "ended") else None}
                       for p in rows],
            "reasons": REASONS}


# ------------------------------------------------------------------ settling

async def _finish(db, p: dict, state: str, by: Optional[str] = None) -> None:
    from app.services import business
    res = await db.promos.update_one({"_id": p["_id"], "state": "live"},
                                     {"$set": {"state": state, "ended_at": _now(), "ended_by": by}})
    if not getattr(res, "modified_count", 0):
        return
    clear_cache()
    left = max(0, int(p["people"]) - int(p.get("reached") or 0))
    await business.add_credit(db, p["by"], left)
    if state == "done":
        await business.notify(db, p["by"], "Your promotion is done",
                              f"{p['people']:,} people saw your post. See the numbers on wanoafrica.com/business.")
    elif left:
        await business.notify(db, p["by"], "Your promotion ended",
                              f"{left:,} people it didn't reach were added to your Promote credit.")


async def settle(db) -> int:
    n = 0
    now = _now()
    async for p in db.promos.find({"state": "live", "$or": [{"ends_at": {"$lte": now}},
                                                              {"$expr": {"$gte": ["$reached", "$people"]}}]}):
        await _finish(db, p, "done" if p.get("reached", 0) >= p["people"] else "ended")
        n += 1
    return n


# ------------------------------------------------------------------ delivery

async def _running(db) -> List[dict]:
    import time
    if _cache["db"] is db and time.time() - _cache["at"] < CACHE_SECONDS:
        return _cache["rows"]
    now = _now()
    rows = [p async for p in db.promos.find({"state": "live", "ends_at": {"$gt": now}})]
    rows = [p for p in rows if p.get("reached", 0) < p["people"]]
    _cache.update({"at": time.time(), "db": db, "rows": rows})
    return rows


def _minor(u: dict) -> bool:
    from app.services import home_ground
    a = home_ground.age_of(u.get("date_of_birth"))
    return a is not None and a < 18


def eligible_viewer(u: Optional[dict], now: Optional[datetime] = None) -> bool:
    if not u or u.get("is_active") is False or u.get("is_banned") is True:
        return False
    made = u.get("created_at")
    made = made.replace(tzinfo=None) if isinstance(made, datetime) else None
    if not made or made > (now or _now()) - timedelta(hours=FIRST_DAY_HOURS):
        return False
    return not _minor(u)


def matches(p: dict, u: dict, now: Optional[datetime] = None) -> bool:
    from app.services import business, flyers
    loc = u.get("localization") if isinstance(u.get("localization"), dict) else {}
    if (loc.get("country") or "").upper() != p.get("country"):
        return False
    from app.services import home_ground
    if p.get("city_key") and home_ground.city_of(u) != p["city_key"]:
        return False
    if p.get("by") == u.get("_id"):
        return False
    if p.get("category") in flyers.ADULTS_ONLY and not flyers.known_adult(u, now):
        return False
    hidden = u.get("promo_hidden") if isinstance(u.get("promo_hidden"), dict) else {}
    until = hidden.get(str(p.get("by")))
    if isinstance(until, datetime) and until > (now or _now()):
        return False
    return True


async def pick(db, viewer: str, user: dict, used: set) -> Optional[dict]:
    """One promoted post for this page, or None. Call only for signed-in For You pages from new apps."""
    if not await on(db):
        return None
    now = _now()
    if not eligible_viewer(user, now):
        return None
    rows = [p for p in await _running(db) if str(p["video_id"]) not in used and matches(p, user, now)]
    if not rows:
        return None
    recent = [i async for i in db.feed_impressions.find({"viewer": viewer}, {"source": 1}).sort("at", -1).limit(GAP - 1)]
    if any(i.get("source") == "sponsored" for i in recent):
        return None
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    random.shuffle(rows)
    # Furthest from its target first, so small packages don't starve.
    rows.sort(key=lambda p: (p.get("reached", 0) / max(1, p["people"])))
    for p in rows[:5]:
        seen = await db.feed_impressions.count_documents({"viewer": viewer, "video_id": p["video_id"],
                                                          "source": "sponsored", "at": {"$gte": day}})
        if seen < PER_DAY:
            return p
    return None


async def count_reach(db, viewer: str, p: dict) -> None:
    """Called when a sponsored post is served: one person counts once per promotion."""
    try:
        await db.promo_reach.insert_one({"promo_id": p["_id"], "viewer": viewer, "at": _now()})
    except Exception:
        return   # duplicate key: already reached
    await db.promos.update_one({"_id": p["_id"]}, {"$inc": {"reached": 1}})


def label_for(p: dict) -> dict:
    return {"name": p.get("business") or "a business", "promo_id": str(p["_id"]), "business_id": str(p["by"])}


async def not_interested(db, me_id: str, pid: str) -> dict:
    p = await db.promos.find_one({"_id": _oid(pid)}, {"by": 1})
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    await db.users.update_one({"_id": _oid(me_id)},
                              {"$set": {f"promo_hidden.{p['by']}": _now() + timedelta(days=HIDE_DAYS)}})
    return {"ok": True}


async def stats(db, p: dict) -> dict:
    """People reached, times shown, and how many watched to the end."""
    start, end = p.get("starts_at"), p.get("ended_at") or p.get("ends_at") or _now()
    if not start:
        return {"reached": 0, "shown": 0, "finished": 0, "watch_rate": 0}
    imp = [i async for i in db.feed_impressions.aggregate([
        {"$match": {"video_id": p["video_id"], "source": "sponsored", "at": {"$gte": start, "$lte": end}}},
        {"$group": {"_id": None, "shown": {"$sum": 1},
                    "watched": {"$sum": {"$cond": [{"$gte": [{"$ifNull": ["$portion", -1]}, 0]}, 1, 0]}},
                    "finished": {"$sum": {"$cond": [{"$gte": [{"$ifNull": ["$portion", -1]}, 0.9]}, 1, 0]}}}}])]
    row = imp[0] if imp else {"shown": 0, "watched": 0, "finished": 0}
    return {"reached": p.get("reached", 0), "shown": row["shown"], "finished": row["finished"],
            "watch_rate": round(row["watched"] / row["shown"], 3) if row["shown"] else 0}


async def ensure_indexes(db) -> None:
    await db.promos.create_index([("state", 1), ("ends_at", 1)])
    await db.promos.create_index([("by", 1), ("created_at", -1)])
    await db.promos.create_index("video_id")
    await db.promos.create_index("payment.reference", sparse=True)
    await db.promo_reach.create_index([("promo_id", 1), ("viewer", 1)], unique=True)
