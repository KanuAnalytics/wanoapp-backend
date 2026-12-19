"""App error reports (app/services/client_errors.py), switch "error_reports"."""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import require_admin
from app.core.database import get_database
from app.services import client_errors as svc

router = APIRouter()


class ErrorIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    message: str = Field("", max_length=2000)
    stack: str = Field("", max_length=12000)
    fatal: bool = False
    where: str = Field("", max_length=200)
    version: str = Field("", max_length=40)
    build: str = Field("", max_length=20)
    platform: Optional[Literal["android", "ios", "web", "other"]] = None
    os: str = Field("", max_length=40)
    device: str = Field("", max_length=120)


@router.post("")
async def report(body: ErrorIn, request: Request):
    from app.api.v1.auth import _request_ip
    db = get_database()
    await svc.ensure_indexes(db)
    return await svc.record(db, body.model_dump(), _request_ip(request))


@router.get("/admin")
async def admin_summary(days: int = Query(7, ge=1, le=30), admin: str = Depends(require_admin)):
    return await svc.summary(get_database(), days)
