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
use one up. Everything is per viewer, so nobody can push a card on someone else.

After the first pressure test (Dec 2026):
- the card only ever plays the video Wano picked (the example): never a top entry,
  so a troll who games their way up can't reach millions of feeds before moderation;
- "the right moment": the app sends the page's post ids and the card goes right
  after a post that matches the challenge (its hashtag words, the example's
  hashtags and categories, or themes set on the Admin page);
- one tap to join with the challenge's song (`sound`, from the Admin page);
- country battle: entries per country (accounts a week old or more, by the
  country on the account, not where the phone is), the viewer's own country;
- "You're in": the viewer's own entry and rank (`mine`), and in the challenge's
  own swipe feed every fresh entry (under FIRST_AUDIENCE views) gets slots
  between the leaders, so a newcomer is seen, not buried under 50K-view entries;
- a funnel for staff: cards served, seen, Join tapped, and of those, posted."""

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
PREVIEW_GAP = timedelta(seconds=45)   # testers, while the switch is testers-only
HIDE_DAYS = 3
NEW_VIEWER = timedelta(days=1)
FEW = 5                      # under this many joined, the card says "Be one of the first" instead of a small number
FIRST_POS, LAST_POS = 4, 7   # the card goes after the 5th to 8th post of the page
COUNTRY_MIN_AGE = timedelta(days=7)
FIRST_AUDIENCE = 100          # an entry under this many views is "fresh"
FRESH_HOURS = 48
FRESH_EVERY = 3               # one fresh entry after every 3 leaders
INFO_SECONDS = 300
_cache: dict = {}
STOP = {"my", "the", "your", "our", "and", "for", "with", "from", "wano", "challenge", "show", "day", "best"}


def clear_cache():
    _cache.clear()


def _words(tag: str) -> set:
    """MyCultureDance -> {"culture", "dance"}; food_from_home -> {"food", "home"}."""
    parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", tag.replace("_", " "))
    return {w.lower() for w in parts if len(w) > 3 and w.lower() not in STOP}


async def themes(db, ch: dict) -> set:
    look = ch.get("look") or {}
    out = {t.lower().lstrip("#") for t in (look.get("themes") or []) if isinstance(t, str) and 2 <= len(t) <= 40}
    out |= _words(ch["hashtag"])
    ex = look.get("example_video")
    if isinstance(ex, str) and ObjectId.is_valid(ex):
        v = await db.videos.find_one({"_id": ObjectId(ex)}, {"hashtags": 1, "categories": 1})
        for t in (v or {}).get("hashtags") or []:
            if isinstance(t, str) and t.lstrip("#").lower() != ch["hashtag"].lower():
                out.add(t.lstrip("#").lower())
        for c in (v or {}).get("categories") or []:
            if isinstance(c, str):
                out.add(c.lower())
    out.discard(ch["hashtag"].lower())
    return {t for t in out if t and t not in STOP}


def _matches(v: dict, words: set) -> bool:
    tags = {t.lstrip("#").lower() for t in (v.get("hashtags") or []) if isinstance(t, str)}
    cats = {c.lower() for c in (v.get("categories") or []) if isinstance(c, str)}
    if (tags | cats) & words:
        return True
    text = f"{v.get('title') or ''} {v.get('description') or ''}".lower()
    return any(re.search(rf"\b{re.escape(w)}", text) for w in words if len(w) > 3)


async def match_after(db, ch: dict, ids: list) -> Optional[str]:
    """The first post (5th or later on the page) that fits the challenge."""
    words = await themes(db, ch)
    page = [i for i in ids[:40] if isinstance(i, str) and ObjectId.is_valid(i)]
    if not words or len(page) <= FIRST_POS:
        return None
    docs = {str(d["_id"]): d async for d in db.videos.find(
        {"_id": {"$in": [ObjectId(i) for i in page]}}, {"hashtags": 1, "categories": 1, "title": 1, "description": 1})}
    for i in page[FIRST_POS:]:
        d = docs.get(i)
        if d and _matches(d, words):
            return i
    return None


async def countries(db, ch: dict) -> list:
    """Entries per country, most first: [{"code", "name", "count"}]. Accounts a
    week old or more only, by the country on the account. Cached a few minutes."""
    import time as _t
    from app.services import challenges as svc
    from app.services.feed_extras import COUNTRY_NAMES
    key = ("countries", str(ch["_id"]))
    hit = _cache.get(key)
    if hit and _t.monotonic() - hit[0] < INFO_SECONDS:
        return hit[1]
    rows = await svc._rows(db, ch)
    ids = [ObjectId(r["user"]["id"]) for r in rows if ObjectId.is_valid(r["user"].get("id", ""))]
    cutoff = datetime.utcnow() - COUNTRY_MIN_AGE
    counts: dict = {}
    async for u in db.users.find({"_id": {"$in": ids}}, {"localization": 1, "created_at": 1}):
        made = u.get("created_at")
        if isinstance(made, datetime) and svc._naive(made) > cutoff:
            continue
        c = ((u.get("localization") or {}).get("country") or "")
        if isinstance(c, str) and len(c) == 2 and c.upper() in COUNTRY_NAMES:
            counts[c.upper()] = counts.get(c.upper(), 0) + 1
    out = [{"code": k, "name": COUNTRY_NAMES[k], "count": n} for k, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    _cache[key] = (_t.monotonic(), out)
    return out


def battle(all_countries: list, viewer_country: Optional[str]) -> Optional[dict]:
    """The top 3, plus the viewer's own country (even with 0 so far). None until 2 countries have entries."""
    if len(all_countries) < 2:
        return None
    top = all_countries[:3]
    mine = None
    vc = (viewer_country or "").upper()
    from app.services.feed_extras import COUNTRY_NAMES
    if vc in COUNTRY_NAMES:
        found = next(((i, c) for i, c in enumerate(all_countries, 1) if c["code"] == vc), None)
        mine = {**found[1], "rank": found[0]} if found else {"code": vc, "name": COUNTRY_NAMES[vc], "count": 0, "rank": None}
    return {"top": top, "mine": mine}


async def sound_of(db, ch: dict) -> Optional[dict]:
    """The challenge's song (Admin page), only if it's still in Wano's music."""
    from app.services import songs
    sid = (ch.get("look") or {}).get("sound_id")
    if not isinstance(sid, str) or not sid:
        return None
    doc = await songs.find_song(sid)
    if not doc or not doc.get("uri"):
        return None
    out = songs.song_out(doc)
    if not (isinstance(out.get("uri"), str) and out["uri"].startswith("https://")):
        return None
    return {k: out.get(k) for k in ("id", "title", "artist", "uri", "duration_sec", "hook_sec", "cover_url")}


async def my_entry(db, ch: dict, rows: list, user_id: Optional[str]) -> Optional[dict]:
    """The viewer's own entry: their rank, or "counting" while it's processing."""
    if not user_id or not ObjectId.is_valid(str(user_id)):
        return None
    row = next((r for r in rows if r["user"]["id"] == str(user_id)), None)
    if row:
        return {"rank": row["rank"], "video_id": row["video_id"], "counting": False, "of": len(rows)}
    v = await db.videos.find_one(
        {"creator_id": ObjectId(user_id), "is_active": {"$ne": False},
         "hashtags": {"$regex": f"^#?{re.escape(ch['hashtag'])}$", "$options": "i"},
         "created_at": {"$gte": ch["starts_at"], "$lt": ch["ends_at"]}}, {"_id": 1}, sort=[("created_at", -1)])
    return {"rank": None, "video_id": str(v["_id"]), "counting": True, "of": len(rows)} if v else None


async def fair_order(db, ids: list) -> list:
    """Board order with a fresh entry (newer than FRESH_HOURS, under FIRST_AUDIENCE
    views) after every FRESH_EVERY leaders, newest fresh first. Nobody is dropped."""
    from app.services import challenges as svc
    if len(ids) <= FRESH_EVERY:
        return ids
    views = await svc.views_of(db, [str(i) for i in ids])
    since = datetime.utcnow() - timedelta(hours=FRESH_HOURS)
    fresh = [i for i in ids if views.get(str(i), 0) < FIRST_AUDIENCE and i.generation_time.replace(tzinfo=None) >= since]
    if not fresh:
        return ids
    fresh.sort(key=lambda i: i.generation_time, reverse=True)
    fresh_set = set(fresh)
    leaders = [i for i in ids if i not in fresh_set]
    out = []
    while leaders or fresh:
        out.extend(leaders[:FRESH_EVERY])
        leaders = leaders[FRESH_EVERY:]
        if fresh:
            out.append(fresh.pop(0))
        if not leaders:
            out.extend(fresh)
            fresh = []
    return out


async def count(db, challenge_id, what: str) -> None:
    if what in ("served", "seen", "join") and ObjectId.is_valid(str(challenge_id)):
        await db.challenges.update_one({"_id": ObjectId(str(challenge_id))}, {"$inc": {f"card_stats.{what}": 1}})


async def joined_from_card(db, challenge_id: str, user_id: Optional[str]) -> None:
    """Join tapped on a card by a signed-in person: counted once per person."""
    if not user_id or not ObjectId.is_valid(user_id) or not ObjectId.is_valid(challenge_id):
        return
    try:
        await db.challenge_card_joins.insert_one({"_id": f"{challenge_id}:{user_id}", "challenge_id": ObjectId(challenge_id),
                                                  "user_id": ObjectId(user_id), "at": datetime.utcnow()})
        await count(db, challenge_id, "join")
    except Exception:
        pass        # already counted


async def funnel(db, ch: dict) -> dict:
    st = ch.get("card_stats") or {}
    users = [d["user_id"] async for d in db.challenge_card_joins.find({"challenge_id": ch["_id"]}, {"user_id": 1}).limit(20000)]
    posted = 0
    if users:
        posted = len(await db.videos.distinct("creator_id", {
            "creator_id": {"$in": users}, "hashtags": {"$regex": f"^#?{re.escape(ch['hashtag'])}$", "$options": "i"},
            "created_at": {"$gte": ch["starts_at"], "$lt": ch["ends_at"]}}))
    return {"served": int(st.get("served") or 0), "seen": int(st.get("seen") or 0),
            "join_taps": len(users), "join_taps_all": int(st.get("join") or 0), "posted": posted}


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


async def _tester_preview(db, current_user: Optional[str]) -> bool:
    """While feed_challenge is on for testers only, a tester gets the card on most pages
    (no 1-in-3 chance, no daily limit, no first-page rule, even after posting to the
    challenge), so the team can actually see it. 'Not now' still hides it. Once the
    switch is on for everyone, everyone (testers too) gets the light rules."""
    from app.services import features
    if not current_user:
        return False
    try:
        if (await features.current(db)).get(SWITCH) is True:
            return False
        return await features.is_tester(db, current_user)
    except Exception:
        return False


def _days_left(ch: dict, now: datetime) -> int:
    return max(0, (ch["ends_at"] - now).days)


async def pick(db, *, key: Optional[str], current_user: Optional[str], tab: str, page: int,
               ids: Optional[list] = None, rng: Optional[random.Random] = None,
               kinds: Optional[set] = None) -> Optional[dict]:
    """The card for this page, or None. `kinds`: the other card kinds this app can show
    (feed_cards.KINDS); apps before 2.3.83 send none and only ever get challenges."""
    from app.services import challenges as svc, creator_push, feed_cards
    rng = rng or random
    now = svc._naive(svc._utcnow())
    if not key or tab not in TABS:
        return None
    cfg = await feed_cards.settings(db)           # "How often" on the Admin page
    st = await _state(db, key, now)
    tester = await _tester_preview(db, current_user)
    first_seen = st.get("first_seen")
    if not isinstance(first_seen, datetime):
        # Remember when we first saw this viewer; they get nothing on this first page.
        await db.challenge_cards.update_one({"_id": key}, {"$setOnInsert": {"first_seen": now}}, upsert=True)
        first_seen = now
    if not tester:
        if page <= 1 and now - first_seen < timedelta(hours=cfg["new_viewer_hours"]):
            return None
        if st.get("shown", 0) >= cfg["daily"]:
            return None
    last = st.get("last_shown")
    # The gap keeps cards from interrupting scrolling; the strip on Trending interrupts nothing.
    gap = PREVIEW_GAP if tester else timedelta(minutes=cfg["gap_minutes"])
    if tab != "trending" and isinstance(last, datetime) and now - last < gap:
        return None
    if not tester and rng.random() >= cfg["chance_pct"] / 100:
        return None

    viewer = None
    if current_user and ObjectId.is_valid(current_user):
        viewer = await db.users.find_one({"_id": ObjectId(current_user)}, {"localization": 1, "date_of_birth": 1})
    hidden = {k: v for k, v in (st.get("hidden") or {}).items() if isinstance(v, datetime) and v > now}

    docs = await db.challenges.find({"starts_at": {"$lte": now}, "ends_at": {"$gt": now},
                                     "ended_early_by": {"$exists": False}}).to_list(50)
    sponsored = await creator_push.on(db, svc.SPONSOR_SWITCH)
    cands = []
    for ch in docs:
        if str(ch["_id"]) in hidden:
            continue
        # A sponsored challenge never pops up outside its countries, whatever the sponsor switch says.
        if isinstance(ch.get("sponsor"), dict) and not svc.sponsor_visible(ch, viewer):
            continue
        if current_user and not tester and await _joined(db, current_user, ch):
            continue
        cands.append(ch)
    # Other kinds (Wano TV, announcements, sponsors): only for apps that can show them, in the feeds.
    extras = []
    if kinds and tab != "trending" and await creator_push.on(db, feed_cards.SWITCH):
        extras = [d for d in await feed_cards.live(db, viewer, now)
                  if d["kind"] in kinds and str(d["_id"]) not in hidden]
    if not cands and not extras:
        return None
    position = rng.randint(cfg["first_pos"], cfg["last_pos"])

    # The right moment: a challenge that fits a post on this page goes right after it.
    after, ch = None, None
    if ids and tab != "trending":
        for c in sorted(cands, key=lambda c: c["ends_at"]):
            after = await match_after(db, c, ids)
            if after:
                ch = c
                break
    if ch is None:
        # Ending soonest first, with some chance for the others (challenges and other kinds alike).
        pool = sorted(cands + extras, key=lambda c: c["ends_at"])
        chosen = pool[0] if len(pool) == 1 or rng.random() < 0.6 else rng.choice(pool[1:])
        if "kind" in chosen and chosen.get("kind") in feed_cards.KINDS and "hashtag" not in chosen:
            await feed_cards.count(db, chosen["_id"], "served")
            return {"card": feed_cards.public(chosen, now), "kind": chosen["kind"], "position": position, "tab": tab}
        ch = chosen

    out = svc.public(ch, now)
    if sponsored:
        out = svc.with_sponsor(out, ch)
    info = await svc.live_info(db, ch)
    joined = info.get("joined") or 0
    # Only the video Wano picked ever plays on a card in the feeds.
    clip = info.get("preview")
    example = (ch.get("look") or {}).get("example_video")
    if not (clip and example and clip.get("video_id") == example):
        clip = None
    vc = ((viewer or {}).get("localization") or {}).get("country")
    out.update({"faces": info.get("faces") or [], "preview": clip,
                "joined": joined if joined >= FEW else None, "few": joined < FEW,
                "days_left": _days_left(ch, now),
                "sound": await sound_of(db, ch),
                "battle": battle(await countries(db, ch), vc if isinstance(vc, str) else None)})
    await count(db, ch["_id"], "served")
    got = {"card": out, "kind": "challenge", "position": position, "tab": tab}
    if after:
        got.update({"after_id": after, "context": True})
    return got


async def seen(db, key: Optional[str], challenge_id: str, kind: str = "challenge") -> int:
    """A card (of any kind) was on screen: counts towards today's limit. Returns how many today."""
    from app.services import challenges as svc, feed_cards
    if not key:
        return 0
    now = svc._naive(svc._utcnow())
    st = await _state(db, key, now)
    shown = min(int(st.get("shown") or 0) + 1, 1000)
    await db.challenge_cards.update_one(
        {"_id": key}, {"$set": {"day": _today(now), "shown": shown, "last_shown": now},
                       "$setOnInsert": {"first_seen": now}}, upsert=True)
    if shown <= max(DAILY, (await feed_cards.settings(db))["daily"]):   # a troll hammering this doesn't inflate the numbers
        if kind == "challenge":
            await count(db, challenge_id, "seen")
        else:
            await feed_cards.count(db, challenge_id, "seen")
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
