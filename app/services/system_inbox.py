"""System notifications (Dec 2026, app 2.3.82). Behind "system_inbox", off.

Like TikTok's "System notifications": one pinned "Wano" row at the top of
Notifications opens a list of everything Wano itself told this person:

- Account: warnings (once their undo window has passed), posts or comments
  Wano hid, limits on the account, and appeal answers. Only the person's own,
  only decisions that stand (an undone one never shows; a reversed one shows
  as "we put it back").
- Uploads: videos that didn't finish uploading.
- Wano: the What's new announcements this person is meant to get (same
  audience and step-by-step reach as the feed card).
- A welcome note on day one, so a first-time user never sees an empty list.

Nothing here is written by other users, so nobody can push text into
someone's system list. Reading is free; "unread" is everything newer than the
last time the list was opened (users.system_seen_at).
"""

from datetime import datetime, timedelta
from typing import List, Optional

from bson import ObjectId

SWITCH = "system_inbox"
DAYS = 180
LIMIT = 50
UNREAD_MAX = 99
HIDE_KINDS = ("hide_post", "hide_comment", "limit")


def _now() -> datetime:
    return datetime.utcnow()


def _naive(dt):
    if isinstance(dt, datetime) and dt.tzinfo is not None:
        return dt.replace(tzinfo=None) - (dt.utcoffset() or timedelta(0))
    return dt


def _iso(dt) -> Optional[str]:
    return dt.isoformat() + "Z" if isinstance(dt, datetime) else None


def _item(id_, kind, title, text, at, to="none", ref=None, extra=None) -> dict:
    out = {"id": id_, "kind": kind, "title": (title or "")[:80], "text": (text or "")[:400],
           "at": _naive(at), "to": to, "ref": ref}
    if extra:
        out.update(extra)
    return out


async def _account(db, uid: ObjectId, since: datetime, now: datetime) -> List[dict]:
    from app.services.safe_mod import REASONS
    out = []
    async for w in db.warnings.find({"user": uid, "withdrawn": {"$ne": True}, "at": {"$gte": since},
                                     "visible_after": {"$lte": now}}).sort("at", -1).limit(LIMIT):
        a = await db.mod_actions.find_one({"_id": w.get("action")}, {"state": 1})
        if (a or {}).get("state") in ("undone", "reversed"):
            continue
        out.append(_item(f"w:{w['_id']}", "account", w.get("title") or "A warning about your account",
                         w.get("text") or REASONS.get(w.get("rule"), ""), w.get("at"), "notice", str(w["_id"]),
                         {"can_appeal": await db.appeals.find_one({"action": w.get("action")}, {"_id": 1}) is None,
                          "action_id": str(w.get("action"))}))
    async for a in db.mod_actions.find({"target_user": uid, "kind": {"$in": list(HIDE_KINDS)},
                                        "state": "done", "at": {"$gte": since},
                                        "$or": [{"undo_until": {"$exists": False}}, {"undo_until": {"$lte": now}}]}
                                       ).sort("at", -1).limit(LIMIT):
        why = REASONS.get(a.get("reason"), "")
        if a["kind"] == "hide_post":
            title, text = "We removed one of your posts", f"It broke a Wano rule: {why}." if why else ""
        elif a["kind"] == "hide_comment":
            title, text = "We hid one of your comments", f"It broke a Wano rule: {why}." if why else ""
        else:
            h = a.get("hours")
            title = f"Your account is limited for {h} hours" if isinstance(h, int) and h > 0 else "Your account is limited"
            text = f"Because of: {why}." if why else ""
        appealed = await db.appeals.find_one({"_id": a["_id"]}, {"_id": 1}) is not None
        out.append(_item(f"a:{a['_id']}", "account", title, text, a.get("undo_until") or a.get("at"), "appeal",
                         str(a["_id"]), {"can_appeal": not appealed, "action_id": str(a["_id"])}))
    async for p in db.appeals.find({"user": uid, "status": {"$in": ["upheld", "reversed"]},
                                    "decided_at": {"$gte": since}}).sort("decided_at", -1).limit(LIMIT):
        if p["status"] == "reversed":
            title, text = "Your appeal: you were right", "We looked again and undid our decision. Thanks for telling us."
        else:
            title, text = "Your appeal: we kept our decision", "We looked again and the decision stays."
        out.append(_item(f"p:{p['_id']}", "account", title, text, p.get("decided_at")))
    return out


async def _uploads(db, uid: ObjectId, since: datetime) -> List[dict]:
    out = []
    async for n in db.notifications.find({"recipient_id": uid, "type": "video_failed", "date": {"$gte": since}}
                                         ).sort("date", -1).limit(20):
        out.append(_item(f"u:{n['_id']}", "upload", "A video didn't finish uploading",
                         "Please try posting it again. Your other videos are fine.", n.get("date"), "my_profile"))
    return out


async def _wano(db, me: str, app_version: Optional[str]) -> List[dict]:
    from app.services import whats_new
    try:
        rows = await whats_new.recent(db, app_version, me)
    except Exception:
        return []
    return [_item(f"n:{r['id']}", "wano", r.get("title"), r.get("body"), r.get("at"), "whats_new", r["id"],
                  {"image": r.get("image"), "button": r.get("button") or "", "action": r.get("action") or "none"})
            for r in rows]


def _welcome(user: dict) -> Optional[dict]:
    at = user.get("created_at")
    if not isinstance(at, datetime):
        return None
    return _item("welcome", "wano", "Welcome to Wano",
                 "Culture over clicks. Follow creators from your country, post your first video, and say hi in the comments.",
                 at)


async def build(db, me: str, app_version: Optional[str] = None) -> dict:
    uid = ObjectId(me)
    user = await db.users.find_one({"_id": uid}, {"created_at": 1, "system_seen_at": 1}) or {}
    now = _now()
    since = now - timedelta(days=DAYS)
    items = await _account(db, uid, since, now) + await _uploads(db, uid, since) + await _wano(db, me, app_version)
    w = _welcome(user)
    if w and w["at"] >= since:
        items.append(w)
    items = [i for i in items if isinstance(i.get("at"), datetime) and i["at"] <= now]
    items.sort(key=lambda i: i["at"], reverse=True)
    items = items[:LIMIT]
    seen = _naive(user.get("system_seen_at"))
    # Never opened: only the newest counts, so a returning user isn't met with "37".
    unread = (sum(1 for i in items if i["at"] > seen) if isinstance(seen, datetime) else min(1, len(items)))
    for i in items:
        i["unread"] = (i["at"] > seen) if isinstance(seen, datetime) else i is items[0]
        i["at"] = _iso(i["at"])
    return {"items": items, "unread": min(unread, UNREAD_MAX), "latest": items[0] if items else None}


async def seen(db, me: str) -> dict:
    await db.users.update_one({"_id": ObjectId(me)}, {"$set": {"system_seen_at": _now()}})
    return {"ok": True}
