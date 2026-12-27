"""install_source (Dec 2026, app 2.3.84): which store each account's app came from.
See app/services/install_source.py."""

from fastapi import APIRouter, Body, Depends, HTTPException, status

from app.api.deps import get_current_user, require_admin
from app.core.database import get_database
from app.services import install_source as svc

router = APIRouter()


@router.post("")
async def report_store(body: dict = Body(...), current_user: str = Depends(get_current_user)):
    from app.services import creator_push
    db = get_database()
    await creator_push.require(db, svc.SWITCH)
    try:
        store = svc.clean((body or {}).get("store"))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown store")
    recorded = await svc.record(db, current_user, store)
    return {"ok": True, "recorded": recorded}


@router.get("/admin")
async def admin_counts(admin: str = Depends(require_admin)):
    db = get_database()
    return {"stores": await svc.counts(db), "days": 7}
