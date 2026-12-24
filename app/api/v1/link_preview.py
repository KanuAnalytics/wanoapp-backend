"""GET /api/v1/link-preview?url=… (switch "chat_look"): a safe preview card for a link in a chat."""
from fastapi import APIRouter, Depends, Query

from app.api.deps import get_current_active_user
from app.core.database import get_database
from app.services import link_preview as svc

router = APIRouter()


@router.get("")
async def preview(url: str = Query(..., min_length=8, max_length=600), me: str = Depends(get_current_active_user)):
    return await svc.preview(get_database(), me, url)
