"""Admin > Paid creators: who Wano pays to post, and whether they're delivering.
See app/services/paid_creators.py for the rules and the messages."""

from datetime import datetime
from typing import Optional

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import require_admin
from app.core.database import get_database
from app.services import admin_log
from app.services import paid_creators as svc

router = APIRouter()


class AddIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: str = Field(..., min_length=1, max_length=200)     # username, @username, user ID or post link
    target: Optional[int] = Field(None, ge=1, le=500)
    max_per_day: Optional[int] = Field(None, ge=1, le=50)
    min_days: Optional[int] = Field(None, ge=0, le=31)
    note: str = Field("", max_length=300)


class EditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: Optional[int] = Field(None, ge=1, le=500)
    max_per_day: Optional[int] = Field(None, ge=1, le=50)
    min_days: Optional[int] = Field(None, ge=0, le=31)
    note: Optional[str] = Field(None, max_length=300)


def _oid(user_id: str) -> ObjectId:
    if not ObjectId.is_valid(user_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not on the list")
    return ObjectId(user_id)


@router.get("")
async def board(month: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}$"), admin: str = Depends(require_admin)):
    return await svc.board(get_database(), month)


@router.post("")
async def add(body: AddIn, admin: str = Depends(require_admin)):
    from app.api.v1.admin import _find_creator
    db = get_database()
    u = await _find_creator(db, body.user)
    if not u:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No account found")
    if u.get("is_active") is False:
        raise HTTPException(status.HTTP_409_CONFLICT, "That account is switched off")
    fields = {"active": True, "target": body.target or svc.TARGET, "max_per_day": body.max_per_day or svc.MAX_PER_DAY,
              "min_days": svc.MIN_DAYS if body.min_days is None else body.min_days, "note": body.note.strip()}
    await db.paid_creators.update_one({"_id": u["_id"]},
                                      {"$set": {**fields, "updated_at": datetime.utcnow()},
                                       "$setOnInsert": {"added_at": datetime.utcnow(), "added_by": ObjectId(admin)}},
                                      upsert=True)
    await admin_log.record(db, admin, "paid_creator_add", {"user_id": str(u["_id"]), "username": u.get("username"),
                                                           **{k: v for k, v in fields.items() if k != "active"}})
    return {"ok": True, "user_id": str(u["_id"]), "username": u.get("username")}


@router.patch("/{user_id}")
async def edit(user_id: str, body: EditIn, admin: str = Depends(require_admin)):
    db = get_database()
    changes = {k: (v.strip() if isinstance(v, str) else v) for k, v in body.model_dump().items() if v is not None}
    if not changes:
        return {"ok": True}
    res = await db.paid_creators.update_one({"_id": _oid(user_id), "active": True},
                                            {"$set": {**changes, "updated_at": datetime.utcnow()}})
    if not res.matched_count:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not on the list")
    await admin_log.record(db, admin, "paid_creator_edit", {"user_id": user_id, **changes})
    return {"ok": True}


@router.delete("/{user_id}")
async def remove(user_id: str, admin: str = Depends(require_admin)):
    """Off the list (kept, so it can come back): no more counting or messages."""
    db = get_database()
    res = await db.paid_creators.update_one({"_id": _oid(user_id), "active": True},
                                            {"$set": {"active": False, "removed_at": datetime.utcnow()}})
    if not res.matched_count:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not on the list")
    await admin_log.record(db, admin, "paid_creator_remove", {"user_id": user_id})
    return {"ok": True}
