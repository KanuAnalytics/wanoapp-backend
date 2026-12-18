"""Known child-abuse pictures (Dec 2026, for chat photos and clips).

Every picture sent in a chat is checked against Microsoft PhotoDNA's list of
known child sexual abuse material before anyone sees it. A match is refused,
the account is locked from sending media, the picture is kept privately (not
public) as evidence for the report Wano must make, and Wano's owners are told
in Admin.

Ready only when both are true: the server has PHOTODNA_KEY (Microsoft gives it
after approving Wano's application) and the "abuse_hash" switch is on. Until
then chat_media lets only Wano's staff send photos and clips.
"""

import asyncio
import base64
import logging
import os
import secrets
from datetime import datetime
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

SWITCH = "abuse_hash"
ENDPOINT = os.environ.get("PHOTODNA_ENDPOINT", "https://api.microsoftmoderator.com/photodna/v1.0/Match")
EVIDENCE_FOLDER = "abuse-evidence"
_state = {"on": False}


def _key() -> str:
    return os.environ.get("PHOTODNA_KEY", "").strip()


def ready() -> bool:
    """The key is set and the switch was on at the last check (refresh() keeps this current)."""
    return bool(_key()) and _state["on"]


async def refresh(db) -> bool:
    from app.services import creator_push
    _state["on"] = await creator_push.on(db, SWITCH)
    return ready()


async def _match(data: bytes) -> Optional[bool]:
    """True = known abuse picture, False = not, None = the service didn't answer."""
    key = _key()
    if not key:
        return None
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(ENDPOINT, headers={"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/json"},
                             json={"DataRepresentation": "inline", "Value": base64.b64encode(data).decode()})
        if r.status_code != 200:
            logger.error("abuse_hash: service answered %s", r.status_code)
            return None
        return bool((r.json() or {}).get("IsMatch"))
    except Exception:
        logger.exception("abuse_hash: service unreachable")
        return None


def _keep_privately(data: bytes) -> str:
    from app.core.config import settings
    from app.services.upload_DO import _spaces_client
    key = f"{EVIDENCE_FOLDER}/{secrets.token_hex(16)}.jpg"
    _spaces_client().put_object(Bucket=settings.DO_SPACES_BUCKET_NAME, Key=key, Body=data, ACL="private",
                                ContentType="image/jpeg")
    return key


async def check(db, data: bytes, sender: dict) -> bool:
    """True when the picture must be refused. When the check is ready and the
    service can't be reached, the picture is refused too (fail closed)."""
    await refresh(db)
    if not ready():
        return False
    hit = await _match(data)
    if hit is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="Photos can't be sent right now. Try again soon.")
    if not hit:
        return False
    now = datetime.utcnow()
    try:
        key = await asyncio.to_thread(_keep_privately, data)
    except Exception:
        key = None
        logger.exception("abuse_hash: couldn't keep the evidence")
    await db.abuse_matches.insert_one({"user_id": sender["_id"], "at": now, "evidence_key": key, "reported": False})
    await db.users.update_one({"_id": sender["_id"]}, {"$set": {"media_locked": True, "media_locked_at": now}})
    logger.critical("abuse_hash: known abuse picture refused (user %s)", sender["_id"])
    return True
