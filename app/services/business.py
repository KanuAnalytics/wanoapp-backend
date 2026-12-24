"""Business accounts, prices per country and the Business plan ("business" switch, off by default).

How Wano makes money (see the "How Wano makes money" plan): creators and viewers
never pay; businesses do. This file holds the parts every paid thing needs:

- A business account: name, category, country, city. Wano approves each one by
  hand. Only adults with a week-old account and a phone number may apply (the
  same bar as a counted Show me vote), and the categories are the flyer ones:
  betting, loans, crypto and adult simply don't exist.
- Prices per country, set by staff in Admin. A country without prices sells
  nothing, so nothing goes on sale by accident. Each country also has the
  "how to pay" line (Wano's mobile money merchant number) shown on the website.
- The Business plan: 30 days, paid like everything else (phase 1: the business
  pays by mobile money, types the transaction ID, staff confirm it). While it
  runs the business may post more than its first job, and each confirmed plan
  adds its Promote credit (people reached).
- Promote credit: people reached that a business has already paid for (from a
  plan, or reach a finished promotion didn't use). It never expires.

The app is "consumption only" (Apple 3.1.1/3.1.3, Google Play payments): it
shows the account, what runs and the stats, never prices or buy buttons.
Ordering and paying happen on wanoafrica.com/business.
"""

import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from bson import ObjectId
from fastapi import HTTPException

SWITCH = "business"
NAME_MIN, NAME_MAX = 2, 60
CITY_MAX = 60
REF_MIN, REF_MAX = 4, 40
PAY_TO_MAX = 300
PLAN_DAYS = 30
PACKAGES_MAX = 4
ORDERS_OPEN_MAX = 3
CLAIMS_PER_DAY = 10
FAKE_REFS_TO_PAUSE = 2
FREE_JOBS = 1
_REF = re.compile(r"^[A-Za-z0-9.\-_/ ]{%d,%d}$" % (REF_MIN, REF_MAX))
_COUNTRY = re.compile(r"^[A-Z]{2}$")
STATES = ("waiting", "approved", "declined", "paused")


def _now() -> datetime:
    return datetime.utcnow()


def _oid(x, what="Not found") -> ObjectId:
    try:
        return ObjectId(str(x))
    except Exception:
        raise HTTPException(status_code=404, detail=what)


async def on(db) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, SWITCH)


async def require(db):
    from app.services import creator_push
    await creator_push.require(db, SWITCH)


def categories() -> Dict[str, str]:
    from app.services import flyers
    return dict(flyers.CATEGORIES)


def country_of(u: dict) -> Optional[str]:
    c = (u.get("localization") or {}).get("country")
    return c.upper() if isinstance(c, str) and len(c) == 2 else None


def biz(u: Optional[dict]) -> dict:
    b = (u or {}).get("business")
    return b if isinstance(b, dict) else {}


def approved(u: Optional[dict]) -> bool:
    return biz(u).get("state") == "approved"


def plan_active(u: Optional[dict], now: Optional[datetime] = None) -> bool:
    until = biz(u).get("plan_until")
    return isinstance(until, datetime) and until > (now or _now())


def credit(u: Optional[dict]) -> int:
    c = biz(u).get("credit")
    return c if isinstance(c, int) and not isinstance(c, bool) and c > 0 else 0


def label(u: Optional[dict]) -> Optional[dict]:
    """What a profile shows: {"name", "category"} for an approved business."""
    b = biz(u)
    if b.get("state") != "approved":
        return None
    return {"name": b.get("name"), "category": categories().get(b.get("category"), "Other")}


async def _user(db, uid) -> dict:
    u = await db.users.find_one({"_id": _oid(uid)})
    if not u or u.get("is_active") is False or u.get("is_banned") is True or u.get("deleted_at"):
        raise HTTPException(status_code=403, detail="Not allowed")
    return u


def _can_apply(u: dict) -> tuple:
    from app.services import show_me
    if not show_me.adult(u):
        return False, show_me.not_adult_text(u, "a business account")
    if not show_me.counted_voter(u):
        return False, "Business accounts need a phone number on your account and an account at least a week old"
    if not country_of(u):
        return False, "Add your country to your profile first"
    return True, None


# ------------------------------------------------------------------ prices

def _clean_prices(body: dict) -> dict:
    """{"UG": {"currency": "UGX", "pay_to": "...", "promote": [{"people", "price"}], "plan": {"price", "credit"}}}"""
    from app.services import hire
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="Prices must be a list of countries")
    out = {}
    for cc, row in body.items():
        if not isinstance(cc, str) or not _COUNTRY.match(cc) or not isinstance(row, dict):
            raise HTTPException(status_code=422, detail=f"Bad country {cc!r}")
        cur = row.get("currency")
        if cur not in hire.CURRENCIES:
            raise HTTPException(status_code=422, detail=f"{cc}: pick a currency")
        pay_to = row.get("pay_to") or ""
        if not isinstance(pay_to, str) or len(pay_to) > PAY_TO_MAX:
            raise HTTPException(status_code=422, detail=f"{cc}: how to pay is too long")
        packs = row.get("promote") or []
        if not isinstance(packs, list) or len(packs) > PACKAGES_MAX:
            raise HTTPException(status_code=422, detail=f"{cc}: at most {PACKAGES_MAX} Promote packages")
        clean_packs = []
        for p in packs:
            people, price = (p or {}).get("people"), (p or {}).get("price")
            if not all(isinstance(x, int) and not isinstance(x, bool) and 0 < x <= 1_000_000_000 for x in (people, price)):
                raise HTTPException(status_code=422, detail=f"{cc}: each package needs people and a price")
            if people < 100:
                raise HTTPException(status_code=422, detail=f"{cc}: a package reaches at least 100 people")
            clean_packs.append({"people": people, "price": price})
        clean_packs.sort(key=lambda p: p["people"])
        plan = row.get("plan")
        clean_plan = None
        if plan:
            price, cred = plan.get("price"), plan.get("credit", 0)
            if not (isinstance(price, int) and not isinstance(price, bool) and price > 0) or \
                    not (isinstance(cred, int) and not isinstance(cred, bool) and 0 <= cred <= 10_000_000):
                raise HTTPException(status_code=422, detail=f"{cc}: the plan needs a price (and credit 0 or more)")
            clean_plan = {"price": price, "credit": cred}
        out[cc] = {"currency": cur, "pay_to": pay_to.strip(), "promote": clean_packs, "plan": clean_plan}
    return out


async def prices(db) -> dict:
    d = await db.biz_settings.find_one({"_id": "prices"}) or {}
    return d.get("countries") if isinstance(d.get("countries"), dict) else {}


async def set_prices(db, admin: str, body: dict) -> dict:
    clean = _clean_prices(body)
    await db.biz_settings.update_one({"_id": "prices"},
                                     {"$set": {"countries": clean, "by": admin, "at": _now()}}, upsert=True)
    return clean


async def country_prices(db, country: Optional[str]) -> Optional[dict]:
    row = (await prices(db)).get(country or "")
    return row if row and (row.get("promote") or row.get("plan")) and row.get("pay_to") else None


# ------------------------------------------------------------------ the account

async def apply(db, me_id: str, *, name, category, city) -> dict:
    from app.services import comment_guard, safe_mod
    await safe_mod.ensure_can(db, me_id, "open a business account")
    me = await _user(db, me_id)
    ok, why = _can_apply(me)
    if not ok:
        raise HTTPException(status_code=403, detail=why)
    b = biz(me)
    if b.get("state") in ("approved", "paused"):
        raise HTTPException(status_code=409, detail="You already have a business account")
    if b.get("state") == "declined" and isinstance(b.get("retry_at"), datetime) and b["retry_at"] > _now():
        raise HTTPException(status_code=429, detail="You can apply again after " + b["retry_at"].strftime("%d %b %Y"))
    n = (name or "").strip() if isinstance(name, str) else ""
    if not NAME_MIN <= len(n) <= NAME_MAX:
        raise HTTPException(status_code=422, detail="Write your business name")
    blocked = await comment_guard._blocked_words(db)
    n = _plain(n, blocked)
    if category not in categories():
        raise HTTPException(status_code=422, detail="Pick what your business does")
    c = (city or "").strip() if isinstance(city, str) else ""
    if not 2 <= len(c) <= CITY_MAX:
        raise HTTPException(status_code=422, detail="Write the town or city where your business is")
    doc = {**{k: v for k, v in b.items() if k in ("credit", "plan_until", "fake_refs")},
           "state": "waiting", "name": n, "category": category, "city": _plain(c, blocked),
           "country": country_of(me), "applied_at": _now()}
    await db.users.update_one({"_id": me["_id"]}, {"$set": {"business": doc}})
    return await mine(db, me_id)


def _plain(text: str, blocked) -> str:
    from app.services import hire
    t = " ".join(text.split())
    if hire._SCAM.search(t) or hire._PHONE.search(t) or re.search(r"https?://|www\.", t, re.I):
        raise HTTPException(status_code=422, detail="Leave out phone numbers, links and payment words")
    low = t.lower()
    if any(w and w in low.split() for w in (blocked or [])):
        raise HTTPException(status_code=422, detail="Please change the wording")
    return t


def _orders_out(rows: List[dict]) -> List[dict]:
    return [{"id": str(o["_id"]), "kind": o["kind"], "state": o["state"], "price": o.get("price"),
             "currency": o.get("currency"), "reference": o.get("reference"), "created_at": o.get("created_at"),
             "reason": o.get("reason")} for o in rows]


async def mine(db, me_id: str, *, web: bool = False) -> dict:
    """The business screen. web=True adds prices and how to pay (the website only, never the app)."""
    me = await _user(db, me_id)
    b = biz(me)
    can, why = _can_apply(me)
    out = {"state": b.get("state") or "none", "name": b.get("name"), "category": b.get("category"),
           "city": b.get("city"), "country": b.get("country") or country_of(me), "reason": b.get("reason"),
           "retry_at": b.get("retry_at"), "plan_until": b.get("plan_until"), "plan_active": plan_active(me),
           "credit": credit(me), "can_apply": can and b.get("state") in (None, "declined"), "why_not": why,
           "categories": categories()}
    if web:
        row = await country_prices(db, out["country"])
        out["prices"] = row
        out["orders"] = _orders_out([o async for o in db.biz_orders.find({"by": me["_id"]}).sort("created_at", -1).limit(20)])
    return out


# ------------------------------------------------------------------ plan orders

async def order_plan(db, me_id: str) -> dict:
    me = await _user(db, me_id)
    if not approved(me):
        raise HTTPException(status_code=403, detail="Your business account isn't approved yet")
    row = await country_prices(db, biz(me).get("country"))
    if not row or not row.get("plan"):
        raise HTTPException(status_code=409, detail="The Business plan isn't available in your country yet")
    if await db.biz_orders.count_documents({"by": me["_id"], "state": {"$in": ["unpaid", "claimed"]}}) >= ORDERS_OPEN_MAX:
        raise HTTPException(status_code=429, detail="Finish paying your open orders first")
    doc = {"by": me["_id"], "kind": "plan", "state": "unpaid", "price": row["plan"]["price"],
           "currency": row["currency"], "credit": row["plan"]["credit"], "country": biz(me).get("country"),
           "created_at": _now()}
    res = await db.biz_orders.insert_one(doc)
    doc["_id"] = res.inserted_id
    return _orders_out([doc])[0]


def clean_ref(reference) -> str:
    r = " ".join(reference.split()) if isinstance(reference, str) else ""
    if not _REF.match(r):
        raise HTTPException(status_code=422, detail="Type the transaction ID from your payment message")
    return r


async def claim_paid(db, me_id: str, oid: str, reference) -> dict:
    """The business says it paid, with the transaction ID. Nothing starts until staff see the money."""
    from app.services import show_me
    me = await _user(db, me_id)
    ref = clean_ref(reference)
    if not await show_me._take(db, f"bizclaim:{me['_id']}", CLAIMS_PER_DAY, 24):
        raise HTTPException(status_code=429, detail="Too many tries today")
    if await db.biz_orders.find_one({"reference": ref, "_id": {"$ne": _oid(oid)}, "state": {"$ne": "rejected"}}) or \
            await db.promos.find_one({"payment.reference": ref, "payment.state": {"$ne": "rejected"}}):
        raise HTTPException(status_code=409, detail="That transaction ID was already used")
    o = await db.biz_orders.find_one_and_update(
        {"_id": _oid(oid), "by": me["_id"], "state": {"$in": ["unpaid", "claimed"]}},
        {"$set": {"state": "claimed", "reference": ref, "claimed_at": _now()}}, return_document=True)
    if not o:
        raise HTTPException(status_code=404, detail="Order not found")
    return _orders_out([o])[0]


async def admin_confirm_order(db, admin: str, oid: str, ok: bool, reason: str = "") -> dict:
    o = await db.biz_orders.find_one({"_id": _oid(oid)})
    if not o or o.get("state") != "claimed":
        raise HTTPException(status_code=409, detail="Only orders marked paid can be confirmed")
    now = _now()
    if not ok:
        await db.biz_orders.update_one({"_id": o["_id"]}, {"$set": {"state": "rejected", "reason": reason[:200],
                                                                   "decided_by": admin, "decided_at": now}})
        await _fake_ref(db, o["by"])
        return {"ok": True, "state": "rejected"}
    res = await db.biz_orders.update_one({"_id": o["_id"], "state": "claimed"},
                                         {"$set": {"state": "paid", "decided_by": admin, "decided_at": now}})
    if not getattr(res, "modified_count", 1):
        raise HTTPException(status_code=409, detail="Already decided")
    u = await db.users.find_one({"_id": o["by"]}, {"business": 1})
    start = max(biz(u).get("plan_until") or now, now)
    await db.users.update_one({"_id": o["by"]}, {"$set": {"business.plan_until": start + timedelta(days=PLAN_DAYS)},
                                                 "$inc": {"business.credit": int(o.get("credit") or 0)}})
    await notify(db, o["by"], "Your Business plan is on", "Thanks for paying. Your plan runs for 30 days.")
    return {"ok": True, "state": "paid"}


async def _fake_ref(db, uid: ObjectId) -> None:
    """A transaction ID staff couldn't find. Twice, and the business account is paused."""
    u = await db.users.find_one_and_update({"_id": uid}, {"$inc": {"business.fake_refs": 1}}, return_document=True)
    if biz(u).get("fake_refs", 0) >= FAKE_REFS_TO_PAUSE and biz(u).get("state") == "approved":
        await db.users.update_one({"_id": uid}, {"$set": {"business.state": "paused",
                                                         "business.reason": "Payments we couldn't find"}})


async def add_credit(db, uid: ObjectId, people: int) -> None:
    if people > 0:
        await db.users.update_one({"_id": uid}, {"$inc": {"business.credit": int(people)}})


async def take_credit(db, uid: ObjectId, people: int) -> bool:
    res = await db.users.update_one({"_id": uid, "business.credit": {"$gte": people}},
                                    {"$inc": {"business.credit": -people}})
    return bool(getattr(res, "modified_count", 0))


# ------------------------------------------------------------------ jobs (Hire)

async def job_check(db, u: dict) -> tuple:
    """With the switch on, jobs need an approved business; after the first free one, a running plan."""
    if not await on(db):
        return True, None
    if not approved(u):
        return False, "Open a business account on wanoafrica.com/business to post jobs"
    if plan_active(u):
        return True, None
    posted = await db.hire_jobs.count_documents({"by": u["_id"]})
    if posted < FREE_JOBS:
        return True, None
    return False, "Your first job was free. More jobs need the Business plan (wanoafrica.com/business)"


# ------------------------------------------------------------------ admin

async def admin_list(db, state: str = "waiting") -> dict:
    q = {"business.state": state} if state in STATES else {"business": {"$exists": True}}
    rows = [u async for u in db.users.find(q, {"username": 1, "display_name": 1, "business": 1, "created_at": 1,
                                                "phone_number": 1, "followers_count": 1}).sort("business.applied_at", 1).limit(200)]
    out = []
    for u in rows:
        b = biz(u)
        out.append({"user_id": str(u["_id"]), "username": u.get("username"), "display_name": u.get("display_name"),
                    "name": b.get("name"), "category": b.get("category"), "city": b.get("city"),
                    "country": b.get("country"), "state": b.get("state"), "applied_at": b.get("applied_at"),
                    "plan_until": b.get("plan_until"), "credit": credit(u), "fake_refs": b.get("fake_refs", 0),
                    "joined": u.get("created_at"), "has_phone": bool(u.get("phone_number"))})
    orders = [o async for o in db.biz_orders.find({"state": "claimed"}).sort("claimed_at", 1).limit(200)]
    return {"accounts": out, "orders": [{**_orders_out([o])[0], "user_id": str(o["by"]), "country": o.get("country")}
                                        for o in orders]}


async def admin_decide(db, admin: str, uid: str, action: str, reason: str = "") -> dict:
    u = await db.users.find_one({"_id": _oid(uid)}, {"business": 1})
    b = biz(u)
    if not b:
        raise HTTPException(status_code=404, detail="No business account")
    now = _now()
    sets = {"business.decided_by": admin, "business.decided_at": now, "business.reason": (reason or "")[:200]}
    if action == "approve":
        sets["business.state"] = "approved"
        title, body = "Your business account is approved", "You can now promote posts and post jobs from wanoafrica.com/business."
    elif action == "decline":
        sets["business.state"] = "declined"
        sets["business.retry_at"] = now + timedelta(days=30)
        title, body = "Your business account wasn't approved", reason or "You can apply again in 30 days."
    elif action == "pause":
        sets["business.state"] = "paused"
        title, body = "Your business account is paused", reason or "Contact Wano to find out more."
    else:
        raise HTTPException(status_code=422, detail="approve, decline or pause")
    await db.users.update_one({"_id": u["_id"]}, {"$set": sets})
    await notify(db, u["_id"], title, body)
    return {"ok": True, "state": sets["business.state"]}


async def notify(db, uid: ObjectId, title: str, body: str, data: Optional[dict] = None) -> None:
    """In-app notice plus a push, like the Hire messages."""
    try:
        from app.services import hire
        await hire._push_one(db, uid, title, body, data or {"type": "business"})
    except Exception:
        pass


async def ensure_indexes(db) -> None:
    await db.users.create_index("business.state", sparse=True)
    await db.biz_orders.create_index([("by", 1), ("created_at", -1)])
    await db.biz_orders.create_index([("state", 1), ("claimed_at", 1)])
    await db.biz_orders.create_index("reference", sparse=True)
