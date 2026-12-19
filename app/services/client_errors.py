"""App error reports (2.3.78, build 239; switch "error_reports").

Play Console shows only "JavascriptException" for the app's top crash, with no
message. With the switch on, the app sends the message and stack of a crash (or
an error the app caught and showed "Something went wrong" for) so Wano's team
can see which screen broke and fix it. Never a user ID, a name, a token or what
was on screen: just the error, the app version and the phone model. Reports
are kept 30 days; at most 30 an hour from one network address.
"""
import hashlib
import re
from datetime import datetime, timedelta
from typing import Optional

from fastapi import HTTPException

SWITCH = "error_reports"
KEEP_DAYS = 30
PER_HOUR = 30
# Anything that looks like a secret or a person is blanked before storing.
_SCRUB = [
    (re.compile(r"(?i)bearer\s+[a-z0-9._\-]+"), "Bearer …"),
    (re.compile(r"eyJ[a-zA-Z0-9_\-]{10,}\.[a-zA-Z0-9_\-]{10,}\.[a-zA-Z0-9_\-]*"), "<token>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<email>"),
    (re.compile(r"\+?\d[\d\s\-]{8,}\d"), "<number>"),
    (re.compile(r"(?i)(token|key|password|secret|signature|sig|auth)=[^&\s\"']+"), r"\1=…"),
]


def scrub(text: Optional[str], limit: int) -> str:
    s = str(text or "")[: limit * 2]
    for rx, rep in _SCRUB:
        s = rx.sub(rep, s)
    return s[:limit]


def fingerprint(message: str, stack: str) -> str:
    """Same error, same place: grouped together (numbers in the message ignored)."""
    msg = re.sub(r"\d+", "#", message)[:200]
    frame = next((ln.strip() for ln in stack.splitlines() if ln.strip() and "node_modules" not in ln), "")
    frame = re.sub(r":\d+:\d+", "", frame)[:200]
    return hashlib.sha1(f"{msg}|{frame}".encode()).hexdigest()[:16]


async def ensure_indexes(db):
    try:
        await db.client_errors.create_index("at", expireAfterSeconds=KEEP_DAYS * 86400)
        await db.client_errors.create_index([("fp", 1), ("at", -1)])
    except Exception:
        pass


async def _take(db, ip: str) -> bool:
    bucket = int(datetime.utcnow().timestamp() // 3600)
    key = hashlib.sha1(f"{ip}".encode()).hexdigest()[:20]
    doc = await db.show_me_limits.find_one_and_update({"_id": f"err:{key}:{bucket}"},
                                                      {"$inc": {"n": 1}, "$setOnInsert": {"at": datetime.utcnow()}},
                                                      upsert=True, return_document=True)
    return (doc or {}).get("n", 1) <= PER_HOUR


async def record(db, body: dict, ip: Optional[str]) -> dict:
    from app.services import creator_push
    if not await creator_push.on(db, SWITCH):
        raise HTTPException(status_code=404, detail="Not found")
    if not await _take(db, ip or "?"):
        return {"ok": False}
    message = scrub(body.get("message"), 300) or "(no message)"
    stack = scrub(body.get("stack"), 3000)
    doc = {"fp": fingerprint(message, stack), "message": message, "stack": stack,
           "fatal": bool(body.get("fatal")), "where": scrub(body.get("where"), 100),
           "version": scrub(body.get("version"), 20), "build": scrub(body.get("build"), 10),
           "platform": body.get("platform") if body.get("platform") in ("android", "ios") else "other",
           "os": scrub(body.get("os"), 20), "device": scrub(body.get("device"), 60),
           "at": datetime.utcnow()}
    await db.client_errors.insert_one(doc)
    return {"ok": True}


async def summary(db, days: int = 7) -> dict:
    since = datetime.utcnow() - timedelta(days=max(1, min(days, KEEP_DAYS)))
    rows = await db.client_errors.aggregate([
        {"$match": {"at": {"$gte": since}}},
        {"$sort": {"at": -1}},
        {"$group": {"_id": "$fp", "count": {"$sum": 1}, "fatal": {"$sum": {"$cond": ["$fatal", 1, 0]}},
                    "message": {"$first": "$message"}, "stack": {"$first": "$stack"}, "where": {"$first": "$where"},
                    "last": {"$first": "$at"}, "versions": {"$addToSet": "$version"},
                    "platforms": {"$addToSet": "$platform"}, "devices": {"$addToSet": "$device"}}},
        {"$sort": {"count": -1}}, {"$limit": 50},
    ]).to_list(50)
    return {"days": days, "total": sum(r["count"] for r in rows), "errors": [
        {"fp": r["_id"], "count": r["count"], "fatal": r["fatal"], "message": r["message"], "where": r["where"],
         "stack": r["stack"][:1500], "last": r["last"], "versions": sorted(v for v in r["versions"] if v)[-6:],
         "platforms": sorted(r["platforms"]), "devices": sorted(d for d in r["devices"] if d)[:8]} for r in rows]}
