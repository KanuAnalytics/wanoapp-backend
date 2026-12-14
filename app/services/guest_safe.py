"""What a signed-out viewer may see.

Someone who isn't signed in is the public, so the same rule as Wano's public
web pages applies: only posts by creators with a known birthday of 18 or more.
Under-18s and creators whose age is unknown are left out (staff.is_adult).

Signed-in viewers are not affected by anything here.
"""
import functools
import time
from typing import Iterable, Optional, Set

from bson import ObjectId

from app.services import staff

# A creator's age changes rarely; a short cache keeps the guest feed fast.
CACHE_SECONDS = 300
CACHE_MAX = 20_000
_cache: dict = {}   # ObjectId -> (ok, expires)


def forget() -> None:
    _cache.clear()


def _oid(x) -> Optional[ObjectId]:
    if isinstance(x, ObjectId):
        return x
    if isinstance(x, str) and ObjectId.is_valid(x):
        return ObjectId(x)
    return None


async def adult_ids(db, creator_ids: Iterable) -> Set[ObjectId]:
    """Of these creators, the ones a signed-out viewer may see."""
    now = time.monotonic()
    ids = {o for o in (_oid(c) for c in creator_ids) if o}
    ok, todo = set(), []
    for i in ids:
        hit = _cache.get(i)
        if hit and hit[1] > now:
            if hit[0]:
                ok.add(i)
        else:
            todo.append(i)
    if todo:
        if len(_cache) > CACHE_MAX:
            _cache.clear()
        found = {u["_id"]: u async for u in db.users.find(
            {"_id": {"$in": todo}}, {"_id": 1, "date_of_birth": 1, "is_active": 1})}
        for i in todo:
            u = found.get(i)
            good = bool(u) and u.get("is_active") is not False and staff.is_adult(u)
            _cache[i] = (good, now + CACHE_SECONDS)
            if good:
                ok.add(i)
    return ok


def _creator(item) -> Optional[str]:
    c = item.get("creator_id") if isinstance(item, dict) else getattr(item, "creator_id", None)
    return str(c) if c is not None else None


async def keep_for_guest(db, items: list) -> list:
    """Drop the posts a signed-out viewer may not see."""
    if not items:
        return items
    allowed = {str(i) for i in await adult_ids(db, [_creator(it) for it in items])}
    return [it for it in items if _creator(it) in allowed]


def adults_only_for_guests(fn):
    """For a route returning a list of posts with creator_id and taking current_user."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        out = await fn(*args, **kwargs)
        if kwargs.get("current_user") or not isinstance(out, list):
            return out
        from app.core.database import get_database
        return await keep_for_guest(get_database(), out)
    return wrapper
