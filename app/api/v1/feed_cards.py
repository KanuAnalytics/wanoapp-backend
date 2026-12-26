"""feed_cards (Dec 2026, app 2.3.83): Admin-made feed cards (Wano TV, announcements,
sponsors) and the "How often" settings shared with challenge cards.
See app/services/feed_cards.py."""

from typing import Optional

from bson import ObjectId
from fastapi import APIRouter, Body, Depends, Header, HTTPException, status

from app.api.deps import get_optional_active_user, require_admin
from app.core.database import get_database
from app.services import admin_log, feed_cards as svc

router = APIRouter()


async def _card(db, card_id: str):
    from app.services import creator_push
    await creator_push.require(db, svc.SWITCH)
    if not ObjectId.is_valid(card_id) or not await db.feed_cards.find_one({"_id": ObjectId(card_id)}, {"_id": 1}):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found")


def _key(current_user: Optional[str], device: Optional[str]) -> Optional[str]:
    from app.services import challenge_card
    return challenge_card.viewer_key(current_user, device)


@router.post("/{card_id}/seen")
async def card_seen(card_id: str, current_user: Optional[str] = Depends(get_optional_active_user),
                    x_device_id: Optional[str] = Header(None, alias="X-Device-Id")):
    from app.services import challenge_card
    db = get_database()
    await _card(db, card_id)
    n = await challenge_card.seen(db, _key(current_user, x_device_id), card_id, kind="card")
    return {"ok": True, "today": n}


@router.post("/{card_id}/dismiss")
async def card_dismiss(card_id: str, current_user: Optional[str] = Depends(get_optional_active_user),
                       x_device_id: Optional[str] = Header(None, alias="X-Device-Id")):
    from app.services import challenge_card
    db = get_database()
    await _card(db, card_id)
    await challenge_card.dismiss(db, _key(current_user, x_device_id), card_id)
    return {"ok": True}


@router.post("/{card_id}/tap")
async def card_tap(card_id: str, current_user: Optional[str] = Depends(get_optional_active_user),
                   x_device_id: Optional[str] = Header(None, alias="X-Device-Id")):
    db = get_database()
    await _card(db, card_id)
    await svc.tapped(db, card_id, _key(current_user, x_device_id))
    return {"ok": True}


# ---------------------------------------------------------------- Admin

@router.get("/admin/all")
async def admin_list(admin: str = Depends(require_admin)):
    db = get_database()
    return {"cards": await svc.list_all(db), "settings": await svc.settings(db), "limits": svc.SETTINGS,
            "screens": list(svc.SCREENS), "kinds": list(svc.KINDS), **(await svc.options(db))}


@router.post("/admin")
async def admin_create(body: dict = Body(...), admin: str = Depends(require_admin)):
    db = get_database()
    out = await svc.make(db, body, admin)
    await admin_log.record(db, admin, "feed_card_create", {"id": out["id"], "kind": out["kind"], "title": out["title"]})
    return out


@router.put("/admin/{card_id}")
async def admin_update(card_id: str, body: dict = Body(...), admin: str = Depends(require_admin)):
    db = get_database()
    out = await svc.make(db, body, admin, card_id=card_id)
    await admin_log.record(db, admin, "feed_card_edit", {"id": out["id"], "title": out["title"]})
    return out


@router.post("/admin/{card_id}/end")
async def admin_end(card_id: str, admin: str = Depends(require_admin)):
    db = get_database()
    out = await svc.end(db, card_id, admin)
    await admin_log.record(db, admin, "feed_card_end", {"id": card_id})
    return out


@router.put("/admin-settings")
async def admin_settings(body: dict = Body(...), admin: str = Depends(require_admin)):
    db = get_database()
    out = await svc.save_settings(db, body)
    await admin_log.record(db, admin, "feed_card_settings", out)
    return out
