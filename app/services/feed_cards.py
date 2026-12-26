"""feed_cards (Dec 2026, app 2.3.83): more kinds of full-screen card in the feeds,
made and scheduled on the Admin page, so a new kind of promotion never needs a new
app build.

Challenge cards (challenge_card.py, switch feed_challenge) were the first kind.
This adds, behind its own switch (feed_cards, off by default):
- "tv":      a Wano TV title: its poster, "Watch on Wano TV";
- "note":    an announcement from Wano ("New: Watch without data");
- "sponsor": a paid card, always labelled "Sponsored · <brand>".
They share the challenge cards' place and limits (one place between posts, the same
daily limit, gap and 'Not now'), so turning more kinds on never means more cards.

How often cards show (chance per page, a day, gap, new-viewer wait, where on the
page) is set on the Admin page too (settings(): bounded, defaults = the old ones).

Safety (pressure tested):
- only staff make cards; text is plain and short, images are https on Wano's own
  storage or Cloudflare, buttons only go to places inside Wano (a Wano TV title, a
  challenge, a creator 16+, a fixed list of screens) or to https://wanoafrica.com;
- sponsor cards: never betting, loans, crypto or adult brands; can be limited to
  countries and to known adults (18+); always say "Sponsored";
- a TV card is only served while its title is live, and a 16+/18+ title only to
  known adults (never to someone not signed in);
- a card for a creator stops the moment they're no longer public (banned, deleted,
  under 16);
- at most 30 days, ended early = gone at once, at most MAX_LIVE live at a time;
- apps before 2.3.83 never get these (they don't send `kinds`).
"""

import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from urllib.parse import urlparse

from bson import ObjectId
from fastapi import HTTPException

SWITCH = "feed_cards"
KINDS = ("tv", "note", "sponsor")
SCREENS = ("wano_tv", "discover", "challenges", "trending", "hire", "upload", "no_data", "whats_new", "business")
MAX_DAYS = 30
MAX_LIVE = 10
TITLE_MAX, BODY_MAX, CTA_MAX = 60, 160, 24
IMAGE_HOSTS = ("digitaloceanspaces.com", "videodelivery.net", "cloudflarestream.com", "wanoafrica.com")
LINK_HOSTS = ("wanoafrica.com", "www.wanoafrica.com")
from app.services.blocked_words import PROMO as _BAD  # noqa: E402
_SLUG_USER = re.compile(r"^[A-Za-z0-9_.]{2,40}$")

# The Admin page's "How often" settings: (default, low, high).
SETTINGS = {
    "chance_pct": (33, 0, 60),         # % of feed pages that get a card
    "daily": (3, 0, 8),                # cards on screen per person per day
    "gap_minutes": (3, 1, 120),        # at least this long between two cards
    "new_viewer_hours": (24, 0, 168),  # someone new waits this long before a card on their first page
    "first_pos": (4, 3, 12),           # earliest place on a page (after this many posts)
    "last_pos": (7, 3, 15),
}


def _now() -> datetime:
    return datetime.utcnow()


def _err(msg: str, code: int = 422):
    raise HTTPException(status_code=code, detail=msg)


# ---------------------------------------------------------------- settings

def clean_settings(raw) -> Dict[str, int]:
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for k, (default, lo, hi) in SETTINGS.items():
        v = raw.get(k, default)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            v = default
        out[k] = int(min(hi, max(lo, int(v))))
    if out["last_pos"] < out["first_pos"]:
        out["last_pos"] = out["first_pos"]
    return out


async def settings(db) -> Dict[str, int]:
    doc = await db.config.find_one({"feed_card_settings": {"$type": "object"}}, {"feed_card_settings": 1},
                                   sort=[("_id", -1)]) or {}
    return clean_settings(doc.get("feed_card_settings"))


async def save_settings(db, body: dict) -> Dict[str, int]:
    if not isinstance(body, dict) or any(k not in SETTINGS for k in body):
        _err("Unknown setting")
    for k, v in body.items():
        _, lo, hi = SETTINGS[k]
        if isinstance(v, bool) or not isinstance(v, int) or not (lo <= v <= hi):
            _err(f"{k}: a whole number from {lo} to {hi}")
    merged = clean_settings({**(await settings(db)), **body})
    d = await db.config.find_one({}, {"_id": 1}, sort=[("_id", -1)])
    if d:
        await db.config.update_one({"_id": d["_id"]}, {"$set": {"feed_card_settings": merged}})
    else:
        await db.config.insert_one({"feed_card_settings": merged})
    return merged


# ---------------------------------------------------------------- making a card

def _text(v, n: int, what: str, required: bool = True) -> str:
    from app.services.messages import clean_text
    t = " ".join(clean_text(v).split()) if isinstance(v, str) else ""
    if required and len(t) < 2:
        _err(f"{what}: 2 to {n} characters")
    if len(t) > n:
        _err(f"{what}: at most {n} characters")
    return t


def _image(v) -> Optional[str]:
    if v in (None, ""):
        return None
    if not isinstance(v, str) or len(v) > 1024 or any(c in v for c in " \n\"'<>"):
        _err("Picture: an https link")
    u = urlparse(v)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not any(host == h or host.endswith("." + h) for h in IMAGE_HOSTS):
        _err("Picture: upload it to Wano first (Wano storage or Cloudflare only)")
    return v


def _date(v, what: str) -> datetime:
    from datetime import timezone
    d = None
    if isinstance(v, datetime):
        d = v
    elif isinstance(v, str) and len(v) <= 40:
        try:
            d = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        except ValueError:
            d = None
    if d is None:
        _err(f"{what}: a date and time")
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


async def _target(db, raw) -> dict:
    """Where the button goes. Only places inside Wano, or wanoafrica.com."""
    from app.services import guest_safe
    if not isinstance(raw, dict):
        _err("Pick where the button goes")
    t = raw.get("type")
    v = raw.get("value")
    v = v.strip() if isinstance(v, str) else ""
    if t == "tv":
        if not ObjectId.is_valid(v) or not await db.tv_titles.find_one({"_id": ObjectId(v), "is_active": True}, {"_id": 1}):
            _err("That Wano TV title isn't live")
        return {"type": "tv", "value": v}
    if t == "challenge":
        if not ObjectId.is_valid(v) or not await db.challenges.find_one(
                {"_id": ObjectId(v), "ends_at": {"$gt": _now()}, "ended_early_by": {"$exists": False}}, {"_id": 1}):
            _err("That challenge isn't live or coming up")
        return {"type": "challenge", "value": v}
    if t == "profile":
        name = v.lstrip("@")
        u = await db.users.find_one({"username": name}, {"username": 1, "date_of_birth": 1, "is_active": 1,
                                                         "is_banned": 1, "deleted_at": 1}) if _SLUG_USER.match(name) else None
        if not u or not guest_safe.public_ok(u):
            _err("That creator can't be promoted (not found, or not a public 16+ account)")
        return {"type": "profile", "value": str(u["_id"]), "username": u["username"]}
    if t == "screen":
        if v not in SCREENS:
            _err("Pick one of the screens in the list")
        return {"type": "screen", "value": v}
    if t == "link":
        u = urlparse(v)
        if u.scheme != "https" or (u.hostname or "").lower() not in LINK_HOSTS or len(v) > 300:
            _err("Links can only go to https://wanoafrica.com")
        return {"type": "link", "value": v}
    _err("Pick where the button goes")


def _countries(raw) -> List[str]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or len(raw) > 20:
        _err("Countries: up to 20 two-letter codes")
    out = []
    for c in raw:
        if not isinstance(c, str) or not re.fullmatch(r"[A-Za-z]{2}", c.strip()):
            _err("Countries are two-letter codes, like UG")
        out.append(c.strip().upper())
    return sorted(set(out))


async def make(db, body: dict, admin: str, card_id: Optional[str] = None) -> dict:
    """Create (or, with card_id, replace) a card from the Admin page."""
    if not isinstance(body, dict):
        _err("Bad card")
    kind = body.get("kind")
    if kind not in KINDS:
        _err("Kind: tv, note or sponsor")
    target = await _target(db, body.get("target"))
    if kind == "tv" and target["type"] != "tv":
        _err("A Wano TV card's button opens its title")
    title = _text(body.get("title"), TITLE_MAX, "Title")
    text = _text(body.get("body"), BODY_MAX, "Words", required=False)
    cta = _text(body.get("cta"), CTA_MAX, "Button")
    image = _image(body.get("image"))
    if kind == "tv" and not image:
        # No picture given: the title's own poster, when it's on Wano's storage.
        t = await db.tv_titles.find_one({"_id": ObjectId(target["value"])}, {"poster": 1, "backdrop": 1}) or {}
        try:
            image = _image(t.get("poster") or t.get("backdrop") or None)
        except HTTPException:
            image = None
    starts, ends = _date(body.get("starts_at"), "Starts"), _date(body.get("ends_at"), "Ends")
    if ends <= starts:
        _err("It has to end after it starts")
    if ends - starts > timedelta(days=MAX_DAYS):
        _err(f"At most {MAX_DAYS} days")
    if ends <= _now():
        _err("That end time has already passed")
    sponsor = None
    if kind == "sponsor":
        sp = body.get("sponsor") if isinstance(body.get("sponsor"), dict) else {}
        name = _text(sp.get("name"), 40, "Sponsor's name")
        sponsor = {"name": name}
    if _BAD.search(" ".join([title, text, cta, (sponsor or {}).get("name", ""), target.get("value", "")])):
        _err("Wano doesn't run cards for betting, loans, crypto or adult brands")
    doc = {"kind": kind, "title": title, "body": text, "cta": cta, "image": image, "target": target,
           "starts_at": starts, "ends_at": ends, "countries": _countries(body.get("countries")),
           "adults_only": body.get("adults_only") is True, "sponsor": sponsor, "updated_by": admin, "updated_at": _now()}
    if card_id:
        if not ObjectId.is_valid(card_id):
            _err("Card not found", 404)
        r = await db.feed_cards.update_one({"_id": ObjectId(card_id), "ended_early_by": {"$exists": False}}, {"$set": doc})
        if not r.matched_count:
            _err("Card not found (or already ended)", 404)
        doc = await db.feed_cards.find_one({"_id": ObjectId(card_id)})      # with its numbers
    else:
        live = await db.feed_cards.count_documents({"ends_at": {"$gt": _now()}, "ended_early_by": {"$exists": False}})
        if live >= MAX_LIVE:
            _err(f"At most {MAX_LIVE} cards running or scheduled at once: end one first", 409)
        doc.update({"created_by": admin, "created_at": _now(), "stats": {"served": 0, "seen": 0, "tap": 0}})
        doc["_id"] = (await db.feed_cards.insert_one(doc)).inserted_id
    return admin_out(doc)


async def end(db, card_id: str, admin: str) -> dict:
    if not ObjectId.is_valid(card_id):
        _err("Card not found", 404)
    r = await db.feed_cards.find_one_and_update({"_id": ObjectId(card_id), "ended_early_by": {"$exists": False}},
                                                {"$set": {"ended_early_by": admin, "ended_early_at": _now()}})
    if not r:
        _err("Card not found (or already ended)", 404)
    return {"ok": True}


def admin_out(d: dict) -> dict:
    now = _now()
    state = "ended" if d.get("ended_early_by") or d["ends_at"] <= now else ("live" if d["starts_at"] <= now else "upcoming")
    st = d.get("stats") or {}
    return {"id": str(d["_id"]), "kind": d["kind"], "title": d["title"], "body": d.get("body") or "", "cta": d["cta"],
            "image": d.get("image"), "target": d["target"], "starts_at": d["starts_at"], "ends_at": d["ends_at"],
            "countries": d.get("countries") or [], "adults_only": bool(d.get("adults_only")), "sponsor": d.get("sponsor"),
            "state": state, "stats": {"served": int(st.get("served") or 0), "seen": int(st.get("seen") or 0),
                                      "tap": int(st.get("tap") or 0)}}


async def options(db) -> dict:
    """What the Admin page offers in its pickers: live Wano TV titles, live and coming challenges."""
    titles = [{"id": str(t["_id"]), "title": t.get("title") or "", "age_rating": t.get("age_rating") or ""}
              async for t in db.tv_titles.find({"is_active": True}, {"title": 1, "age_rating": 1}).sort("title", 1).limit(300)]
    chs = [{"id": str(c["_id"]), "hashtag": c.get("hashtag") or "", "title": c.get("title") or ""}
           async for c in db.challenges.find({"ends_at": {"$gt": _now()}, "ended_early_by": {"$exists": False}},
                                             {"hashtag": 1, "title": 1}).sort("starts_at", 1).limit(50)]
    return {"titles": titles, "challenges": chs}


async def list_all(db) -> List[dict]:
    docs = await db.feed_cards.find({}).sort("starts_at", -1).limit(100).to_list(100)
    return [admin_out(d) for d in docs]


# ---------------------------------------------------------------- serving

async def live(db, viewer: Optional[dict], now: datetime) -> List[dict]:
    """Cards this viewer may get right now (before 'Not now' and limits)."""
    from app.services import flyers, guest_safe, tv_more
    docs = await db.feed_cards.find({"starts_at": {"$lte": now}, "ends_at": {"$gt": now},
                                     "ended_early_by": {"$exists": False}}).limit(MAX_LIVE * 3).to_list(MAX_LIVE * 3)
    if not docs:
        return []
    adult = bool(viewer) and flyers.known_adult(viewer)
    country = ((viewer or {}).get("localization") or {}).get("country")
    country = country.upper() if isinstance(country, str) else None
    out = []
    for d in docs:
        if d.get("adults_only") and not adult:
            continue
        if d.get("countries") and country not in d["countries"]:
            continue
        t = d.get("target") or {}
        if t.get("type") == "tv":
            title = await db.tv_titles.find_one({"_id": ObjectId(t["value"]), "is_active": True}, {"age_rating": 1}) \
                if ObjectId.is_valid(t.get("value", "")) else None
            if not title:
                continue                              # title hidden since: the card goes too
            if tv_more.min_age(title.get("age_rating")) >= 16 and not adult:
                continue                              # 16+ / 18+ films only to known adults
        elif t.get("type") == "profile":
            u = await db.users.find_one({"_id": ObjectId(t["value"])}, {"date_of_birth": 1, "is_active": 1, "is_banned": 1,
                                                                       "deleted_at": 1}) if ObjectId.is_valid(t.get("value", "")) else None
            if not guest_safe.public_ok(u):
                continue
        elif t.get("type") == "challenge":
            if not ObjectId.is_valid(t.get("value", "")) or not await db.challenges.find_one(
                    {"_id": ObjectId(t["value"]), "ends_at": {"$gt": now}, "ended_early_by": {"$exists": False}}, {"_id": 1}):
                continue
        out.append(d)
    return out


def public(d: dict, now: datetime) -> dict:
    t = d.get("target") or {}
    target = {"type": t.get("type"), "value": t.get("value")}
    if t.get("type") == "profile":
        target["username"] = t.get("username")
    out = {"id": str(d["_id"]), "kind": d["kind"], "title": d["title"], "body": d.get("body") or "", "cta": d["cta"],
           "image": d.get("image"), "target": target, "days_left": max(0, (d["ends_at"] - now).days)}
    if d["kind"] == "sponsor":
        out["sponsor"] = {"name": (d.get("sponsor") or {}).get("name") or ""}
    return out


async def count(db, card_id: str, what: str) -> None:
    if what in ("served", "seen", "tap") and ObjectId.is_valid(str(card_id)):
        await db.feed_cards.update_one({"_id": ObjectId(str(card_id))}, {"$inc": {f"stats.{what}": 1}})


async def tapped(db, card_id: str, key: Optional[str]) -> None:
    """The button was tapped: counted once per person (or phone)."""
    if not key or not ObjectId.is_valid(card_id):
        return
    try:
        await db.feed_card_taps.insert_one({"_id": f"{card_id}:{key}", "card_id": ObjectId(card_id), "at": _now()})
        await count(db, card_id, "tap")
    except Exception:
        pass
