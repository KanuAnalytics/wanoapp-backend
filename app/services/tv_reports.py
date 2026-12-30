"""Monthly reports for the owners of films and series on Wano TV (Dec 2026).

Wano posts every title on Wano TV itself (filmmakers send their work; Wano's
team adds it in Admin > Wano TV). So the owner never logs in to upload: the team
types the owner's email on the title, and a title can't go Live without it
(tv_admin.problems). On the 1st of every month (from 06:00 UTC, 09:00 Kampala)
each owner gets an email with last month's numbers for their title.

Switch "tv_monthly_reports" (off until turned on in Admin > Features).

Numbers, all from real viewing:
- plays: tv_title_daily, which already counts a viewer once per title per day
  and caps logged-out plays from one network (tv_popularity), so an owner can't
  inflate their own report by replaying or by cycling devices;
- watched to the end, average time watched and where viewers stop:
  tv_playback_sessions, one person's sessions on one day merged into one;
- added to My list: tv_list.added_at;
- countries: only from Dec 2026 (when playback started recording them), and
  only countries with at least COUNTRY_MIN different viewers, so no viewer can
  be picked out. Viewers are never named.

Sending: each title gets exactly one report per month. The month's slot is
claimed in tv_monthly_reports (unique _id "<title>:<YYYY-MM>") before the email
goes out, so two servers or a restart can't send it twice. A failed send is
retried on later runs, up to MAX_ATTEMPTS. Titles without a valid owner email
are listed in the admin page so the team can fill them in.
"""

import asyncio
import calendar
import logging
import re
from datetime import datetime, timedelta
from html import escape
from typing import Optional

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.services.email_safety import SAFETY_LINE_HTML, SAFETY_LINE_TEXT

logger = logging.getLogger(__name__)

SWITCH = "tv_monthly_reports"
SEND_HOUR_UTC = 6
MAX_ATTEMPTS = 5
COUNTRY_MIN = 20
REPLY_TO = "mailer@wanoafrica.com"
_YM = re.compile(r"^(\d{4})-(\d{2})$")


# ---------------------------------------------------------------- helpers

async def on(db) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, SWITCH)


async def viewer_country(db, user_id: Optional[str], header: Optional[str]) -> str:
    """The viewer's 2-letter country: their account's country, else Cloudflare's guess."""
    if user_id and ObjectId.is_valid(user_id):
        u = await db.users.find_one({"_id": ObjectId(user_id)}, {"localization": 1})
        from app.services.business import country_of
        c = country_of(u or {})
        if c:
            return c
    h = (header or "").strip().upper()
    return h if re.fullmatch(r"[A-Z]{2}", h) and h not in ("XX", "T1") else ""


def month_of(ym: str) -> tuple:
    m = _YM.match(ym or "")
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise ValueError("Month looks like 2026-11")
    y, mo = int(m.group(1)), int(m.group(2))
    start = datetime(y, mo, 1)
    end = datetime(y + (mo == 12), mo % 12 + 1, 1)
    return start, end


def previous_month(now: datetime) -> str:
    first = datetime(now.year, now.month, 1)
    last = first - timedelta(days=1)
    return f"{last.year}-{last.month:02d}"


def month_name(ym: str) -> str:
    y, m = ym.split("-")
    return f"{calendar.month_name[int(m)]} {y}"


def _pct(a, b) -> Optional[int]:
    return round(100 * a / b) if b else None


def _change(now_v, before_v) -> Optional[int]:
    if not before_v:
        return None
    return round(100 * (now_v - before_v) / before_v)


# ---------------------------------------------------------------- numbers

async def _plays(db, tid, start, end) -> int:
    r = [x async for x in db.tv_title_daily.aggregate([
        {"$match": {"title_id": tid, "day": {"$gte": start, "$lt": end}}},
        {"$group": {"_id": None, "n": {"$sum": "$plays"}}}])]
    return int(r[0]["n"]) if r else 0


async def _watching(db, tid, start, end) -> dict:
    """Finish rate, average time and drop-off from playback sessions, one per viewer per day."""
    rows = [x async for x in db.tv_playback_sessions.aggregate([
        {"$match": {"title_id": tid, "trailer": {"$ne": True}, "started": 1, "created_at": {"$gte": start, "$lt": end}}},
        {"$group": {"_id": {"v": "$viewer", "d": {"$dateToString": {"format": "%Y-%m-%d", "date": "$created_at"}}},
                    "position": {"$max": "$position"}, "duration": {"$max": "$duration"},
                    "completed": {"$max": "$completed"}, "country": {"$max": "$country"}}}])]
    n = len(rows)
    out = {"sessions": n, "finished": 0, "avg_minutes": None, "reached": {"25": None, "50": None, "75": None, "end": None},
           "countries": []}
    if not n:
        return out
    ratio = lambda r: 1.0 if r.get("completed") else (min(1.0, r["position"] / r["duration"]) if r.get("duration") else 0.0)
    fin = sum(1 for r in rows if r.get("completed") or ratio(r) >= 0.95)
    out["finished"] = fin
    out["avg_minutes"] = round(sum(float(r.get("position") or 0) for r in rows) / n / 60)
    for k, cut in (("25", .25), ("50", .5), ("75", .75)):
        out["reached"][k] = _pct(sum(1 for r in rows if ratio(r) >= cut), n)
    out["reached"]["end"] = _pct(fin, n)
    viewers_by_country: dict = {}
    for r in rows:
        c = r.get("country") or ""
        if c:
            viewers_by_country.setdefault(c, set()).add(r["_id"]["v"])
    out["countries"] = [c for c, v in sorted(viewers_by_country.items(), key=lambda kv: -len(kv[1]))
                        if len(v) >= COUNTRY_MIN][:6]
    return out


async def build(db, title: dict, ym: str) -> dict:
    start, end = month_of(ym)
    pstart, pend = month_of(previous_month(start))
    tid = title["_id"]
    plays = await _plays(db, tid, start, end)
    before = await _plays(db, tid, pstart, pend)
    w = await _watching(db, tid, start, end)
    wb = await _watching(db, tid, pstart, pend)
    lists = await db.tv_list.count_documents({"title_id": tid, "added_at": {"$gte": start, "$lt": end}})
    lists_before = await db.tv_list.count_documents({"title_id": tid, "added_at": {"$gte": pstart, "$lt": pend}})
    total = await _plays(db, tid, datetime(2000, 1, 1), end)
    finish = _pct(w["finished"], w["sessions"])
    finish_before = _pct(wb["finished"], wb["sessions"])
    return {"title_id": str(tid), "title": title.get("title") or "", "rating": title.get("age_rating") or "",
            "month": ym, "month_name": month_name(ym), "plays": plays, "plays_change": _change(plays, before),
            "finish_pct": finish, "finish_before": finish_before, "avg_minutes": w["avg_minutes"],
            "duration_minutes": title.get("duration_minutes") or None, "reached": w["reached"],
            "my_list": lists, "my_list_change": lists - lists_before if lists_before or lists else 0,
            "total_plays": total, "countries": w["countries"], "tip": tip(plays, w)}


def tip(plays: int, w: dict) -> str:
    """One honest, useful line. Never a cold zero."""
    r = w["reached"]
    if plays == 0:
        return ("Nobody watched this month. Wano can feature it again, share a clip of it on the feed, or add "
                "subtitles in another language. Reply to this email and we'll plan it together.")
    if r["25"] is not None and r["25"] < 60:
        return "Most people who leave do it in the first quarter. A short clip of the opening on Wano could bring in viewers who stay."
    if r["end"] is not None and r["end"] >= 50:
        return "More than half the people who started watched to the end. That's a strong sign: share it with your audience."
    return "Subtitles in French or Swahili help a film reach viewers across more of Africa. Reply if you'd like to send some."


# ---------------------------------------------------------------- email

COUNTRY_NAMES = {"UG": "Uganda", "KE": "Kenya", "TZ": "Tanzania", "NG": "Nigeria", "GH": "Ghana", "CD": "DR Congo",
                 "CI": "Côte d'Ivoire", "SN": "Senegal", "CM": "Cameroon", "RW": "Rwanda", "ZA": "South Africa",
                 "JM": "Jamaica", "GB": "United Kingdom", "US": "United States", "CA": "Canada", "AO": "Angola",
                 "ET": "Ethiopia", "SS": "South Sudan", "ZM": "Zambia", "BI": "Burundi"}


def render(rep: dict, owner_name: str = "") -> tuple:
    t = rep["title"]
    subj = f"{t}: your Wano TV report for {rep['month_name']}"
    num = lambda v, suf="": "—" if v is None else f"{v:,}{suf}"
    chg = lambda v: "" if v is None else (f"+{v}% vs the month before" if v >= 0 else f"{v}% vs the month before")
    fin_line = ("" if rep["finish_pct"] is None or rep["finish_before"] is None
                else f"{rep['finish_before']}% the month before")
    hello = f"Hello {owner_name}," if owner_name else "Hello,"
    countries = ", ".join(COUNTRY_NAMES.get(c, c) for c in rep["countries"])
    reached = rep["reached"]
    lines = [hello, "", f"Here is how {t} did on Wano TV in {rep['month_name']}.", "",
             f"Plays: {num(rep['plays'])} {chg(rep['plays_change'])}".rstrip(),
             f"Watched to the end: {num(rep['finish_pct'], '%')}" + (f" ({fin_line})" if fin_line else ""),
             f"Average time watched: {num(rep['avg_minutes'], ' min')}",
             f"Added to My list: {num(rep['my_list'])}",
             f"All plays since it came to Wano TV: {num(rep['total_plays'])}"]
    if countries:
        lines.append(f"Top countries: {countries}")
    if any(v is not None for v in reached.values()):
        lines.append("Still watching at 25% / 50% / 75% / the end: " +
                     " / ".join(num(reached[k], "%") for k in ("25", "50", "75", "end")))
    lines += ["", rep["tip"], "",
              "How we count: real plays only. One person watching more than once in a day counts once.",
              "Questions, or a new email for these reports? Just reply to this email.", "", "The Wano TV team", "",
              SAFETY_LINE_TEXT]
    text = "\n".join(lines)

    def kpi(v, label, sub=""):
        return (f'<td style="width:50%;padding:6px"><div style="background:#F4F5F5;border-radius:12px;padding:12px">'
                f'<div style="font-size:22px;font-weight:800;color:#0E1111">{escape(v)}</div>'
                f'<div style="font-size:12px;color:#5B6166">{escape(label)}</div>'
                f'<div style="font-size:12px;font-weight:700;color:#176C4B">{escape(sub)}</div></div></td>')

    bars = ""
    if any(v is not None for v in reached.values()):
        cells = "".join(
            f'<td style="vertical-align:bottom;text-align:center;padding:0 3px">'
            f'<div style="height:{max(4, int(0.6 * (reached[k] or 0)))}px;background:{"#1C845C" if k == "end" else "#73BD8C"};border-radius:4px 4px 1px 1px"></div>'
            f'<div style="font-size:11px;color:#5B6166;padding-top:4px">{lab}<br><b style="color:#0E1111">{num(reached[k], "%")}</b></div></td>'
            for k, lab in (("25", "25%"), ("50", "50%"), ("75", "75%"), ("end", "End")))
        bars = (f'<p style="font-size:13px;font-weight:700;color:#5B6166;margin:18px 0 6px">Still watching at each point</p>'
                f'<table role="presentation" style="width:100%;border-collapse:collapse;height:90px"><tr>{cells}</tr></table>')
    html = f"""<!doctype html><html><body style="margin:0;background:#ffffff">
<div style="max-width:560px;margin:0 auto;padding:24px 20px;font-family:Arial,Helvetica,sans-serif;color:#0E1111;line-height:1.5">
<div style="font-weight:900;letter-spacing:1px;font-size:18px"><span style="color:#B08A00">WANO</span> <span style="color:#D2552A">TV</span></div>
<p style="font-size:12px;font-weight:800;letter-spacing:.8px;color:#176C4B;margin:18px 0 4px">MONTHLY REPORT · {escape(rep['month_name']).upper()}</p>
<h1 style="font-size:22px;margin:0 0 4px">{escape(t)}</h1>
<p style="margin:0 0 14px;color:#5B6166;font-size:13px">{('Rated ' + escape(rep['rating'])) if rep['rating'] else ''}</p>
<p style="margin:0 0 10px">{escape(hello)}</p>
<table role="presentation" style="width:100%;border-collapse:collapse"><tr>
{kpi(num(rep['plays']), 'Plays', chg(rep['plays_change']))}{kpi(num(rep['finish_pct'], '%'), 'Watched to the end', fin_line)}
</tr><tr>{kpi(num(rep['avg_minutes'], ' min'), 'Average time watched')}{kpi(num(rep['my_list']), 'Added to My list')}</tr></table>
{bars}
<p style="margin:18px 0 6px"><b>All plays since it came to Wano TV:</b> {num(rep['total_plays'])}</p>
{f'<p style="margin:0 0 6px"><b>Top countries:</b> {escape(countries)}</p>' if countries else ''}
<p style="margin:16px 0;padding:12px 14px;border-radius:12px;background:#EAF6F0">{escape(rep['tip'])}</p>
<p style="font-size:12px;color:#5B6166">How we count: real plays only. One person watching more than once in a day counts once.
Viewers are never named. Questions, or a new email for these reports? Just reply to this email.</p>
<p>The Wano TV team</p>{SAFETY_LINE_HTML}</div></body></html>"""
    return subj, text, html


async def _deliver(to: str, subject: str, text: str, html: str) -> bool:
    from app.services.email_service import email_service
    if not getattr(email_service, "is_configured", False):
        logger.warning("tv report: SendGrid not configured")
        return False
    from sendgrid.helpers.mail import Mail, To, Content, ReplyTo, Category
    mail = Mail(email_service.from_email, To(to), subject)
    mail.add_content(Content("text/plain", text))
    mail.add_content(Content("text/html", html))
    mail.reply_to = ReplyTo(REPLY_TO, "Wano TV")
    mail.add_category(Category("tv_monthly_report"))
    try:
        r = await asyncio.to_thread(email_service.sg.send, mail)
        return 200 <= int(getattr(r, "status_code", 0)) < 300
    except Exception:
        logger.warning("tv report email did not send")
        return False


# ---------------------------------------------------------------- owners

async def autofill_owners(db) -> int:
    """Fill a title's owner email from the filmmaker's submission: by its WTV reference,
    or when exactly one licensed/published submission has the same film title.
    Never overwrites an email the team typed."""
    from app.services.tv_admin import clean_email
    n = 0
    async for t in db.tv_titles.find({"$or": [{"owner_email": {"$in": [None, ""]}}, {"owner_email": {"$exists": False}}]},
                                     {"title": 1, "submission_ref": 1}):
        sub = None
        if t.get("submission_ref"):
            sub = await db.film_submissions.find_one({"_id": t["submission_ref"]}, {"email": 1, "full_name": 1, "film_title": 1})
        elif t.get("title"):
            rx = {"$regex": f"^{re.escape(t['title'].strip())}$", "$options": "i"}
            subs = await db.film_submissions.find({"film_title": rx, "status": {"$in": ["licensed", "published"]}},
                                                  {"email": 1, "full_name": 1}).to_list(2)
            sub = subs[0] if len(subs) == 1 else None
        email = clean_email((sub or {}).get("email"))
        if email:
            upd = {"owner_email": email, "owner_source": "submission", "owner_set_at": datetime.utcnow()}
            if sub.get("full_name"):
                upd["owner_name"] = str(sub["full_name"])[:120]
            if not t.get("submission_ref"):
                upd["submission_ref"] = sub["_id"]
            await db.tv_titles.update_one({"_id": t["_id"], "$or": [{"owner_email": {"$in": [None, ""]}},
                                                                   {"owner_email": {"$exists": False}}]}, {"$set": upd})
            n += 1
    return n


async def owners(db) -> dict:
    """Admin view: every live or coming-soon title, its owner email and its last report."""
    from app.services.tv_admin import clean_email, status_of
    rows = []
    async for t in db.tv_titles.find({}, {"title": 1, "status": 1, "is_active": 1, "owner_email": 1, "owner_name": 1,
                                          "owner_source": 1, "submission_ref": 1}).sort("title", 1):
        last = await db.tv_monthly_reports.find({"title_id": t["_id"]}).sort("month", -1).limit(1).to_list(1)
        rows.append({"id": str(t["_id"]), "title": t.get("title"), "status": status_of(t),
                     "owner_email": t.get("owner_email") or "", "owner_name": t.get("owner_name") or "",
                     "owner_source": t.get("owner_source") or ("team" if t.get("owner_email") else ""),
                     "submission_ref": t.get("submission_ref") or "", "ok": bool(clean_email(t.get("owner_email"))),
                     "last": ({"month": last[0]["month"], "state": last[0]["state"], "to": last[0].get("to"),
                               "at": last[0].get("sent_at")} if last else None)})
    missing = [r for r in rows if not r["ok"] and r["status"] == "live"]
    return {"on": await on(db), "rows": rows, "missing_live": len(missing), "next_month": previous_month(datetime.utcnow())}


# ---------------------------------------------------------------- sending

async def send_one(db, title: dict, ym: str, to: Optional[str] = None, test: bool = False) -> dict:
    """One title's report for one month. A test goes to `to` and claims nothing."""
    from app.services.tv_admin import clean_email
    rep = await build(db, title, ym)
    subject, text, html = render(rep, title.get("owner_name") or "")
    if test:
        dest = clean_email(to)
        if not dest:
            return {"sent": False, "reason": "No email to send the test to"}
        ok = await _deliver(dest, "[Test] " + subject, text, html)
        return {"sent": ok, "to": dest, "report": rep}
    dest = clean_email(title.get("owner_email"))
    if not dest:
        return {"sent": False, "reason": "No owner email"}
    key = f"{title['_id']}:{ym}"
    try:
        await db.tv_monthly_reports.insert_one({"_id": key, "title_id": title["_id"], "month": ym, "state": "sending",
                                                "attempts": 1, "to": dest, "claimed_at": datetime.utcnow()})
    except DuplicateKeyError:
        prev = await db.tv_monthly_reports.find_one_and_update(
            {"_id": key, "state": "failed", "attempts": {"$lt": MAX_ATTEMPTS}},
            {"$set": {"state": "sending", "to": dest, "claimed_at": datetime.utcnow()}, "$inc": {"attempts": 1}})
        if not prev:
            return {"sent": False, "reason": "Already sent (or being sent) for this month"}
    ok = await _deliver(dest, subject, text, html)
    await db.tv_monthly_reports.update_one({"_id": key}, {"$set": {
        "state": "sent" if ok else "failed", "sent_at": datetime.utcnow() if ok else None,
        "numbers": {k: rep[k] for k in ("plays", "finish_pct", "avg_minutes", "my_list", "total_plays")}}})
    return {"sent": ok, "to": dest}


async def run(db, now: Optional[datetime] = None, force: bool = False) -> dict:
    """Send last month's reports. Normally from the 1st of the month at SEND_HOUR_UTC;
    later in the month it catches up anything not sent yet (a server that was down)."""
    out = {"month": None, "sent": 0, "failed": 0, "skipped": 0, "missing_owner": 0, "autofilled": 0}
    if not await on(db):
        return out
    now = now or datetime.utcnow()
    if not force and now.day == 1 and now.hour < SEND_HOUR_UTC:
        return out
    ym = previous_month(now)
    out["month"] = ym
    out["autofilled"] = await autofill_owners(db)
    start, end = month_of(ym)
    played = set(await db.tv_title_daily.distinct("title_id", {"day": {"$gte": start, "$lt": end}}))
    async for t in db.tv_titles.find({"$or": [{"is_active": True}, {"_id": {"$in": list(played)}}]}):
        from app.services.tv_admin import clean_email
        if not clean_email(t.get("owner_email")):
            out["missing_owner"] += 1
            continue
        if await db.tv_monthly_reports.find_one({"_id": f"{t['_id']}:{ym}", "$or": [
                {"state": {"$in": ["sent", "sending"]}}, {"attempts": {"$gte": MAX_ATTEMPTS}}]}, {"_id": 1}):
            out["skipped"] += 1
            continue
        r = await send_one(db, t, ym)
        out["sent" if r.get("sent") else ("failed" if r.get("reason") is None else "skipped")] += 1
    if out["sent"] or out["failed"] or out["missing_owner"]:
        logger.info("tv monthly reports %s", out)
    return out


async def ensure_indexes(db) -> None:
    await db.tv_monthly_reports.create_index([("title_id", 1), ("month", -1)])


class TvReportsLoop:
    def __init__(self):
        self._task: Optional[asyncio.Task] = None

    async def _run(self):
        from app.core.database import get_database
        while True:
            try:
                await run(get_database())
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("tv monthly reports failed")
            await asyncio.sleep(3600)

    def start(self):
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            self._task = None


tv_reports_loop = TvReportsLoop()
