"""Turning app features on and off (the switches GET /config/features reads).

The app reads the newest config document that has a `features` object, and the
version check reads the newest config document of all, so a switch is written
into an existing document, never a new one, unless there is no config at all."""

import asyncio
import contextvars
import re
from typing import Dict, List, Optional

from pymongo import ReturnDocument

from app.api.v1.config import APP_FEATURES

# A feature that only works when another one is on.
NEEDS = {"boost": "points", "earnings": "points", "tv_play": "tv_series",
         # The new comments (app 2.3.59) read signed out and report through
         # Comment safety; without it they'd show "Couldn't load comments".
         "comment_plus": "comment_guard",
         # Warnings and the in-app staff tools sit on safe moderation.
         "warnings": "safe_ban", "mod_tools": "safe_ban",
         # The Status link rides on Post to Status (app 2.3.75).
         "status_link": "status_share",
         # "Hire a creator" up front only makes sense with Hire a creator on.
         "hire_front": "hire",
         # The livelier challenge pages sit on challenges and their visual version.
         "challenge_live": "challenge_plus",
         # Challenge cards in the feeds need challenges (and their visual version for the cover).
         "feed_challenge": "challenge_plus",
         # Other feed cards share the challenge cards' place, limits and app code.
         "feed_cards": "feed_challenge",
         # Order buttons are for approved business accounts; mobile money payouts sit on cash earnings.
         "order_button": "business", "momo_payouts": "earnings"}

_lock = asyncio.Lock()

# ---------------------------------------------------------------- testers mode (Dec 2026)
# A switch can be on for everyone (features.<key> = true) or for the testers only
# (features_testers_only.<key> = true): the usernames in `feature_testers`, at most
# MAX_TESTERS. Requests from a tester see it on, in GET /config/features and in every
# server check (creator_push.on) made while handling their request; everyone else and
# all background jobs (no request, no tester) see it off. The signed-in user of the
# current request is recorded here by app.api.deps.get_current_user.
MAX_TESTERS = 20
_viewer: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("feature_viewer", default=None)


def note_viewer(user_id: Optional[str]) -> None:
    _viewer.set(str(user_id) if user_id else None)


def current_viewer() -> Optional[str]:
    return _viewer.get()


async def _doc(db) -> dict:
    return await db.config.find_one({"features": {"$type": "object"}},
                                    projection={"features": 1, "features_testers_only": 1, "feature_testers": 1},
                                    sort=[("_id", -1)]) or {}


async def testers_state(db) -> dict:
    d = await _doc(db)
    only = d.get("features_testers_only") if isinstance(d.get("features_testers_only"), dict) else {}
    ids = [str(x) for x in (d.get("feature_testers") or []) if x][:MAX_TESTERS]
    return {"testers_only": {k: only.get(k) is True for k in APP_FEATURES if only.get(k) is True}, "testers": ids}


async def is_tester(db, user_id: Optional[str]) -> bool:
    if not user_id:
        return False
    return str(user_id) in (await testers_state(db))["testers"]


async def for_viewer(db, user_id: Optional[str]) -> Dict[str, bool]:
    """The switches as this person sees them: everyone's, plus testers-only ones if they're a tester."""
    out = await current(db)
    st = await testers_state(db)
    if user_id and str(user_id) in st["testers"]:
        for k in st["testers_only"]:
            out[k] = True
    return out


async def is_on(db, key: str) -> bool:
    d = await _doc(db)
    f = d.get("features") if isinstance(d.get("features"), dict) else {}
    if f.get(key) is True:
        return True
    only = d.get("features_testers_only") if isinstance(d.get("features_testers_only"), dict) else {}
    viewer = current_viewer()
    return bool(viewer and only.get(key) is True and viewer in [str(x) for x in (d.get("feature_testers") or [])][:MAX_TESTERS])


async def set_testers_only(db, key: str, on: bool) -> dict:
    if key not in APP_FEATURES:
        raise FeatureError(404, "Unknown switch")
    async with _lock:
        d = await _doc(db)
        if not d:
            await _write(db, {})
            d = await _doc(db)
        await db.config.update_one({"_id": d["_id"]}, {"$set": {f"features_testers_only.{key}": bool(on)}})
        _forget_cached()
    return await testers_state(db)


_NAME = re.compile(r"^[A-Za-z0-9_.]{1,40}$")


async def set_testers(db, usernames: List[str]) -> dict:
    """Testers by username (case doesn't matter). Unknown names are refused, so a typo can't silently do nothing."""
    names = []
    for n in usernames or []:
        n = (n or "").strip().lstrip("@")
        if n and n.lower() not in [x.lower() for x in names]:
            if not _NAME.match(n):
                raise FeatureError(400, f"\"{n}\" isn't a username")
            names.append(n)
    if len(names) > MAX_TESTERS:
        raise FeatureError(400, f"Up to {MAX_TESTERS} testers")
    ids, missing = [], []
    for n in names:
        u = await db.users.find_one({"username": {"$regex": f"^{re.escape(n)}$", "$options": "i"}}, {"_id": 1})
        (ids.append(str(u["_id"])) if u else missing.append(n))
    if missing:
        raise FeatureError(404, "No account named " + ", ".join("@" + m for m in missing))
    async with _lock:
        d = await _doc(db)
        if not d:
            await _write(db, {})
            d = await _doc(db)
        await db.config.update_one({"_id": d["_id"]}, {"$set": {"feature_testers": ids}})
        _forget_cached()
    return await testers_with_names(db)


async def testers_with_names(db) -> dict:
    from bson import ObjectId
    st = await testers_state(db)
    people = []
    for i in st["testers"]:
        u = await db.users.find_one({"_id": ObjectId(i)}, {"username": 1}) if ObjectId.is_valid(i) else None
        people.append({"id": i, "username": (u or {}).get("username")})
    return {**st, "people": people}


class FeatureError(Exception):
    def __init__(self, status: int, detail: str):
        self.status, self.detail = status, detail


def _clean(raw) -> Dict[str, bool]:
    on = raw if isinstance(raw, dict) else {}
    return {k: on.get(k) is True for k in APP_FEATURES}


async def current(db) -> Dict[str, bool]:
    doc = await db.config.find_one({"features": {"$type": "object"}}, projection={"features": 1},
                                   sort=[("_id", -1)]) or {}
    return _clean(doc.get("features"))


async def _write(db, changes: Dict[str, bool]) -> None:
    sets = {f"features.{k}": v for k, v in changes.items()}
    for _ in range(5):
        doc = await db.config.find_one_and_update({"features": {"$type": "object"}}, {"$set": sets},
                                                  sort=[("_id", -1)], return_document=ReturnDocument.AFTER)
        if doc:
            return
        latest = await db.config.find_one({}, projection={"_id": 1}, sort=[("_id", -1)])
        if latest:
            # No document has a features object (missing or garbage): give the newest one a fresh one.
            r = await db.config.update_one({"_id": latest["_id"], "features": {"$not": {"$type": "object"}}},
                                           {"$set": {"features": dict(changes)}})
            if r.modified_count:
                return
            continue
        await db.config.insert_one({"features": dict(changes)})
        return
    raise FeatureError(503, "Couldn't save the switch, try again")


async def set_feature(db, key: str, on: bool) -> Dict[str, bool]:
    async with _lock:
        now = await current(db)
        changes = {key: on}
        if on and key in NEEDS and not now[NEEDS[key]]:
            raise FeatureError(409, f"Turn on {NEEDS[key]} first")
        if not on:
            for k, needed in NEEDS.items():
                if needed == key and now[k]:
                    changes[k] = False
        await _write(db, changes)
        _forget_cached()
        return await current(db)


def _forget_cached():
    try:
        from app.services import staff
        staff.forget()
    except Exception:
        pass
    try:
        from app.core import gzip_switch
        gzip_switch.forget()
    except Exception:
        pass
    try:
        from app.services import recombee_service
        recombee_service.forget()
    except Exception:
        pass


async def all_off(db) -> Dict[str, bool]:
    async with _lock:
        await db.config.update_many({"features": {"$type": "object"}},
                                    {"$set": {"features": {k: False for k in APP_FEATURES}},
                                     "$unset": {"features_testers_only": ""}})   # testers too: it's the emergency stop
        _forget_cached()
        return await current(db)
