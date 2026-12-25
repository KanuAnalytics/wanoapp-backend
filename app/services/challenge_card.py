"""feed_challenge (Dec 2026, app 2.3.83): a live challenge pops up in the feeds.

The app asks GET /challenges/feed-card when it loads a page of For You or New
(or opens Trending); this decides whether a card shows, and which one. Light on
purpose, so it never feels like an ad break:
- about 1 in 3 pages (CHANCE), never in the first 4 posts of a page (the app is
  told where: `position`), at most DAILY cards a day per person (or per phone
  for people not signed in), and never two within GAP of each other;
- someone new (first seen under a day ago) never gets one on their first page;
- "Not now" hides that challenge for HIDE_DAYS; once they've posted to it, it's
  never shown to them again;
- only live challenges, never one ended early, never a sponsored one outside its
  countries (or an adults-only one to anyone not known to be an adult).
Only a card that was actually on screen counts towards the day's limit
(POST /challenges/{id}/card-seen), so a page loaded but never scrolled to doesn't
use one up. Everything is per viewer, so nobody can push a card on someone else."""

import random
import re
from datetime import datetime, timedelta
from typing import Optional

from bson import ObjectId

SWITCH = "feed_challenge"
TABS = ("for_you", "new", "trending")
CHANCE = 1 / 3
DAILY = 3
GAP = timedelta(minutes=3)
HIDE_DAYS = 3
NEW_VIEWER = timedelta(days=1)
FEW = 5                      # under this many joined, the card says "Be one of the first" instead of a small number
FIRST_POS, LAST_POS = 4, 7   # the card goes after the 5th to 8th post of the page


def viewer_key(current_user: Optional[str], device_id: Optional[str]) -> Optional[str]:
    if current_user:
        return f"u:{current_user}"
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", device_id or "")[:64]
    return f"d:{cleaned}" if len(cleaned) >= 8 else None


def _today(now: datetime) -> str:
    return now.strftime("%Y-%m-%d")


async def _state(db, key: str, now: datetime) -> dict:
    doc = await db.challenge_cards.find_one({"_id": key}) or {}
    if doc.get("day") != _today(now):
        doc["shown"] = 0
    return doc


async def _joined(db, user_id: str, ch: dict) -> bool:
    if not ObjectId.is_valid(user_id):
        return False
    return bool(await db.videos.find_one(
        {"creator_id": ObjectId(user_id), "hashtags": {"$regex": f"^#?{re.escape(ch['hashtag'])}$", "$options": "i"},
         "created_at": {"$gte": ch["starts_at"]}}, {"_id": 1}))


def _days_left(ch: dict, now: datetime) -> int:
    return max(0, (ch["ends_at"] - now).days)


async def pick(db, *, key: Optional[str], current_user: Optional[str], tab: str, page: int,
               rng: Optional[random.Random] = None) -> Optional[dict]:
    """The card for this page, or None."""
    from app.services import challenges as svc, creator_push
    rng = rng or random
    now = svc._naive(svc._utcnow())
    if not key or tab not in TABS:
        return None
    st = await _state(db, key, now)
    first_seen = st.get("first_seen")
    if not isinstance(first_seen, datetime):
        # Remember when we first saw this viewer; they get nothing on this first page.
        await db.challenge_cards.update_one({"_id": key}, {"$setOnInsert": {"first_seen": now}}, upsert=True)
        first_seen = now
    if page <= 1 and now - first_seen < NEW_VIEWER:
        return None
    if st.get("shown", 0) >= DAILY:
        return None
    last = st.get("last_shown")
    if isinstance(last, datetime) and now - last < GAP:
        return None
    if rng.random() >= CHANCE:
        return None

    docs = await db.challenges.find({"starts_at": {"$lte": now}, "ends_at": {"$gt": now},
                                     "ended_early_by": {"$exists": False}}).to_list(50)
    if not docs:
        return None
    viewer = None
    if current_user and ObjectId.is_valid(current_user):
        viewer = await db.users.find_one({"_id": ObjectId(current_user)}, {"localization": 1, "date_of_birth": 1})
    sponsored = await creator_push.on(db, svc.SPONSOR_SWITCH)
    hidden = {k: v for k, v in (st.get("hidden") or {}).items() if isinstance(v, datetime) and v > now}
    cands = []
    for ch in docs:
        if str(ch["_id"]) in hidden:
            continue
        # A sponsored challenge never pops up outside its countries, whatever the sponsor switch says.
        if isinstance(ch.get("sponsor"), dict) and not svc.sponsor_visible(ch, viewer):
            continue
        if current_user and await _joined(db, current_user, ch):
            continue
        cands.append(ch)
    if not cands:
        return None
    # Ending soonest first, with some chance for the others.
    cands.sort(key=lambda c: c["ends_at"])
    ch = cands[0] if len(cands) == 1 or rng.random() < 0.6 else rng.choice(cands[1:])

    out = svc.public(ch, now)
    if sponsored:
        out = svc.with_sponsor(out, ch)
    info = await svc.live_info(db, ch)
    joined = info.get("joined") or 0
    out.update({"faces": info.get("faces") or [], "preview": info.get("preview"),
                "joined": joined if joined >= FEW else None, "few": joined < FEW,
                "days_left": _days_left(ch, now)})
    return {"card": out, "position": rng.randint(FIRST_POS, LAST_POS), "tab": tab}


async def seen(db, key: Optional[str], challenge_id: str) -> int:
    """A card was on screen: counts towards today's limit. Returns how many today."""
    from app.services import challenges as svc
    if not key:
        return 0
    now = svc._naive(svc._utcnow())
    st = await _state(db, key, now)
    shown = min(int(st.get("shown") or 0) + 1, 1000)
    await db.challenge_cards.update_one(
        {"_id": key}, {"$set": {"day": _today(now), "shown": shown, "last_shown": now},
                       "$setOnInsert": {"first_seen": now}}, upsert=True)
    return shown


async def dismiss(db, key: Optional[str], challenge_id: str) -> None:
    """ "Not now": that challenge stays away for HIDE_DAYS. Old entries are dropped."""
    from app.services import challenges as svc
    if not key:
        return
    now = svc._naive(svc._utcnow())
    st = await db.challenge_cards.find_one({"_id": key}, {"hidden": 1}) or {}
    hidden = {k: v for k, v in (st.get("hidden") or {}).items() if isinstance(v, datetime) and v > now}
    hidden[challenge_id] = now + timedelta(days=HIDE_DAYS)
    # Keep it small: only the latest 20.
    hidden = dict(sorted(hidden.items(), key=lambda kv: kv[1])[-20:])
    await db.challenge_cards.update_one({"_id": key}, {"$set": {"hidden": hidden},
                                                       "$setOnInsert": {"first_seen": now}}, upsert=True)
