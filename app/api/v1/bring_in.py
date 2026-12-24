"""Creators coming over from other apps (app/services/bring_in.py): handles,
TikTok sign-in, watermark review and Founding Creators. Each behind its switch."""

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictStr

from app.api.deps import get_current_active_user, require_admin
from app.core.database import get_database
from app.services import bring_in as svc

router = APIRouter()
APP_RETURN = "wano://pages/v2/bring-in"


class HandlesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tiktok: Optional[StrictStr] = Field(None, max_length=80)
    instagram: Optional[StrictStr] = Field(None, max_length=80)
    youtube: Optional[StrictStr] = Field(None, max_length=80)


class DecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "decline", "revoke"]
    reason: StrictStr = Field("", max_length=200)


@router.get("/me")
async def me(user: str = Depends(get_current_active_user)):
    db = get_database()
    await svc.require(db)
    return await svc.mine(db, user)


@router.put("/handles")
async def handles(body: HandlesIn, user: str = Depends(get_current_active_user)):
    return await svc.set_handles(get_database(), user, body.model_dump(exclude_unset=True))


@router.delete("/handles/{app}")
async def disconnect(app: str, user: str = Depends(get_current_active_user)):
    db = get_database()
    await svc.require(db)
    return await svc.disconnect(db, user, app)


@router.post("/tiktok/start")
async def tiktok_start(user: str = Depends(get_current_active_user)):
    return await svc.tiktok_start(get_database(), user)


@router.get("/tiktok/callback", include_in_schema=False)
async def tiktok_callback(code: str = Query("", max_length=600), state: str = Query("", max_length=80),
                          error: Optional[str] = Query(None, max_length=200)):
    """TikTok sends the person back here; we send them back into the app."""
    if error or not code:
        return RedirectResponse(f"{APP_RETURN}?tiktok=cancelled", status_code=302)
    try:
        await svc.tiktok_finish(get_database(), code, state)
    except Exception:
        return RedirectResponse(f"{APP_RETURN}?tiktok=failed", status_code=302)
    return RedirectResponse(f"{APP_RETURN}?tiktok=ok", status_code=302)


@router.get("/founding")
async def founding(user: str = Depends(get_current_active_user)):
    return await svc.founding_status(get_database(), user)


@router.get("/founding/count/{country}")
async def founding_count(country: str):
    return await svc.founding_counts(get_database(), country)


@router.post("/founding/apply")
async def founding_apply(user: str = Depends(get_current_active_user)):
    return await svc.founding_apply(get_database(), user)


@router.get("/admin")
async def admin(admin: str = Depends(require_admin)):
    db = get_database()
    return {"founding": await svc.founding_admin(db), "marks": await svc.admin_marks(db), "spots": svc.FOUNDING_SPOTS}


@router.post("/admin/founding/{uid}")
async def admin_founding(uid: str, body: DecideIn, admin: str = Depends(require_admin)):
    return await svc.founding_decide(get_database(), admin, uid, body.action, body.reason)


@router.post("/admin/marks/{vid}/clear")
async def admin_clear(vid: str, admin: str = Depends(require_admin)):
    return await svc.admin_clear_mark(get_database(), admin, vid)
