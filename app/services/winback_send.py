"""Win-back sending (Dec 2026): one email and one push, ever, to people who left.

Both are OFF until their switch is on ("winback_email", "winback_push"), and
then go out step by step: 1% of the people they're for, then 10%, then
everyone, a step at a time from Admin (never back up a step).

The email ("The Wano Team", replies to the Wano mailer inbox):
- only to people away 2+ weeks (no app open, post or comment for 14 days),
  accounts older than 14 days, a real address, not staff, not known under-18s,
  never to anyone who unsubscribed (a one-tap link in every email, plus the
  List-Unsubscribe header mail apps show as "Unsubscribe");
- once per person ever, claimed before sending so two servers never double up;
- in their daytime (9:00-20:00 where they live), at most PER_RUN per 10 minutes.

The push ("Wano got faster"):
- only to people away 15 days to 6 months with the app still installed (a
  push token), "new posts" notifications not turned off, not staff;
- once per person ever, in their evening, outside quiet hours, and it uses
  the day's "new_posts" budget so it never adds to a busy day.

Nothing here promises money or asks for a password or code.
"""

import asyncio
import hashlib
import hmac
import logging
import re
from datetime import datetime, timedelta
from html import escape
from typing import Optional

from bson import ObjectId
from fastapi import HTTPException

from app.services.email_safety import SAFETY_LINE_TEXT
from app.core.config import settings

logger = logging.getLogger(__name__)

EMAIL_SWITCH, PUSH_SWITCH = "winback_email", "winback_push"
STEPS = (0, 1, 10, 100)
AWAY_EMAIL = timedelta(days=14)
PUSH_AWAY_MIN, PUSH_AWAY_MAX = timedelta(days=15), timedelta(days=182)
PER_RUN = 150
DAY_FROM, DAY_TO = 9, 20        # email: local hours [from, to)
EVE_FROM, EVE_TO = 18, 21       # push: local hours [from, to)
REPLY_TO = "mailer@wanoafrica.com"
SUBJECT = "Wano is back, and it's a lot better"
PUSH_TITLE = "Wano got faster"
PUSH_BODY = "Videos start right away now and use less data. Come see what's new."
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[a-z]{2,}$", re.I)
_FAKE_DOMAINS = ("example.com", "example.org", "test.com", "wano.test", "privaterelay.appleid.com.invalid")


def _now() -> datetime:
    return datetime.utcnow()


# ------------------------------------------------------------------ switches & steps
async def _switch(db, key: str) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, key)


async def step(db, kind: str) -> int:
    d = await db.winback_settings.find_one({"_id": kind}) or {}
    p = d.get("percent")
    return p if p in STEPS else 0


async def set_step(db, kind: str, wanted: int, admin: str) -> int:
    if kind not in ("email", "push") or wanted not in STEPS:
        raise HTTPException(400, "Pick 1%, 10% or everyone")
    cur = await step(db, kind)
    if wanted < cur:
        raise HTTPException(400, "Steps only go up (it already went to more people)")
    if wanted > cur and STEPS.index(wanted) != STEPS.index(cur) + 1:
        raise HTTPException(400, "One step at a time: 1%, then 10%, then everyone")
    await db.winback_settings.update_one({"_id": kind}, {"$set": {"percent": wanted, "by": admin, "at": _now()}},
                                         upsert=True)
    return wanted


def _bucket(uid, kind: str) -> int:
    return int(hashlib.sha1(f"{uid}:winback_{kind}".encode()).hexdigest()[:8], 16) % 100


# ------------------------------------------------------------------ unsubscribe
def _sig(uid: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"unsub:{uid}".encode(), hashlib.sha256).hexdigest()[:20]


def unsub_token(uid) -> str:
    return f"{uid}.{_sig(str(uid))}"


def unsub_link(uid) -> str:
    from app.routes.share import _server_base
    return f"{_server_base()}/unsubscribe/{unsub_token(uid)}"


async def unsubscribe(db, token: str) -> bool:
    if not isinstance(token, str) or "." not in token or len(token) > 80:
        return False
    uid, sig = token.split(".", 1)
    if not ObjectId.is_valid(uid) or not hmac.compare_digest(sig, _sig(uid)):
        return False
    await db.users.update_one({"_id": ObjectId(uid)}, {"$set": {"email_optout": True, "email_optout_at": _now()}})
    await db.winback_stats.update_one({"_id": "email"}, {"$inc": {"unsubscribed": 1}}, upsert=True)
    return True


# ------------------------------------------------------------------ who
def _real_email(e) -> bool:
    if not isinstance(e, str) or not _EMAIL_RE.match(e.strip()):
        return False
    return not e.strip().lower().endswith(_FAKE_DOMAINS)


def _first_name(u: dict) -> str:
    for k in ("display_name", "username"):
        v = u.get(k)
        if isinstance(v, str) and v.strip():
            w = re.sub(r"[^\w'\-]", "", v.strip().split()[0], flags=re.UNICODE)[:30]
            if w and not w.isdigit():
                return w[:1].upper() + w[1:]
    return "there"


async def _away(db, u: dict, now: datetime, gap: timedelta) -> Optional[datetime]:
    """When they were last here (None = never seen), or False when they've been here within `gap`."""
    from app.services.winback import _last_activity, _naive
    seen = [d for d in (_naive(u.get("last_open")), await _last_activity(db, u["_id"])) if isinstance(d, datetime)]
    last = max(seen) if seen else None
    if last is not None and last > now - gap:
        return False
    return last


# ------------------------------------------------------------------ the email
def email_parts(u: dict) -> tuple:
    from app.routes.share import _base
    name = escape(_first_name(u))
    store = f"{_base()}/app"
    unsub = unsub_link(u["_id"])
    points = [
        "Videos start the moment you open the app, and Wano uses far less data.",
        "Show me: miss home? Ask a creator to film the place you miss, and get the video back.",
        "Find friends: see which of your contacts are already on Wano. Your contacts are never saved or shared.",
        "Wano TV: African films and series.",
        "Challenges, badges and the leaderboard put your posts in front of more people.",
    ]
    text = (f"Hi {_first_name(u)},\n\n"
            "You joined Wano a while ago, and we'll be honest: back then the app was slow, videos took too long to "
            "start, and we didn't give you a good enough reason to stay.\n\n"
            "We've spent this year fixing that. Here's what's different now:\n\n"
            + "".join(f"- {p}\n" for p in points) +
            "\nWano is still what it was meant to be: a home for Africa and the diaspora. Home, wherever you are.\n\n"
            f"If you still have Wano, update it from the Play Store or App Store. If not, it's free here: {store}\n\n"
            "We'd love to see you back. And if something still isn't right, just reply to this email. "
            "A real person reads every one.\n\nThe Wano Team\n\n"
            "Wano will never ask for your password or a code by email.\n"
            f"{SAFETY_LINE_TEXT}\n"
            f"Don't want emails like this? Unsubscribe: {unsub}\n")
    lis = "".join(f'<li style="margin:0 0 8px">{escape(p)}</li>' for p in points)
    html = f"""<!doctype html><html><body style="margin:0;background:#f4f6f5">
<div style="max-width:560px;margin:0 auto;padding:28px 22px;font-family:Arial,Helvetica,sans-serif;color:#111;font-size:16px;line-height:1.5">
<p style="margin:0 0 18px;font-size:22px;font-weight:bold;color:#176C4B">Wano</p>
<p>Hi {name},</p>
<p>You joined Wano a while ago, and we'll be honest: back then the app was slow, videos took too long to start, and we didn't give you a good enough reason to stay.</p>
<p>We've spent this year fixing that. Here's what's different now:</p>
<ul style="padding-left:20px">{lis}</ul>
<p>Wano is still what it was meant to be: a home for Africa and the diaspora. Home, wherever you are.</p>
<p style="text-align:center;margin:26px 0"><a href="{escape(store)}" style="background:#176C4B;color:#fff;text-decoration:none;font-weight:bold;padding:14px 28px;border-radius:28px;display:inline-block">Open Wano</a></p>
<p>If you still have Wano, update it from the Play Store or App Store first.</p>
<p>We'd love to see you back. And if something still isn't right, just reply to this email. A real person reads every one.</p>
<p>The Wano Team</p>
<hr style="border:none;border-top:1px solid #ddd;margin:26px 0">
<p style="font-size:12px;color:#777">Wano will never ask for your password or a code by email.<br>
Wano will never ask you for money, and only emails you from @wanoafrica.com. Not sure a message is from us? See <a href="https://wanoafrica.com/scam-warning" style="color:#777">wanoafrica.com/scam-warning</a><br>
Don't want emails like this? <a href="{escape(unsub)}" style="color:#777">Unsubscribe</a></p>
</div></body></html>"""
    return SUBJECT, text, html, unsub


async def _send_email(u: dict) -> bool:
    from app.services.email_service import email_service
    if not getattr(email_service, "is_configured", False):
        return False
    from sendgrid.helpers.mail import Mail, To, Content, ReplyTo, Header, Category
    subject, text, html, unsub = email_parts(u)
    mail = Mail(email_service.from_email, To(u["email"].strip()), subject)
    mail.add_content(Content("text/plain", text))
    mail.add_content(Content("text/html", html))
    mail.reply_to = ReplyTo(REPLY_TO, "The Wano Team")
    mail.add_header(Header("List-Unsubscribe", f"<{unsub}>, <mailto:{REPLY_TO}?subject=unsubscribe>"))
    mail.add_header(Header("List-Unsubscribe-Post", "List-Unsubscribe=One-Click"))
    mail.add_category(Category("winback"))
    try:
        r = await asyncio.to_thread(email_service.sg.send, mail)
        return 200 <= int(getattr(r, "status_code", 0)) < 300
    except Exception:
        logger.warning("win-back email did not send")
        return False


async def email_run(db, now: Optional[datetime] = None) -> dict:
    out = {"checked": 0, "sent": 0}
    if not await _switch(db, EMAIL_SWITCH):
        return out
    pct = await step(db, "email")
    if pct <= 0:
        return out
    now = now or _now()
    from app.services import growth_notifications as gn, home_ground, staff
    from datetime import timezone
    aware = now.replace(tzinfo=timezone.utc)
    q = {"is_active": {"$ne": False}, "email": {"$type": "string"}, "email_optout": {"$ne": True},
         "winback_email_at": {"$exists": False}, "created_at": {"$lte": now - AWAY_EMAIL},
         "$or": [{"last_open": {"$exists": False}}, {"last_open": {"$lte": now - AWAY_EMAIL}}]}
    proj = {"email": 1, "display_name": 1, "username": 1, "last_open": 1, "localization": 1, "user_type": 1,
            "staff_role": 1, "date_of_birth": 1}
    async for u in db.users.find(q, proj).limit(PER_RUN * 20):
        if out["sent"] >= PER_RUN:
            break
        out["checked"] += 1
        if _bucket(u["_id"], "email") >= pct or staff.is_staff(u) or home_ground.is_minor(u, now) \
                or not _real_email(u.get("email")):
            continue
        if not (DAY_FROM <= gn._local(u, aware).hour < DAY_TO):
            continue
        if await _away(db, u, now, AWAY_EMAIL) is False:
            continue
        r = await db.users.update_one({"_id": u["_id"], "winback_email_at": {"$exists": False}},
                                      {"$set": {"winback_email_at": now}})
        if not r.modified_count:
            continue
        ok = await _send_email(u)
        await db.winback_stats.update_one({"_id": "email"}, {"$inc": {"sent" if ok else "failed": 1}}, upsert=True)
        out["sent"] += 1 if ok else 0
    return out


async def test_email(db, admin_id: str) -> dict:
    """Sends the real email to the admin asking (their own address), any time."""
    u = await db.users.find_one({"_id": ObjectId(admin_id)}, {"email": 1, "display_name": 1, "username": 1})
    if not u or not _real_email(u.get("email")):
        raise HTTPException(400, "Your admin account has no email address to send the test to")
    ok = await _send_email(u)
    return {"sent": ok, "to": u["email"]}


# ------------------------------------------------------------------ the push
async def push_run(db, now: Optional[datetime] = None) -> dict:
    out = {"checked": 0, "sent": 0}
    if not await _switch(db, PUSH_SWITCH):
        return out
    pct = await step(db, "push")
    if pct <= 0:
        return out
    now = now or _now()
    from datetime import timezone
    from app.services import growth_notifications as gn, staff
    aware = now.replace(tzinfo=timezone.utc)
    q = {"is_active": {"$ne": False}, "expo_push_tokens.0": {"$exists": True}, "winback_push_at": {"$exists": False},
         "created_at": {"$lte": now - PUSH_AWAY_MIN},
         "$or": [{"last_open": {"$exists": False}}, {"last_open": {"$lte": now - PUSH_AWAY_MIN, "$gte": now - PUSH_AWAY_MAX}}]}
    proj = {"expo_push_tokens": 1, "localization": 1, "notification_prefs": 1, "last_open": 1, "user_type": 1,
            "staff_role": 1, "created_at": 1}
    async for u in db.users.find(q, proj).limit(PER_RUN * 20):
        if out["sent"] >= PER_RUN * 3:
            break
        out["checked"] += 1
        if _bucket(u["_id"], "push") >= pct or staff.is_staff(u) or not gn._prefs(u)["new_posts"] or not gn._tokens(u):
            continue
        h = gn._local(u, aware).hour
        if not (EVE_FROM <= h < EVE_TO) or gn._quiet(u, aware):
            continue
        last = await _away(db, u, now, PUSH_AWAY_MIN)
        if last is False:
            continue
        # never seen at all: only if the account itself is under 6 months old (the token is likely still alive)
        if last is None:
            made = u.get("created_at")
            made = made.replace(tzinfo=None) if isinstance(made, datetime) and made.tzinfo else made
            if not isinstance(made, datetime) or made < now - PUSH_AWAY_MAX:
                continue
        elif last < now - PUSH_AWAY_MAX:
            continue
        r = await db.users.update_one({"_id": u["_id"], "winback_push_at": {"$exists": False}},
                                      {"$set": {"winback_push_at": now}})
        if not r.modified_count:
            continue
        if not await gn._take_budget(db, u, aware, "new_posts", gn.NEW_POSTS_PER_DAY):
            continue
        msgs = [{"to": t, "title": PUSH_TITLE, "body": PUSH_BODY, "data": {"screen": "feed", "type": "winback"},
                 "sound": "default"} for t in gn._tokens(u)]
        ok = bool(msgs) and await gn._send_batch(msgs)
        await db.winback_stats.update_one({"_id": "push"}, {"$inc": {"sent" if ok else "failed": 1}}, upsert=True)
        out["sent"] += 1 if ok else 0
    return out


# ------------------------------------------------------------------ admin
async def status(db) -> dict:
    from app.services import creator_push
    st = {d["_id"]: d async for d in db.winback_stats.find({})}
    opened = await db.users.count_documents({"winback_email_at": {"$exists": True}, "returned_at": {"$exists": True},
                                             "$expr": {"$gte": ["$returned_at", "$winback_email_at"]}})
    pushed_back = await db.users.count_documents({"winback_push_at": {"$exists": True}, "returned_at": {"$exists": True},
                                                  "$expr": {"$gte": ["$returned_at", "$winback_push_at"]}})
    return {
        "email": {"on": await creator_push.on(db, EMAIL_SWITCH), "percent": await step(db, "email"),
                  "sent": int((st.get("email") or {}).get("sent") or 0),
                  "failed": int((st.get("email") or {}).get("failed") or 0),
                  "unsubscribed": int((st.get("email") or {}).get("unsubscribed") or 0),
                  "came_back": opened, "reply_to": REPLY_TO, "subject": SUBJECT},
        "push": {"on": await creator_push.on(db, PUSH_SWITCH), "percent": await step(db, "push"),
                 "sent": int((st.get("push") or {}).get("sent") or 0),
                 "failed": int((st.get("push") or {}).get("failed") or 0),
                 "came_back": pushed_back, "title": PUSH_TITLE, "body": PUSH_BODY},
    }
