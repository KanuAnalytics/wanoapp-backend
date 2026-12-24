"""Link preview cards for chats (switch "chat_look", app 2.3.82).

Safety first: Wano never fetches the page someone pasted. A rich card (picture,
title, channel) comes only from the official oEmbed endpoint of a short list of
well-known sites, asked by Wano's server. Every other link gets a plain card that
shows the real web address and nothing the sender could fake. So a scam link can
never dress itself up as a nice YouTube card, and the server never visits a
stranger's URL (no request forgery into Wano's own network).

Look-alike hosts ("youtube.com.evil.io", "y0utube.com") get the plain card: the host
has to be the site itself or one of its own subdomains.
"""
import hashlib
import logging
import re
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import quote, urlsplit

from fastapi import HTTPException

log = logging.getLogger(__name__)

SWITCH = "chat_look"
CACHE_DAYS = 7
PER_MINUTE = 30
TIMEOUT = 4.0

# site -> (label, oEmbed endpoint or None for "our own site, no fetch")
RICH = {
    "youtube.com": ("YouTube", "https://www.youtube.com/oembed?format=json&url="),
    "youtu.be": ("YouTube", "https://www.youtube.com/oembed?format=json&url="),
    "tiktok.com": ("TikTok", "https://www.tiktok.com/oembed?url="),
    "spotify.com": ("Spotify", "https://open.spotify.com/oembed?url="),
    "vimeo.com": ("Vimeo", "https://vimeo.com/api/oembed.json?url="),
    "soundcloud.com": ("SoundCloud", "https://soundcloud.com/oembed?format=json&url="),
    "wanoafrica.com": ("Wano", None),
}
_URL = re.compile(r"https?://[^\s<>\"']+", re.I)
_HOST = re.compile(r"^[a-z0-9.-]+$")


def first_url(text: str) -> Optional[str]:
    m = _URL.search(text or "")
    return m.group(0).rstrip(".,!?)]}") if m else None


def site_of(host: str) -> Optional[str]:
    h = (host or "").lower().rstrip(".")
    for site in RICH:
        if h == site or h.endswith("." + site):
            return site
    return None


def clean(url: str) -> dict:
    """Checks the address itself; never fetches it."""
    if not isinstance(url, str) or len(url) > 600:
        raise HTTPException(status_code=422, detail="That link is too long")
    try:
        p = urlsplit(url.strip())
    except ValueError:
        raise HTTPException(status_code=422, detail="That isn't a link")
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not host or not _HOST.match(host) or "." not in host:
        raise HTTPException(status_code=422, detail="That isn't a link")
    if p.username or p.password:   # "https://youtube.com@evil.io" shows youtube.com but goes to evil.io
        return {"url": url, "host": host, "site": None, "tricky": True}
    return {"url": url.strip(), "host": host, "site": site_of(host), "tricky": False}


def _plain(c: dict) -> dict:
    return {"url": c["url"], "host": c["host"], "kind": "plain", "site": None, "title": None, "by": None, "thumb": None,
            "warn": "This link hides where it really goes. Don't open it unless you trust the sender." if c["tricky"] else None}


async def _oembed(endpoint: str, url: str) -> Optional[dict]:
    import httpx
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as cl:
            r = await cl.get(endpoint + quote(url, safe=""), headers={"User-Agent": "WanoLinkPreview/1.0"})
        if r.status_code != 200:
            return None
        j = r.json()
        return j if isinstance(j, dict) else None
    except Exception as e:  # noqa: BLE001 - a missing preview must never break a chat
        log.info("link preview failed for %s: %s", endpoint, e)
        return None


def _https(u) -> Optional[str]:
    return u if isinstance(u, str) and u.startswith("https://") and len(u) < 600 else None


def _short(t, n: int) -> Optional[str]:
    if not isinstance(t, str) or not t.strip():
        return None
    t = " ".join(t.split())
    return t if len(t) <= n else t[: n - 1] + "…"


async def preview(db, me_id: str, url: str, fetch=None) -> dict:
    from app.services import bring_in, groups
    await bring_in.require(db, SWITCH)
    c = clean(url)
    if c["tricky"] or not c["site"]:
        return _plain(c)
    label, endpoint = RICH[c["site"]]
    if endpoint is None:
        return {**_plain(c), "kind": "rich", "site": label}
    key = hashlib.sha256(c["url"].encode()).hexdigest()
    hit = await db.link_previews.find_one({"_id": key})
    if hit and hit.get("at") and hit["at"] > datetime.utcnow() - timedelta(days=CACHE_DAYS):
        return hit["card"]
    if not await groups._take(db, f"lp:{me_id}", PER_MINUTE, 60):
        return {**_plain(c), "site": label}
    j = await (fetch or _oembed)(endpoint, c["url"])
    if not j:
        card = {**_plain(c), "site": label}
    else:
        card = {"url": c["url"], "host": c["host"], "kind": "rich", "site": label, "warn": None,
                "title": _short(j.get("title"), 120), "by": _short(j.get("author_name"), 60),
                "thumb": _https(j.get("thumbnail_url"))}
    await db.link_previews.update_one({"_id": key}, {"$set": {"card": card, "at": datetime.utcnow()}}, upsert=True)
    return card
