"""order_button (Dec 2026, app 2.3.83): "Order on WhatsApp" on a business's videos.

An approved business (business.py) adds an Order button to one of its own video
posts: what it sells and the price ("Kitenge dress · UGX 50,000"). Viewers tap
Order and WhatsApp opens with the message ready ("Hi, I saw your Kitenge dress on
Wano…"), to the phone number on the business's Wano account. Wano never touches
the money: the business and the buyer deal on WhatsApp (physical goods and
services, never digital goods, so no app-store payment rules apply).

Safety and fairness (pressure tested):
- only approved businesses; a paused or declined business loses every button at once;
- the number is the account's own phone number (the one checked when the business
  applied) with its country code, never typed in a caption, and it is only handed
  out when a signed-in person taps Order (POST /videos/{id}/order), at most
  ORDER_TAPS_PER_DAY per person, never shown in the feed or on any public page
  (signed-in only, so nobody can farm business numbers by faking phone ids);
- items and prices are checked: no loans, betting, crypto, "fees", links or phone
  numbers in the item; the price must be a plain amount in the country's currency;
- at most PAGE_CAP Order buttons on a page of the feeds, so the feed never turns
  into an ad wall (the posts themselves still show, just without the button);
- each tap is counted for the business (taps per post).
"""

import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from urllib.parse import quote

from bson import ObjectId
from fastapi import HTTPException

SWITCH = "order_button"
ITEM_MAX = 60
PRICE_MAX = 1_000_000_000
PAGE_CAP = 2
ORDER_TAPS_PER_DAY = 20
CURRENCY = {"UG": "UGX", "KE": "KES", "TZ": "TZS", "RW": "RWF", "BI": "BIF", "NG": "NGN", "GH": "GHS",
            "CD": "CDF", "ZA": "ZAR", "ET": "ETB", "ZM": "ZMW", "MW": "MWK", "SN": "XOF", "CI": "XOF",
            "BJ": "XOF", "TG": "XOF", "ML": "XOF", "BF": "XOF", "NE": "XOF", "CM": "XAF", "GA": "XAF",
            "CG": "XAF", "SS": "SSP", "SO": "SOS", "US": "USD", "GB": "GBP", "CA": "CAD", "BR": "BRL"}
_BLOCKED = re.compile(r"\b(?:loans?|betting|bets?|casino|odds|crypto|bitcoin|usdt|forex|invest(?:ment)?|"
                      r"fees?|deposit|registration|airtime|sex|escort|xxx|adult)\b", re.I)
_LINK = re.compile(r"(?:https?://|www\.|\.[a-z]{2,4}/|@|[a-z0-9-]+\.(?:com|net|org|co|ug|ke|tz|rw|ng|gh|za|cd|io|me|"
                   r"shop|store|online|site|link|ly|app|biz|info)\b)", re.I)
_DIGITS = re.compile(r"\d[\d\s\-]{6,}\d")


def _now() -> datetime:
    return datetime.utcnow()


async def on(db) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, SWITCH)


def currency_for(country: Optional[str]) -> Optional[str]:
    return CURRENCY.get((country or "").upper())


def price_text(price: int, currency: str) -> str:
    return f"{currency} {price:,}"


def clean_item(item) -> str:
    t = " ".join(str(item or "").split())
    if not (2 <= len(t) <= ITEM_MAX):
        raise HTTPException(422, f"Say what you sell in 2 to {ITEM_MAX} characters")
    from app.services import blocked_words
    if _BLOCKED.search(t) or blocked_words.blocked(t) or _LINK.search(t) or _DIGITS.search(t):
        raise HTTPException(422, "Just the item's name, no links, numbers or money words")
    return t


def phone_digits(u: dict) -> Optional[str]:
    """The account's phone as WhatsApp needs it: with the country code. A local
    "0772 123 456" in Uganda becomes 256772123456; a number that can't be made
    international is no number (wa.me would open the wrong person)."""
    from app.services import momo
    p = u.get("phone_number")
    if not isinstance(p, str) or not p.strip():
        return None
    country = ((u.get("localization") or {}).get("country") or "").upper()
    d = re.sub(r"\D", "", p)
    if country in momo.DIAL:
        n = momo.normalize_number(country, p)
        if n:
            return n
    if p.strip().startswith("+") and 10 <= len(d) <= 15:
        return d
    return None


async def _owner_business(db, video_id: str, me_id: str):
    from app.services import business
    if not ObjectId.is_valid(video_id) or not ObjectId.is_valid(me_id):
        raise HTTPException(404, "Post not found")
    v = await db.videos.find_one({"_id": ObjectId(video_id)}, {"creator_id": 1, "media_type": 1, "is_active": 1})
    if not v or str(v.get("creator_id")) != me_id or v.get("is_active") is False:
        raise HTTPException(404, "Post not found")
    u = await db.users.find_one({"_id": ObjectId(me_id)}, {"business": 1, "localization": 1, "phone_number": 1})
    if not business.approved(u):
        raise HTTPException(403, "Only approved business accounts can add an Order button")
    if not phone_digits(u or {}):
        raise HTTPException(400, "Add a phone number to your account first: orders go to it on WhatsApp")
    return v, u


async def set_button(db, video_id: str, me_id: str, item, price) -> dict:
    from app.services import business
    _, u = await _owner_business(db, video_id, me_id)
    cur = currency_for(business.country_of(u))
    if not cur:
        raise HTTPException(400, "Order buttons aren't available in your country yet")
    if not isinstance(price, int) or isinstance(price, bool) or not (0 < price <= PRICE_MAX):
        raise HTTPException(422, "Price must be a whole amount, more than 0")
    order = {"item": clean_item(item), "price": price, "currency": cur, "at": _now()}
    await db.videos.update_one({"_id": ObjectId(video_id)}, {"$set": {"order": order}})
    return out(order)


async def remove_button(db, video_id: str, me_id: str) -> dict:
    if not ObjectId.is_valid(video_id):
        raise HTTPException(404, "Post not found")
    r = await db.videos.update_one({"_id": ObjectId(video_id), "creator_id": ObjectId(me_id)}, {"$unset": {"order": 1}})
    if not r.matched_count:
        raise HTTPException(404, "Post not found")
    return {"order": None}


def out(order: Optional[dict]) -> Optional[dict]:
    if not isinstance(order, dict) or not order.get("item"):
        return None
    return {"item": order["item"], "price": order.get("price"), "currency": order.get("currency"),
            "label": price_text(int(order.get("price") or 0), order.get("currency") or "")}


async def for_page(db, docs: Dict[str, dict]) -> Dict[str, dict]:
    """The Order buttons to show on a page: approved, live businesses only, at most PAGE_CAP."""
    from app.services import business
    with_order = {vid: d for vid, d in docs.items() if isinstance(d.get("order"), dict)}
    if not with_order:
        return {}
    creators = {d.get("creator_id") for d in with_order.values()}
    ok = {u["_id"] async for u in db.users.find({"_id": {"$in": list(creators)}, "is_active": {"$ne": False}},
                                                {"business": 1, "phone_number": 1, "localization": 1})
          if business.approved(u) and phone_digits(u)}
    shown, per_creator = {}, set()
    for vid, d in with_order.items():
        if len(shown) >= PAGE_CAP:
            break
        if d.get("creator_id") in ok and d.get("creator_id") not in per_creator:
            o = out(d["order"])
            if o:
                shown[vid] = o
                per_creator.add(d.get("creator_id"))
    return shown


async def tap(db, video_id: str, viewer: str) -> dict:
    """Someone tapped Order: the WhatsApp link (with the number), counted."""
    from app.services import business
    if not ObjectId.is_valid(video_id):
        raise HTTPException(404, "Post not found")
    v = await db.videos.find_one({"_id": ObjectId(video_id), "is_active": {"$ne": False}, "privacy": "public",
                                  "moderation.state": {"$nin": ["held", "removed"]}},
                                 {"creator_id": 1, "order": 1})
    if not v or not isinstance(v.get("order"), dict):
        raise HTTPException(404, "This post has no Order button")
    u = await db.users.find_one({"_id": v["creator_id"], "is_active": {"$ne": False}},
                                {"business": 1, "phone_number": 1, "blocked_users": 1, "localization": 1})
    digits = phone_digits(u or {})
    if not business.approved(u) or not digits:
        raise HTTPException(404, "This post has no Order button")
    if ObjectId.is_valid(viewer) and ObjectId(viewer) in ((u or {}).get("blocked_users") or []):
        raise HTTPException(404, "This post has no Order button")
    day = _now().strftime("%Y-%m-%d")
    key = f"{viewer}:{day}"
    r = await db.order_taps_daily.find_one_and_update({"_id": key}, {"$inc": {"n": 1}, "$setOnInsert": {"at": _now()}},
                                                     upsert=True, return_document=True)
    n = (r or {}).get("n") or 1
    if n > ORDER_TAPS_PER_DAY:
        raise HTTPException(429, "That's a lot of orders today. Try again tomorrow")
    await db.videos.update_one({"_id": v["_id"]}, {"$inc": {"order_taps": 1}})
    o = v["order"]
    text = f"Hi, I saw your {o['item']} ({price_text(int(o.get('price') or 0), o.get('currency') or '')}) on Wano. Is it available?"
    return {"url": f"https://wa.me/{digits}?text={quote(text)}"}
