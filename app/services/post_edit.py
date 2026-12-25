"""Edit a post after posting (Dec 2026, app 2.3.82). Behind "post_edit", off.

What competitors do (checked Dec 2026): TikTok lets the description change for
7 days, once a day; X (paid only) for 1 hour, up to 5 times, with an "Edited"
label; Instagram and YouTube without limits.

Wano's rules, made for honest people and against bait-and-switch:
- The caption (title, description, hashtags, photo lines) can change; the video
  or photos can't.
- Fix window: for FREE_MINUTES after posting, fixes don't count (most typos are
  seen right away), up to FREE_MAX so it can't be used as a live ticker.
- After that, EDITS more changes, any time in the first DAYS days (no waiting
  until tomorrow like TikTok). Then the caption is final.
- A scheduled post that isn't live yet can be changed freely.
- An edited post shows "Edited" to everyone (not for fixes in the fix window). Wano keeps the earlier versions
  (the last HISTORY) for staff, so a report sees what people first read.
- An edit is checked like a new post, and can't ADD what a post that already
  has views could use to trick people: links, phone numbers, rude words, or a
  live challenge's hashtag (that would enter an old post into the challenge).
- A post under review, removed or deleted can't be edited.
"""

import re
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import HTTPException

SWITCH = "post_edit"
FREE_MINUTES = 15
FREE_MAX = 10
EDITS = 3
DAYS = 7
HISTORY = 10
TAGS_MAX = 30
_TAG = re.compile(r"#(\w+)", re.UNICODE)      # same as posting (video_posts.py)
# A phone number: "+" then 10-13 digits, or "0" then 9-10 more (0772 123 456), with
# single spaces or dashes between groups. Dates ("2026-12-25"), prices and counts
# don't start that way, so they aren't caught.
_PHONE = re.compile(r"(?<![\w+])(?:\+(?:\d[ -]?){9,12}\d|0(?:\d[ -]?){8,9}\d)(?!\d)")


def _now() -> datetime:
    return datetime.utcnow()


def _naive(dt):
    if isinstance(dt, datetime) and dt.tzinfo is not None:
        return dt.replace(tzinfo=None) - (dt.utcoffset() or timedelta(0))
    return dt


def tags_of(*texts: Optional[str]) -> List[str]:
    out, seen = [], set()
    for t in texts:
        for m in _TAG.findall(t or ""):
            k = m.casefold()
            if k not in seen:
                seen.add(k)
                out.append(m)
    return out[:TAGS_MAX]


def _scheduled(video: dict) -> bool:
    return video.get("status") in ("scheduled", "publishing")


def state(video: dict, now: Optional[datetime] = None) -> dict:
    """What the owner may do now, for the app's Edit screen."""
    now = now or _now()
    created = _naive(video.get("created_at")) or now
    free_until = created + timedelta(minutes=FREE_MINUTES)
    until = created + timedelta(days=DAYS)
    used = int(video.get("edit_count") or 0)
    free_used = int(video.get("free_edits") or 0)
    from app.services import moderation
    out = {"edits_left": max(0, EDITS - used), "edits_max": EDITS, "until": until.isoformat() + "Z",
           "free_until": free_until.isoformat() + "Z" if now < free_until and free_used < FREE_MAX else None,
           "scheduled": _scheduled(video), "edited": bool(video.get("edited_at")), "can_edit": True, "why": None}
    if video.get("is_active") is False or (video.get("moderation") or {}).get("state") == "removed":
        out.update(can_edit=False, why="This post was removed, so it can't be edited.")
    elif moderation.is_held(video):
        out.update(can_edit=False, why="This post is being reviewed. You can edit it once the review is done.")
    elif _scheduled(video):
        pass
    elif out["free_until"]:
        pass
    elif now >= until:
        out.update(can_edit=False, why=f"Captions can be changed for {DAYS} days after posting.")
    elif used >= EDITS:
        out.update(can_edit=False, why=f"You've used all {EDITS} edits on this post.")
    return out


async def apply(db, video: dict, *, title: Optional[str], description: Optional[str],
                lines: Optional[List[str]], now: Optional[datetime] = None) -> dict:
    """Checks one edit and returns the extra fields for the update ({} when the
    caption didn't change). Raises HTTPException with a plain reason."""
    now = now or _now()
    old_title, old_desc = video.get("title") or "", video.get("description") or ""
    old_lines = ((video.get("writing") or {}).get("lines")) or []
    new_title = old_title if title is None else title
    new_desc = old_desc if description is None else description
    new_lines = old_lines if lines is None else lines
    if (new_title.strip(), new_desc.strip(), list(new_lines)) == (old_title.strip(), old_desc.strip(), list(old_lines)):
        return {}
    st = state(video, now)
    if not st["can_edit"]:
        raise HTTPException(status_code=403 if "review" not in (st["why"] or "") else 409, detail=st["why"])

    from app.services import comment_guard
    before = " ".join([old_title, old_desc, *[str(x) for x in old_lines]])
    after = " ".join([new_title, new_desc, *[str(x) for x in new_lines]])
    if not st["scheduled"]:
        if comment_guard.has_link(after) and not comment_guard.has_link(before):
            raise HTTPException(status_code=400, detail="Links can't be added after posting. Fix the words, or post again.")
        if _PHONE.search(after) and not _PHONE.search(before):
            raise HTTPException(status_code=400, detail="Phone numbers can't be added after posting.")
        if comment_guard.has_blocked_word(after, comment_guard.BLOCKED_WORDS) and \
                not comment_guard.has_blocked_word(before, comment_guard.BLOCKED_WORDS):
            raise HTTPException(status_code=400, detail="That edit has words Wano doesn't allow in posts.")
    old_tags = {t.casefold() for t in (video.get("hashtags") or []) if isinstance(t, str)}
    tags = tags_of(new_desc)                          # same as posting: hashtags come from the words
    added = {t.casefold() for t in tags} - old_tags
    if added and not st["scheduled"]:
        live = [str(c.get("hashtag") or "").lstrip("#").casefold() async for c in db.challenges.find(
            {"starts_at": {"$lte": now}, "ends_at": {"$gt": now}}, {"hashtag": 1})]
        hit = added & set(live)
        if hit:
            raise HTTPException(status_code=400, detail=f"#{sorted(hit)[0]} is a live challenge. "
                                                        "To join, post a new video with it.")

    out: dict = {"hashtags": tags}
    if st["scheduled"]:
        return out                                     # not live yet: free, no label
    free = st["free_until"] is not None
    # Counted edits are only taken while one is left (two Saves at once can't make it 4).
    out["$guard"] = {"free_edits": {"$not": {"$gte": FREE_MAX}}} if free else {"edit_count": {"$not": {"$gte": EDITS}}}
    if not free:
        out["edited_at"] = now                         # quick fixes in the first minutes carry no label
    out.update({"$inc": {"free_edits" if free else "edit_count": 1},
                "$push": {"edit_history": {"$each": [{"at": now, "title": old_title, "description": old_desc,
                                                      "lines": list(old_lines)}], "$slice": -HISTORY}}})
    return out
