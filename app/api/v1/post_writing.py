"""Admin > Political posts: photo posts the writing check marked political
(kept out of discovery, still on the profile and with followers). An admin can
mark a post either way. See app/services/post_writing.py."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StrictBool

from app.api.deps import require_admin
from app.core.database import get_database
from app.services import admin_log
from app.services import post_writing as svc

router = APIRouter()


class MarkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    political: StrictBool


@router.get("/political")
async def political_posts(admin: str = Depends(require_admin)):
    db = get_database()
    return {"items": await svc.admin_political(db), "on": await svc._on(db)}


@router.post("/{video_id}/political")
async def mark(video_id: str, body: MarkIn, admin: str = Depends(require_admin)):
    db = get_database()
    if not await svc.admin_mark(db, admin, video_id, body.political):
        raise HTTPException(status_code=404, detail="Post not found")
    await admin_log.record(db, admin, "post_political", {"video_id": video_id, "political": body.political})
    return {"ok": True}
