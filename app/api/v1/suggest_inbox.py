"""Suggested searches and system notifications (app 2.3.82, Dec 2026).
app/services/search_suggest.py and app/services/system_inbox.py. Both behind
switches that start off (404 while off)."""

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import get_current_active_user
from app.core.database import get_database
from app.services import creator_push, search_suggest, system_inbox

router = APIRouter()


async def _viewer(request: Request) -> Optional[str]:
    """Signed in or not; a bad token just means a guest."""
    auth = request.headers.get("authorization") or ""
    if not auth.lower().startswith("bearer "):
        return None
    try:
        from app.api.deps import get_current_user
        return await get_current_user(auth[7:].strip())
    except Exception:
        return None


@router.get("/search/suggestions")
async def search_suggestions(request: Request):
    db = get_database()
    viewer = await _viewer(request)
    await creator_push.require(db, search_suggest.SWITCH)
    return await search_suggest.suggestions(db, viewer)


@router.get("/notifications/system")
async def system_list(app: Optional[str] = Query(None, max_length=20),
                      me: str = Depends(get_current_active_user)):
    db = get_database()
    await creator_push.require(db, system_inbox.SWITCH)
    return await system_inbox.build(db, me, app)


@router.post("/notifications/system/seen")
async def system_seen(me: str = Depends(get_current_active_user)):
    db = get_database()
    await creator_push.require(db, system_inbox.SWITCH)
    return await system_inbox.seen(db, me)
