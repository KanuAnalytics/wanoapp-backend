"""What a signed-out viewer, and the public website, may see.

Rule (Eilmer, 14 Dec 2026): people who aren't signed in see posts, names and
faces only of creators with a known birthday who are 16 or older. Under-16s
and creators with no usable birthday stay out. Signed-in viewers are not
affected by anything here. (Like TikTok: under-16s aren't shown to strangers.)

- public_ok(user)            the rule for one user document
- public_filter()            the same rule as a Mongo filter on users
- adult_ids(db, ids)         which of these creators pass (cached)
- keep_for_guest(db, items)  drop posts whose creator doesn't pass
- scrub(db, data)            drop anything in a response that shows someone who doesn't pass
- adults_only_for_guests     decorator: scrub a route's answer when nobody is signed in
"""
import functools
import time
from datetime import datetime, timedelta
from typing import Iterable, Optional, Set

from bson import ObjectId
from fastapi import HTTPException, status

PUBLIC_MIN_AGE = 16

# A creator's age changes rarely; a short cache keeps guest pages fast.
CACHE_SECONDS = 300
CACHE_MAX = 20_000
_cache: dict = {}   # ObjectId -> (ok, expires)


def forget() -> None:
    _cache.clear()


def public_ok(u: Optional[dict], now: Optional[datetime] = None) -> bool:
    from app.services import home_ground
    if not u or u.get("is_active") is False or u.get("is_banned") is True or u.get("deleted_at"):
        return False
    years = home_ground.age_of(u.get("date_of_birth"), now)
    return years is not None and years >= PUBLIC_MIN_AGE


def public_filter(now: Optional[datetime] = None) -> dict:
    """Users matching public_ok's age part (a known birthday, 16+). A few days of
    slack on the boundary; public_ok decides exactly."""
    now = now or datetime.utcnow()
    return {"date_of_birth": {"$type": "date", "$lte": now - timedelta(days=365 * PUBLIC_MIN_AGE + 3)}}


def _oid(x) -> Optional[ObjectId]:
    if isinstance(x, ObjectId):
        return x
    if isinstance(x, str) and ObjectId.is_valid(x):
        return ObjectId(x)
    return None


async def adult_ids(db, creator_ids: Iterable) -> Set[ObjectId]:
    """Of these people, the ones a signed-out viewer may see. (Name kept from the first version.)"""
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
            {"_id": {"$in": todo}},
            {"_id": 1, "date_of_birth": 1, "is_active": 1, "is_banned": 1, "deleted_at": 1})}
        for i in todo:
            good = public_ok(found.get(i))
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


# ------------------------------------------------------------------ any response

_PERSON_HINTS = ("username", "display_name", "profile_picture", "avatar")
_ID_FIELDS = ("creator_id", "user_id", "author_id", "owner_id")
_PERSON_FIELDS = ("user", "creator", "author", "owner", "person", "top_creator")


_NOT_PERSON = _ID_FIELDS + ("video_id", "text", "content", "title", "media_type")


def _is_person(d) -> bool:
    """A user object: names a person, and isn't a post or comment that merely
    carries its author's name alongside its own id."""
    return isinstance(d, dict) and any(k in d for k in _PERSON_HINTS) \
        and not any(k in d for k in _NOT_PERSON) and _oid(d.get("id") or d.get("_id")) is not None


def _own_ids(d) -> list:
    """The people one item is about: itself, its creator/author fields, its user/creator objects."""
    if not isinstance(d, dict):
        return []
    out = []
    if _is_person(d):
        out.append(str(d.get("id") or d.get("_id")))
    for k in _ID_FIELDS:
        if _oid(d.get(k)):
            out.append(str(d[k]))
    for k in _PERSON_FIELDS:
        if _is_person(d.get(k)):
            out.append(str(d[k].get("id") or d[k].get("_id")))
    return out


def _collect(x, acc: set) -> None:
    if isinstance(x, dict):
        acc.update(_own_ids(x))
        for v in x.values():
            _collect(v, acc)
    elif isinstance(x, list):
        for v in x:
            _collect(v, acc)


def _filter(x, allowed: set):
    if isinstance(x, list):
        return [_filter(v, allowed) for v in x if all(i in allowed for i in _own_ids(v))]
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if isinstance(v, dict) and not all(i in allowed for i in _own_ids(v)):
                out[k] = None
            else:
                out[k] = _filter(v, allowed)
        return out
    return x


async def scrub(db, data, *, whole_404: bool = False):
    """Everything in this answer about someone a signed-out viewer may not see is
    removed: list items go, single objects become null. With whole_404, an answer
    that is itself about such a person is 'not found'."""
    from fastapi.encoders import jsonable_encoder
    plain = jsonable_encoder(data)
    ids: set = set()
    _collect(plain, ids)
    if not ids:
        return plain
    allowed = {str(i) for i in await adult_ids(db, ids)}
    if isinstance(plain, dict) and not all(i in allowed for i in _own_ids(plain)):
        if whole_404:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
        return None
    return _filter(plain, allowed)


def adults_only_for_guests(fn=None, *, viewer_arg: str = "current_user", whole_404: bool = False):
    """Scrub a route's answer when nobody is signed in (the viewer argument is empty)."""
    def deco(f):
        @functools.wraps(f)
        async def wrapper(*args, **kwargs):
            out = await f(*args, **kwargs)
            if kwargs.get(viewer_arg):
                return out
            from app.core.database import get_database
            db = get_database()
            if isinstance(out, list) and all(not isinstance(o, dict) or "creator_id" in o for o in out) \
                    and any(_creator(o) for o in out) and not whole_404:
                out = await keep_for_guest(db, out)
            return await scrub(db, out, whole_404=whole_404)
        return wrapper
    return deco(fn) if fn else deco

