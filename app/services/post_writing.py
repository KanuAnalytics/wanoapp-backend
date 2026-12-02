"""Writing on photo posts: Wano's "Post" (photos and words that stay).

A Post is a photo post (media_type "photo" in db.videos) that can also carry:
  - a long write-up in `description` (up to TEXT_MAX characters, the switch on),
  - one short line per photo (`writing.lines`, shown under that photo),
  - a colour card (`writing.card`): a post with words and no photos of its own.
    The app draws the card (that colour, with the title) as a picture and sends
    it as images[0], so older app versions still show the post as a normal photo
    post with its caption, and WhatsApp gets a preview picture,
  - the language it's written in (`writing.language`).

Everything else (likes, comments, reports, moderation, For You, Recombee, paid
creators and spreading) is the photo post's, unchanged.

Behind the "post_writing" switch (starts off). With it off the new fields are
refused and photo posts behave exactly as before.

Politics is allowed, not promoted: a photo post that reads as political is
marked `political: true` and kept out of discovery (For You, New for people who
don't follow the writer, Trending, first viewers). The writer's profile and
followers still see it. Admins can mark a post either way.
"""

import re
from datetime import datetime, timedelta
from typing import List, Optional

from bson import ObjectId
from fastapi import HTTPException

SWITCH = "post_writing"

TEXT_MAX = 5000          # the write-up (real Wano captions reach ~3,900)
LINE_MAX = 120           # one line under a photo
LANGUAGE_MAX = 24
LONG = 280               # more than this is "writing" (a caption is shorter)
LOCK_DAYS = 3            # writing opens once the account is this old...
LOCK_VIEWS = 5           # ...and one of its earlier posts has had this many views
CARD_COLORS = ("green", "night", "sunset", "ocean", "plum", "earth")   # the app's quick-post colours

# Kept out of discovery; merge into any discovery query.
NOT_POLITICAL = {"political": {"$ne": True}}

# Words that make a post political. Lower case, whole words. Names change, so
# this is a list to keep up to date; an admin can always mark a post either way.
POLITICAL_WORDS = {
    "election", "elections", "electoral", "vote", "votes", "voting", "voter", "voters", "ballot", "ballots",
    "campaign", "campaigns", "candidate", "candidates", "manifesto", "parliament", "parliamentary", "senator",
    "presidential", "opposition", "regime", "dictator", "dictatorship", "rigged", "rigging", "coup",
    "impeach", "impeachment", "politics", "political", "politician", "politicians", "government",
    "minister", "ministers", "governor", "mps", "protest", "protests", "demonstration", "demonstrations",
    # Uganda
    "nrm", "nup", "fdc", "museveni", "m7", "bobi", "kyagulanyi", "besigye", "muhoozi", "mpuuga",
    "peoplepower", "people power", "tumukunde", "kadaga", "nabbanja",
    # Kenya
    "ruto", "raila", "odinga", "gachagua", "kalonzo", "uda", "odm", "azimio", "kenya kwanza",
    # Nigeria
    "tinubu", "atiku", "peter obi", "apc", "pdp", "labour party", "obidient", "inec",
    # Ghana
    "mahama", "bawumia", "akufo-addo", "npp", "ndc",
    # Tanzania, Rwanda, South Africa
    "ccm", "chadema", "samia", "kagame", "rpf", "anc", "eff", "ramaphosa", "malema",
    # Phrases seen in real Wano captions (tested on 1,500 posts, 1 Dec 2026)
    "bad government", "corrupt government", "government must", "must go", "down with",
    "mr president", "his excellency", "letter to the president",
    "president of uganda", "president of kenya", "president of nigeria", "president of ghana",
}
# One of these is enough; the rest need two different hits, so "the club's
# president" or "voting for the best jollof" alone isn't political.
STRONG = {
    "museveni", "bobi", "kyagulanyi", "besigye", "muhoozi", "nrm", "nup", "fdc", "ruto", "raila", "odinga",
    "gachagua", "tinubu", "atiku", "peter obi", "mahama", "bawumia", "kagame", "ramaphosa", "malema", "samia",
    "obidient", "inec", "peoplepower", "people power", "election", "elections", "electoral", "ballot",
    "rigged", "rigging", "coup", "impeachment", "presidential", "parliament",
    "bad government", "corrupt government", "government must", "mr president", "his excellency",
    "letter to the president", "president of uganda", "president of kenya", "president of nigeria",
    "president of ghana",
}
_PHRASES = sorted((w for w in POLITICAL_WORDS if " " in w or "-" in w), key=len, reverse=True)
_WORDS = {w for w in POLITICAL_WORDS if " " not in w and "-" not in w}
_TOKEN = re.compile(r"[a-z0-9]+")
_LINK_WORDS = re.compile(r"\b(https?://|www\.)", re.I)
_LANGUAGE = re.compile(r"^[A-Za-zÀ-ÿ' +-]{2,24}$")


def _plain(s: str) -> str:
    """Lower case, invisible characters (zero-width, direction marks) taken out,
    accents folded, so "M\u200bUSEVENI" or "Musévéni" can't slip past."""
    import unicodedata
    s = "".join(c for c in unicodedata.normalize("NFKD", s or "") if unicodedata.category(c) not in ("Cf", "Mn"))
    return s.lower()


def political(text: str, title: str = "") -> bool:
    t = " ".join(_plain(f"{title or ''} {text or ''}").split())
    t = t.replace("latter to", "letter to")      # the spelling seen in a real post
    hits = {w for w in _TOKEN.findall(t) if w in _WORDS}
    hits |= {p for p in _PHRASES if p in t}
    # Two different signals: "governor" and "government" are one, not two.
    roots = {h[:6] for h in hits}
    return bool(hits & STRONG) or len(roots) >= 2


def _has_link(text: str) -> bool:
    from app.services.messages import has_link
    from app.services.quick_posts import _MORE_LINKS
    t = text or ""
    return bool(has_link(t) or _MORE_LINKS.search(t) or _LINK_WORDS.search(t))


def _clean(s) -> str:
    return " ".join(str(s or "").split())


async def _on(db) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, SWITCH)


async def _writing_open(db, user_id: str, now: datetime) -> bool:
    """New accounts can't make cards or long posts with the new writing: the account is LOCK_DAYS old
    and one of its earlier posts has been watched (spam accounts rarely are)."""
    uid = ObjectId(user_id)
    user = await db.users.find_one({"_id": uid}, {"created_at": 1})
    created = (user or {}).get("created_at")
    if isinstance(created, datetime):
        if created.tzinfo is not None:
            created = created.replace(tzinfo=None)
        if created > now - timedelta(days=LOCK_DAYS):
            return False
    watched = await db.videos.find_one({"creator_id": uid, "is_active": True,
                                        "views_count": {"$gte": LOCK_VIEWS}}, {"_id": 1})
    return watched is not None


async def prepare(db, user_id: str, *, media_type: str, images: Optional[List[str]], title: Optional[str],
                  description: Optional[str], lines: Optional[List[str]] = None, card: Optional[str] = None,
                  language: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """Checks a photo post's writing and returns the extra fields for its document
    ({} when there's nothing to add). Raises HTTPException with a message the app
    can show."""
    uses_new = bool(lines) or card is not None or bool(language)
    on = await _on(db)
    if not on:
        if uses_new:
            raise HTTPException(status_code=404, detail="Writing on posts isn't available yet")
        return {}
    if media_type != "photo":
        if uses_new:
            raise HTTPException(status_code=400, detail="Lines, cards and languages are for photo posts")
        return {}

    now = now or datetime.utcnow()
    text = (description or "").strip()
    if len(text) > TEXT_MAX:
        raise HTTPException(status_code=400, detail=f"A post can have up to {TEXT_MAX:,} characters")
    n_images = len(images or [])

    out: dict = {}
    writing: dict = {}
    if lines:
        clean = _check_lines(lines, n_images)
        if clean:
            writing["lines"] = clean
    if card is not None:
        if card not in CARD_COLORS:
            raise HTTPException(status_code=400, detail="Pick one of the card colours")
        if not (_clean(title) or text):
            raise HTTPException(status_code=400, detail="A card needs a title or some words")
        writing["card"] = card
    if language:
        lang = _clean(language)
        if not _LANGUAGE.match(lang):
            raise HTTPException(status_code=400, detail="That language name isn't valid")
        writing["language"] = lang[:LANGUAGE_MAX]

    # The lock covers the new features only (new app): a long caption on a plain
    # photo post works exactly as it does today, for everyone.
    if (card is not None or (uses_new and len(text) > LONG)) and not await _writing_open(db, user_id, now):
        raise HTTPException(status_code=403, detail="Long posts open once your account is 3 days old "
                                                    "and people have watched one of your posts")
    if writing:
        out["writing"] = writing
    if political(text, title or ""):
        out["political"] = True
    return out


def _check_lines(lines: List[str], n_images: int) -> List[str]:
    if len(lines) > n_images:
        raise HTTPException(status_code=400, detail="There's a line for a photo that isn't in the post")
    clean = [_clean(x) for x in lines]
    if any(len(x) > LINE_MAX for x in clean):
        raise HTTPException(status_code=400, detail=f"A photo's line can be up to {LINE_MAX} characters")
    if any(_has_link(x) for x in clean):
        raise HTTPException(status_code=400, detail="Links can't go in a photo's line")
    while clean and not clean[-1]:
        clean.pop()
    return clean


async def on_edit(db, user_id: str, video: dict, *, title: Optional[str] = None,
                  description: Optional[str] = None, lines: Optional[List[str]] = None,
                  now: Optional[datetime] = None) -> dict:
    """Checks an edit to a photo post the same way as posting (an edit must not be
    a way round the limits) and returns extra fields to $set ({} for none).
    Political is worked out again from the new words; an admin's "political"
    stays, an admin's "not political" gives way only to new words."""
    if not await _on(db):
        if lines is not None:
            raise HTTPException(status_code=404, detail="Writing on posts isn't available yet")
        return {}
    if video.get("media_type") != "photo":
        if lines is not None:
            raise HTTPException(status_code=400, detail="Lines are for photo posts")
        return {}
    now = now or datetime.utcnow()
    out: dict = {}
    if description is not None:
        text = description.strip()
        if len(text) > TEXT_MAX:
            raise HTTPException(status_code=400, detail=f"A post can have up to {TEXT_MAX:,} characters")
        before = len((video.get("description") or "").strip())
        new_style = bool(video.get("writing")) or lines is not None
        if new_style and len(text) > LONG and len(text) > before and not await _writing_open(db, user_id, now):
            raise HTTPException(status_code=403, detail="Long posts open once your account is 3 days old "
                                                        "and people have watched one of your posts")
    if lines is not None:
        out["writing.lines"] = _check_lines(lines, len(video.get("images") or []))
    if title is not None or description is not None:
        new_title = title if title is not None else (video.get("title") or "")
        new_text = description if description is not None else (video.get("description") or "")
        by_admin = video.get("political_by") not in (None, "auto")
        if by_admin and video.get("political") is True:
            pass                                   # an admin said political: an edit doesn't undo it
        elif political(new_text, new_title):
            out.update({"political": True, "political_by": "auto"})
        elif video.get("political") is True:
            out.update({"political": False, "political_by": "auto"})
    return out


def writing_for_feed(doc: dict) -> Optional[dict]:
    """The `writing` the app gets with a post: lines, card and language, cleaned."""
    w = doc.get("writing")
    if not isinstance(w, dict):
        return None
    out = {}
    if isinstance(w.get("lines"), list):
        out["lines"] = [x if isinstance(x, str) else "" for x in w["lines"]][:10]
    if w.get("card") in CARD_COLORS:
        out["card"] = w["card"]
    if isinstance(w.get("language"), str):
        out["language"] = w["language"][:LANGUAGE_MAX]
    return out or None


# ---------------------------------------------------------------- admin

async def admin_political(db, limit: int = 100) -> List[dict]:
    """Posts marked political (newest first), for an admin to check."""
    rows = []
    async for v in db.videos.find({"political": True, "is_active": True},
                                  {"title": 1, "description": 1, "creator_id": 1, "created_at": 1,
                                   "political_by": 1, "images": 1}).sort("created_at", -1).limit(limit):
        rows.append({"id": str(v["_id"]), "creator_id": str(v.get("creator_id")),
                     "title": v.get("title"), "text": (v.get("description") or "")[:400],
                     "image": (v.get("images") or [None])[0], "by": v.get("political_by") or "auto",
                     "created_at": v.get("created_at")})
    return rows


async def admin_mark(db, admin: str, video_id: str, is_political: bool) -> bool:
    if not ObjectId.is_valid(video_id):
        return False
    res = await db.videos.update_one({"_id": ObjectId(video_id)},
                                     {"$set": {"political": bool(is_political), "political_by": admin}})
    return res.matched_count == 1
