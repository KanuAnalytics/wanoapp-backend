"""Business accounts, Business plan and Promote (app/services/business.py, app/services/promote.py).

Everything is 404 while the "business" switch is off; Promote routes also need
the "promote" switch. web=1 (wanoafrica.com/business only) adds prices and how
to pay: the app never asks for them (store payment rules)."""

from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from app.api.deps import get_current_active_user, require_admin
from app.core.database import get_database
from app.services import business as biz
from app.services import promote

router = APIRouter()


class ApplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr = Field(max_length=80)
    category: StrictStr = Field(max_length=30)
    city: StrictStr = Field(max_length=80)


class PaidIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: StrictStr = Field(max_length=60)


class PromoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    video_id: StrictStr = Field(max_length=40)
    package: StrictInt
    city_key: Optional[StrictStr] = Field(None, max_length=80)
    with_credit: StrictBool = False


class DecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "decline", "pause"]
    reason: StrictStr = Field("", max_length=200)


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject"]
    reason: StrictStr = Field("", max_length=40)


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: StrictBool
    reason: StrictStr = Field("", max_length=200)


# ------------------------------------------------------------------ business

@router.get("/me")
async def me(web: bool = False, user: str = Depends(get_current_active_user)):
    db = get_database()
    await biz.require(db)
    await promote.settle(db)       # ended promotions hand back unused reach before the credit is read
    out = await biz.mine(db, user, web=web)
    out["promote_on"] = await promote.on(db)
    if out["promote_on"] and out["state"] in ("approved", "paused"):
        out["promos"] = await promote.mine(db, user)
    return out


@router.post("/apply")
async def apply(body: ApplyIn, user: str = Depends(get_current_active_user)):
    db = get_database()
    await biz.require(db)
    return await biz.apply(db, user, name=body.name, category=body.category, city=body.city)


@router.post("/plan")
async def order_plan(user: str = Depends(get_current_active_user)):
    db = get_database()
    await biz.require(db)
    return await biz.order_plan(db, user)


@router.post("/orders/{oid}/paid")
async def order_paid(oid: str, body: PaidIn, user: str = Depends(get_current_active_user)):
    db = get_database()
    await biz.require(db)
    return await biz.claim_paid(db, user, oid, body.reference)


# ------------------------------------------------------------------ promote

@router.post("/promos")
async def promo_create(body: PromoIn, user: str = Depends(get_current_active_user)):
    db = get_database()
    await promote.require(db)
    return await promote.create(db, user, video_id=body.video_id, package=body.package,
                                city_key=body.city_key, with_credit=body.with_credit)


@router.post("/promos/{pid}/paid")
async def promo_paid(pid: str, body: PaidIn, user: str = Depends(get_current_active_user)):
    db = get_database()
    await promote.require(db)
    return await promote.claim_paid(db, user, pid, body.reference)


@router.post("/promos/{pid}/cancel")
async def promo_cancel(pid: str, user: str = Depends(get_current_active_user)):
    db = get_database()
    await promote.require(db)
    return await promote.cancel(db, user, pid)


@router.post("/promos/{pid}/not-interested")
async def promo_hide(pid: str, user: str = Depends(get_current_active_user)):
    """Any viewer: hide this business's promotions for 30 days. Works while the switch is on."""
    db = get_database()
    from app.services import creator_push
    await creator_push.require(db, promote.SWITCH)
    return await promote.not_interested(db, user, pid)


# ------------------------------------------------------------------ admin

@router.get("/admin")
async def admin_list(state: str = "waiting", admin: str = Depends(require_admin)):
    db = get_database()
    out = await biz.admin_list(db, state)
    out["promote"] = await promote.admin_list(db)
    out["prices"] = await biz.prices(db)
    out["categories"] = biz.categories()
    return out


@router.post("/admin/accounts/{uid}")
async def admin_decide(uid: str, body: DecideIn, admin: str = Depends(require_admin)):
    return await biz.admin_decide(get_database(), admin, uid, body.action, body.reason)


@router.post("/admin/orders/{oid}")
async def admin_order(oid: str, body: ConfirmIn, admin: str = Depends(require_admin)):
    return await biz.admin_confirm_order(get_database(), admin, oid, body.ok, body.reason)


@router.post("/admin/promos/{pid}/review")
async def admin_review(pid: str, body: ReviewIn, admin: str = Depends(require_admin)):
    return await promote.admin_review(get_database(), admin, pid, body.action, body.reason)


@router.post("/admin/promos/{pid}/payment")
async def admin_payment(pid: str, body: ConfirmIn, admin: str = Depends(require_admin)):
    return await promote.admin_confirm(get_database(), admin, pid, body.ok, body.reason)


@router.post("/admin/promos/{pid}/stop")
async def admin_stop(pid: str, admin: str = Depends(require_admin)):
    return await promote.admin_pause(get_database(), admin, pid)


@router.put("/admin/prices")
async def admin_prices(body: Dict[str, dict], admin: str = Depends(require_admin)):
    return await biz.set_prices(get_database(), admin, body)
