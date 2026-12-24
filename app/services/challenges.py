"""
Weekly challenges: a hashtag, a time window (max MAX_DAYS), an optional points
prize. Entries are public posts with the hashtag made inside the window; a
creator's best post is their entry. Score (same signals as the leaderboard):

    views + 2 x finished + 3 x likes + 5 x comments + 8 x shares

An hour after a challenge ends the top 3 get a challenge_top3 badge (announced
like other badges) and the prize points, once.
"""

import re
from datetime import datetime, timedelta, timezone
from typing import List

from bson import ObjectId

from app.services.creators import _showable

MAX_DAYS = 14
SPONSOR_SWITCH = "challenge_sponsor"
TOP = 3
FINISH_DELAY = timedelta(hours=1)
SCAN = 5000
HASHTAG = re.compile(r"^#?([A-Za-z0-9_]{2,40})$")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def _num(v) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v > 0 else 0.0


def state(ch: dict, now: datetime) -> str:
    now = _naive(now)
    if now < ch["starts_at"]:
        return "upcoming"
    return "live" if now < ch["ends_at"] else "ended"


def public(ch: dict, now: datetime) -> dict:
    out = {"id": str(ch["_id"]), "hashtag": ch["hashtag"], "title": ch["title"],
           "description": ch.get("description", ""), "starts_at": ch["starts_at"], "ends_at": ch["ends_at"],
           "prize_points": ch.get("prize_points", 0), "state": state(ch, now)}
    look = ch.get("look") or {}
    if look:
        # challenge_plus (app 2.3.60): older apps ignore these fields.
        out.update({"cover": look.get("cover"), "cover_small": look.get("cover_small"),
                    "cover_alt": look.get("alt") or "", "example_video": look.get("example_video"),
                    "sound_id": look.get("sound_id"), "discover": bool(look.get("discover"))})
    return out


def clean_sponsor(body: dict) -> dict:
    """Sponsored challenges: a brand name, its logo, the prize in plain words and who pays it.
    Betting, loans, crypto and adult brands are never accepted (staff decide; the words are checked too)."""
    from fastapi import HTTPException
    bad = re.compile(r"(?:bet(?:s|ting)?|casino|\bodds|\bloans?|crypto|bitcoin|forex|xxx)\b", re.I)
    name = " ".join(str(body.get("name") or "").split())
    prize = " ".join(str(body.get("prize") or "").split())
    terms = " ".join(str(body.get("terms") or "").split())
    if bad.search(f"{name} {prize} {terms}"):
        raise HTTPException(status_code=422, detail="Wano doesn't run challenges for betting, loans, crypto or adult brands")
    logo = body.get("logo")
    if logo is not None and not (isinstance(logo, str) and logo.startswith("https://")):
        raise HTTPException(status_code=422, detail="The logo must be an https link")
    countries = []
    for c in body.get("countries") or []:
        if not (isinstance(c, str) and len(c) == 2 and c.isalpha()):
            raise HTTPException(status_code=422, detail="Countries are two-letter codes, like UG")
        countries.append(c.upper())
    return {"name": name, "logo": logo, "prize": prize, "terms": terms, "countries": sorted(set(countries)),
            "adults_only": bool(body.get("adults_only"))}


def sponsor_visible(ch: dict, viewer) -> bool:
    """A sponsored challenge only shows in its countries, and an adults-only one only to known adults."""
    sp = ch.get("sponsor")
    if not isinstance(sp, dict):
        return True
    if sp.get("adults_only"):
        from app.services import flyers
        if not viewer or not flyers.known_adult(viewer):
            return False
    if sp.get("countries"):
        c = ((viewer or {}).get("localization") or {}).get("country")
        if not isinstance(c, str) or c.upper() not in sp["countries"]:
            return False
    return True


def with_sponsor(out: dict, ch: dict) -> dict:
    sp = ch.get("sponsor")
    if isinstance(sp, dict):
        out["sponsor"] = {"name": sp.get("name"), "logo": sp.get("logo"), "prize": sp.get("prize"),
                          "terms": sp.get("terms")}
    return out


def without_example(ch: dict, rows: List[dict]) -> List[dict]:
    """The example video's creator can't win (or rank): Wano picked their video."""
    who = (ch.get("look") or {}).get("example_creator")
    if not who:
        return rows
    out = [r for r in rows if (r.get("user") or {}).get("id") != str(who)]
    for i, r in enumerate(out, 1):
        r["rank"] = i
    return out


async def ranking(db, ch: dict) -> List[dict]:
    q = {**_showable(), "moderation.state": {"$nin": ["held", "removed"]},
         "hashtags": {"$regex": f"^#?{re.escape(ch['hashtag'])}$", "$options": "i"},
         "created_at": {"$gte": ch["starts_at"], "$lt": ch["ends_at"]}}
    docs = await db.videos.find(q, {"creator_id": 1, "created_at": 1, "likes_count": 1, "comments_count": 1,
                                    "shares_count": 1, "urls": 1, "remoteUrl_CF": 1, "media_type": 1,
                                    "images": 1}).limit(SCAN).to_list(SCAN)
    if not docs:
        return []
    reach = {r["_id"]: r async for r in db.video_reach.find({"_id": {"$in": [d["_id"] for d in docs]}},
                                                            {"views": 1, "finished": 1})}
    users = {u["_id"]: u async for u in db.users.find(
        {"_id": {"$in": list({d.get("creator_id") for d in docs})}, "is_active": True},
        {"username": 1, "display_name": 1, "profile_picture": 1})}
    best = {}
    for d in docs:
        if d.get("creator_id") not in users:
            continue
        r = reach.get(d["_id"], {})
        score = (_num(r.get("views")) + 2 * _num(r.get("finished")) + 3 * _num(d.get("likes_count"))
                 + 5 * _num(d.get("comments_count")) + 8 * _num(d.get("shares_count")))
        key = (-score, d.get("created_at") or datetime.max, str(d["_id"]))
        cur = best.get(d["creator_id"])
        if cur is None or key < cur[0]:
            best[d["creator_id"]] = (key, d, score)
    from app.services import thumbnails
    rows = sorted(best.values(), key=lambda t: t[0])
    out = []
    for i, (_, d, score) in enumerate(rows, 1):
        u = users[d["creator_id"]]
        out.append({"rank": i, "video_id": str(d["_id"]), "score": int(round(score)),
                    "thumbnail": thumbnails.best_thumbnail(d),
                    "user": {"id": str(u["_id"]), "username": u.get("username"),
                             "display_name": u.get("display_name"), "profile_picture": u.get("profile_picture")}})
    return out


async def finish(db) -> int:
    """Award ended challenges (idempotent)."""
    from app.services import leaderboard, points
    now = _utcnow()
    done = 0
    async for ch in db.challenges.find({"ends_at": {"$lte": _naive(now) - FINISH_DELAY}, "finished": {"$ne": True}}):
        from app.services import challenge_fair
        rows = await challenge_fair.board(db, ch) if challenge_fair.fair(ch) else await ranking(db, ch)
        rows = without_example(ch, rows)
        for row in rows[:TOP]:
            uid = ObjectId(row["user"]["id"])
            if await leaderboard._award(db, uid, "challenge_top3", now, week=str(ch["_id"]), rank=row["rank"],
                                        challenge=ch["title"]):
                if ch.get("prize_points"):
                    await points.grant(db, uid, int(ch["prize_points"]), f"challenge {ch['_id']}")
        await db.challenges.update_one({"_id": ch["_id"]}, {"$set": {"finished": True}})
        done += 1
    return done
