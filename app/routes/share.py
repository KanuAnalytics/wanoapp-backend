"""Public share links for posts, like YouTube's watch pages.

    GET /v/{video_id}          watch page: plays the post, link-preview tags
                               (WhatsApp, iMessage, Facebook, X), Google video
                               data, and "Open in Wano" / store buttons
    GET /embed/{video_id}      bare player, for X's player card and embeds
    GET /u/{user_id}           profile link: name, photo, "Open in Wano" (no photo
                               or name for under-18s; never indexed)
    GET /tv/{title_id}         Wano TV title link: poster, title, "Open in Wano"
    GET /app                   plain "Get Wano" page (Home Ground, milestones)
    GET /pages/feed?videoId=…  links older apps sent: sent on to the pages above
    GET /sitemap.xml           sitemap index
    GET /sitemaps/videos-{n}.xml   Google video sitemap pages (public posts only)
    GET /robots.txt
    GET /.well-known/apple-app-site-association   iOS Universal Links
    GET /.well-known/assetlinks.json              Android App Links

Privacy:
  public    preview + plays + listed on Google
  unlisted  preview + plays for anyone with the link, never indexed
  private / deleted / scheduled / still processing / banned creator
            the same generic "not available" page as an unknown ID, so a link
            never reveals whether a hidden post exists or anything about it.

Everything that came from users (titles, descriptions, names, URLs) is
escaped before it reaches HTML, XML or JSON-LD. The pages run no scripts.
"""

import contextvars
import html
import json
import math
import re
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import parse_qs, quote, urlparse

from bson import ObjectId
from fastapi import APIRouter
from fastapi import Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response

from app.core.config import settings
from app.core.database import get_database
from app.services.scheduled_publisher import CANCELLED, PUBLISHING, SCHEDULED
from app.services.upload_DO import extract_stream_uid
from app.services.video_posts import DEFAULT_THUMBNAIL

router = APIRouter(tags=["share links"])

SITEMAP_PAGE_SIZE = 5000
_HIDDEN_STATUSES = (SCHEDULED, PUBLISHING, CANCELLED)
_STREAM_HOSTS = ("videodelivery.net",)
_STREAM_HOST_SUFFIX = ".cloudflarestream.com"
_UID_RE = re.compile(r"^[a-f0-9]{32}$")
_TITLE_MAX, _DESC_MAX = 100, 200


# ------------------------------------------------------------------ helpers

# brand_links switch: share pages call themselves https://wanoafrica.com (the
# website serves /v, /u, /tv/<id>, /embed and /app from here, adding via=site),
# and a browser that lands on the server's own address is sent there. Robots
# and sitemaps here keep the server's address (a sitemap lists its own host).
SITE = "https://wanoafrica.com"
_BRAND = {"on": False, "at": 0.0}
# share_play switch: link previews of videos show a play button (/og/<id>.jpg).
_PLAY = {"on": False}
# open_after_install switch: the Google Play link carries the post
# (wano_path=v/<id>) so app 2.3.59+ opens it on its first launch.
_OPEN = {"on": False}
# wa_share switch (app 2.3.62): pages carry a 1x1 picture that counts browser
# opens (app/services/wa_growth.py), and a link sent with the WhatsApp button
# (?s=wa) says so in the store links, so installs can be told apart.
_WA = {"on": False}
# share_photo_small switch: photo posts' pages show the small copies
# (app/services/small_images.py) once they exist, and their link preview is
# /og/<id>.jpg: a ~720px JPEG with no camera data, which WhatsApp always shows
# (it skips big pictures, and can't show iPhone HEIC ones).
_SMALLPHOTO = {"on": False}
# share_more_videos switch (Dec 2026): a video's page also shows six more Wano videos
# that open in the app (or its store page), and keeps the main button on screen.
# 2,200 link opens a week brought 3 installs: people watched in the browser and left.
_MORE = {"on": False}
_MORE_CACHE = {"at": 0.0, "items": []}
MORE_COUNT = 6
MORE_CACHE_SECONDS = 600


def _server_base() -> str:
    return settings.SHARE_BASE_URL.rstrip("/")


def _base() -> str:
    return SITE if _BRAND["on"] else _server_base()


async def _refresh_brand() -> bool:
    import time
    if not _BRAND["at"] or time.monotonic() - _BRAND["at"] > 60:
        try:
            from app.services import creator_push
            _BRAND["on"] = await creator_push.on(get_database(), "brand_links")
            _PLAY["on"] = await creator_push.on(get_database(), "share_play")
            _OPEN["on"] = await creator_push.on(get_database(), "open_after_install")
            _WA["on"] = await creator_push.on(get_database(), "wa_share")
            _SMALLPHOTO["on"] = await creator_push.on(get_database(), "share_photo_small")
            _MORE["on"] = await creator_push.on(get_database(), "share_more_videos")
        except Exception:
            _BRAND["on"] = _PLAY["on"] = _OPEN["on"] = _WA["on"] = _SMALLPHOTO["on"] = _MORE["on"] = False
        _BRAND["at"] = time.monotonic()
    return _BRAND["on"]


async def _to_site(request: Request, path: str) -> Optional[Response]:
    """With brand_links on, a browser opening the server's own share address
    (links shared by older app versions) goes to the same page on wanoafrica.com."""
    src = request.query_params.get("s") or ""
    _SRC.set(src if src in ("wa",) else "")
    if not await _refresh_brand() or request.query_params.get("via") == "site":
        return None
    # Keep where the link was sent from (?s=wa) on the way to the website.
    return RedirectResponse(f"{SITE}/{path}" + (f"?s={_SRC.get()}" if _SRC.get() else ""), status_code=302)


def share_url(video_id: str) -> str:
    """The link the app's Share button should copy."""
    return f"{_base()}/v/{video_id}"


def _e(value) -> str:
    """HTML-escape any value, quotes included (safe inside attributes)."""
    return html.escape("" if value is None else str(value), quote=True)


def _clean(text: Optional[str], limit: int) -> str:
    """One line of plain text, control characters dropped, length capped."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _safe_https(url: Optional[str]) -> Optional[str]:
    """Only well-formed https URLs with no credentials; anything else is dropped."""
    if not url or not isinstance(url, str) or len(url) > 2048:
        return None
    try:
        p = urlparse(url)
    except ValueError:
        return None
    if p.scheme != "https" or not p.hostname or p.username or p.password:
        return None
    if any(c in url for c in ('"', "'", "<", ">", " ", "\\", "\n", "\r")):
        return None
    return url


def _stream(video: dict):
    """(host, uid) of the post's Cloudflare Stream video, or (None, None)."""
    for url in (video.get("remoteUrl_CF"), video.get("remoteUrl")):
        uid = extract_stream_uid(url or "")
        if not uid or not _UID_RE.match(uid):
            continue
        host = (urlparse(url).hostname or "").lower()
        if host in _STREAM_HOSTS or host.endswith(_STREAM_HOST_SUFFIX):
            return host, uid
    return None, None


def _player_url(host: str, uid: str) -> str:
    if host.endswith(_STREAM_HOST_SUFFIX):
        return f"https://{host}/{uid}/iframe"
    return f"https://iframe.videodelivery.net/{uid}"


def _stream_thumbnail(host: str, uid: str) -> str:
    return f"https://{host}/{uid}/thumbnails/thumbnail.jpg?time=1s&height=720"


def _is_photo(video: dict) -> bool:
    return video.get("media_type") == "photo" or (bool(video.get("images")) and not _stream(video)[1])


def _iso(dt) -> Optional[str]:
    if not isinstance(dt, datetime):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _iso_duration(seconds) -> Optional[str]:
    try:
        s = int(round(float(seconds)))
    except (TypeError, ValueError, OverflowError):
        return None
    if s <= 0:
        return None
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return "PT" + (f"{h}H" if h else "") + (f"{m}M" if m else "") + f"{sec}S"


def _json_ld(data: dict) -> str:
    """JSON for a <script type=application/ld+json> block that can't break out."""
    raw = json.dumps(data, ensure_ascii=False)
    return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


async def _shareable(db, video_id: str):
    """(video, creator) when the post may be shown by link, else (None, None)."""
    if not ObjectId.is_valid(video_id):
        return None, None
    video = await db.videos.find_one({
        "_id": ObjectId(video_id),
        "is_active": True,
        "privacy": {"$in": ["public", "unlisted"]},
    })
    if not video or video.get("status") in _HIDDEN_STATUSES:
        return None, None
    photo = _is_photo(video)
    if not photo and (video.get("isReadyToStream") is False or not _stream(video)[1]):
        return None, None
    if photo and not any(_safe_https(u) for u in (video.get("images") or [])):
        return None, None
    creator = None
    if video.get("creator_id"):
        creator = await db.users.find_one(
            {"_id": video["creator_id"]},
            {"display_name": 1, "username": 1, "is_active": 1, "date_of_birth": 1,
             "is_banned": 1, "deleted_at": 1},
        )
    if not creator or creator.get("is_active") is False or creator.get("is_banned") is True \
            or creator.get("deleted_at"):
        return None, None
    return video, creator


def _young(creator: Optional[dict]) -> bool:
    """A post the open web may only point to (no name, picture, title or player):
    its creator is under 16 or has no known birthday (guest_safe.public_ok)."""
    from app.services import guest_safe
    return bool(creator) and not guest_safe.public_ok(creator)


async def _small_photos(db, video: dict) -> dict:
    """Original -> its 1080 px small copy, for this photo post's pictures whose
    copies are made (share_photo_small switch); empty when off or for videos."""
    if not _SMALLPHOTO["on"] or not _is_photo(video):
        return {}
    from app.services import small_images
    urls = [u for u in (video.get("images") or []) if isinstance(u, str)][:10]
    keys = {small_images.source_key(u): u for u in urls}
    keys.pop(None, None)
    if not keys:
        return {}
    try:
        done = {d["_id"] async for d in db.image_variants.find(
            {"_id": {"$in": list(keys)}, "state": "done"}, {"_id": 1})}
    except Exception:                                 # noqa: BLE001 — originals, as before
        return {}
    out = {}
    for k in done:
        small = small_images.variant_url(keys[k], 1080)
        if small:
            out[keys[k]] = small
    return out


def _meta(video: dict, creator: dict, small: Optional[dict] = None) -> dict:
    from app.services.public_site import public_handle, handle_url

    vid = str(video["_id"])
    name = _clean(creator.get("display_name") or creator.get("username"), 60) or "Wano"
    from app.services.public_site import masked
    from app.services.post_writing import writing_for_feed
    # Phone numbers and email addresses never go on the open web or into link previews.
    desc_src = masked(video.get("description") or "")
    title = _clean(masked(video.get("title") or ""), _TITLE_MAX) or _clean(desc_src, _TITLE_MAX) or f"{name} on Wano"
    writing = writing_for_feed(video) or {}
    description = _clean(desc_src, _DESC_MAX) or f"Watch {name} on Wano"
    host, uid = _stream(video)
    photo = _is_photo(video)
    small = small or {}
    images = [u for u in (_safe_https(small.get(x, x)) for x in (video.get("images") or [])) if u][:10]
    thumb = _safe_https((video.get("urls") or {}).get("thumbnail"))
    if photo:
        thumb = images[0] if images else thumb
    elif not thumb or thumb == DEFAULT_THUMBNAIL:
        thumb = _stream_thumbnail(host, uid)
    # The picture link previews show: with a play button when share_play is on.
    preview = f"{_server_base()}/og/{vid}.jpg" if (_PLAY["on"] and not photo and thumb) else thumb
    if photo and _SMALLPHOTO["on"] and thumb:
        preview = f"{_server_base()}/og/{vid}.jpg"
    handle = public_handle(creator.get("username"))
    return {
        "id": vid, "title": title, "description": description, "creator": name,
        "creator_url": handle_url(handle) if handle else None,
        "photo": photo, "images": images, "thumbnail": thumb, "preview": preview,
        "player": None if photo else _player_url(host, uid),
        "unlisted": video.get("privacy") == "unlisted",
        "url": share_url(vid), "embed": f"{_base()}/embed/{vid}",
        # One indexed page per video: the website's player page (it's the one
        # its video sitemap lists), so this share page doesn't compete with it.
        "canon": f"{SITE}/pages/feed/{vid}" if _BRAND["on"] else share_url(vid),
        "uploaded": _iso(video.get("published_at") or video.get("created_at")),
        "duration": None if photo else _iso_duration(video.get("duration")),
        # Posts: the whole write-up (paragraphs kept) and a line under each photo.
        "paragraphs": [_clean(p, 5000) for p in re.split(r"\n\s*\n", desc_src[:5000]) if p.strip()][:40],
        "lines": [_clean(masked(x), 120) for x in (writing.get("lines") or [])],
    }


def _headers(*, cache: str, noindex: bool, frameable: bool, player_host: Optional[str] = None) -> dict:
    frame_src = "https://iframe.videodelivery.net https://*.cloudflarestream.com"
    csp = (
        "default-src 'none'; img-src https: data:; style-src 'unsafe-inline'; "
        f"frame-src {frame_src}; base-uri 'none'; form-action 'none'; "
        + ("frame-ancestors *" if frameable else "frame-ancestors 'none'")
    )
    h = {
        "Cache-Control": cache,
        "Content-Security-Policy": csp,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Vary": "User-Agent",         # the buttons depend on the phone
    }
    if not frameable:
        h["X-Frame-Options"] = "DENY"
    if noindex:
        h["X-Robots-Tag"] = "noindex, nofollow"
    return h


_STYLE = """
*{box-sizing:border-box}body{margin:0;background:#0b0b0d;color:#f2f2f2;
font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
main{max-width:480px;margin:0 auto;padding:16px}
.frame{position:relative;height:min(64vh,calc((100vw - 32px)*16/9),796px);aspect-ratio:9/16;margin:0 auto;background:#000;border-radius:12px;overflow:hidden}
.frame iframe,.frame img{position:absolute;inset:0;width:100%;height:100%;border:0;object-fit:contain}
.photos{display:flex;gap:8px;overflow-x:auto;scroll-snap-type:x mandatory}
.photos .frame{flex:0 0 auto;scroll-snap-align:center}
h1{font-size:18px;line-height:1.3;margin:14px 0 4px}p{margin:0;color:#b9b9c0;font-size:14px;line-height:1.4}
.by{color:#8d8d96;font-size:13px;margin-top:6px}
.cta{display:flex;flex-wrap:wrap;gap:8px;margin-top:16px}
.cta a{flex:1 1 140px;text-align:center;padding:12px 14px;border-radius:10px;
text-decoration:none;font-weight:600;font-size:15px;background:#26262b;color:#fff}
.cta a.primary{background:linear-gradient(90deg,#3AB586,#73BD8C);flex-basis:100%;font-size:16px;padding:14px}
.get{margin-top:18px;color:#d6d6dc;font-size:14px;text-align:center}
.gone{text-align:center;padding:96px 16px}
.more{margin-top:26px}.more h2{font-size:16px;margin:0 0 10px}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:6px}
.grid a{position:relative;display:block;aspect-ratio:9/16;border-radius:8px;overflow:hidden;background:#1b1b20}
.grid img{width:100%;height:100%;object-fit:cover;display:block}
.grid span{position:absolute;left:0;right:0;bottom:0;padding:16px 6px 6px;font-size:11px;line-height:1.25;color:#fff;
background:linear-gradient(transparent,rgba(0,0,0,.8));overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.stick{position:sticky;bottom:0;padding:10px 0 12px;background:linear-gradient(transparent,#0b0b0d 30%)}
.stick .cta{margin-top:0}
"""


# The phone that opened the page (from its User-Agent), so the first button is
# the one that works there. Set by each page route; pages still run no scripts.
_UA: contextvars.ContextVar[str] = contextvars.ContextVar("share_ua", default="")
# Where the link was sent from: "wa" (the app's WhatsApp button) or "".
_SRC: contextvars.ContextVar[str] = contextvars.ContextVar("share_src", default="")
_KIND = {"v": "video", "u": "profile", "tv": "tv", "ask": "ask", "invite": "invite", "g": "group"}


def _platform() -> str:
    ua = _UA.get().lower()
    if "android" in ua:
        return "android"
    if any(k in ua for k in ("iphone", "ipad", "ipod")):
        return "ios"
    return "other"


def _store_links(path: str):
    """Store links that say they came from a share, so Play Console and App
    Store Connect show how many installs shared links bring."""
    kind = _KIND.get(path.split("/")[0], "app") if path else "app"
    ios = _safe_https(settings.IOS_APP_STORE_URL)
    android = _safe_https(settings.ANDROID_PLAY_STORE_URL)
    wa = _WA["on"] and _SRC.get() == "wa"
    if ios:
        ios += ("&" if "?" in ios else "?") + f"ct=share_{kind}" + ("_wa" if wa else "")
    if android:
        ref = f"utm_source=wano_share&utm_medium={kind}&utm_campaign=share"
        if wa:
            ref += "&utm_content=wa"
        if _OPEN["on"] and re.fullmatch(r"(v|u|tv)/[0-9a-f]{24}", path or ""):
            ref += "&wano_path=" + quote(path, safe="")
        m = re.fullmatch(r"invite/([A-Za-z0-9]{4,20})", path or "")
        if m:
            ref += "&wano_invite=" + m.group(1)
        android += ("&" if "?" in android else "?") + "referrer=" + quote(ref, safe="")
    return ios, android


def _in_app(path: Optional[str]) -> str:
    """The path the app is opened at (wano://<path>). Installed apps understand
    v/, u/ and tv/<id>; anything else (the /app page, invite, group and question
    links) opens the app's home as wano://app/app: iPhone (in Facebook's browser
    too) only follows a wano:// link that has a host, and the app sends this one
    to Home. (wano:// and wano:///app did nothing when tapped there.)"""
    if path and re.fullmatch(r"(v|u|tv)/[0-9a-f]{24}", path):
        return path
    # 2.3.78 (239) opens these where they belong; older apps ignore the ?part and open Home.
    m = re.fullmatch(r"g/([a-z0-9]{6,20})", path or "")
    if m:
        return f"app/app?g={m.group(1)}"
    m = re.fullmatch(r"ask/([0-9a-f]{24})", path or "")
    if m:
        return f"app/app?ask={m.group(1)}"
    return "app/app"


def _cta(video_id: Optional[str], path: Optional[str] = None) -> str:
    """The buttons under a shared post. Someone without Wano mustn't hit a
    dead "Open in Wano" first: on Android one button opens the app if it's
    there and the Play Store if not; on iPhone the App Store comes first."""
    if path is None:
        path = f"v/{video_id}" if video_id else ""
    scheme = re.sub(r"[^a-z0-9+.-]", "", (settings.APP_SCHEME or "").lower())
    ios, android = _store_links(path)
    plat = _platform()
    links = []
    if plat == "android" and android and scheme:
        pkg = (parse_qs(urlparse(android).query).get("id") or [""])[0]
        pkg = re.sub(r"[^A-Za-z0-9._]", "", pkg)
        intent = (f"intent://{_in_app(path)}#Intent;scheme={scheme};" + (f"package={pkg};" if pkg else "")
                  + f"S.browser_fallback_url={quote(android, safe='')};end")
        links.append(f'<a class="primary" href="{_e(intent)}">Watch on Wano · free</a>')
    elif plat == "ios" and ios:
        links.append(f'<a class="primary" href="{_e(ios)}">Get Wano · free</a>')
        if scheme:
            links.append(f'<a href="{_e(f"{scheme}://{_in_app(path)}")}">I have Wano: open it</a>')
    else:
        if scheme:
            links.append(f'<a class="primary" href="{_e(f"{scheme}://{_in_app(path)}")}">Open in Wano</a>')
        if ios:
            links.append(f'<a href="{_e(ios)}">App Store</a>')
        if android:
            links.append(f'<a href="{_e(android)}">Google Play</a>')
    if not links:
        return ""
    pitch = '<p class="get">More African videos, films and chat on Wano. Free, and light on your data.</p>'
    return f'{pitch}<div class="cta">{"".join(links)}</div>{_open_pixel(path)}'


def _open_href(path: str) -> Optional[str]:
    """Where tapping a post should go: on Android the app (or Play if it isn't
    there), on iPhone the App Store, elsewhere that post's page."""
    scheme = re.sub(r"[^a-z0-9+.-]", "", (settings.APP_SCHEME or "").lower())
    ios, android = _store_links(path)
    plat = _platform()
    if plat == "android" and android and scheme:
        pkg = re.sub(r"[^A-Za-z0-9._]", "", (parse_qs(urlparse(android).query).get("id") or [""])[0])
        return (f"intent://{path}#Intent;scheme={scheme};" + (f"package={pkg};" if pkg else "")
                + f"S.browser_fallback_url={quote(android, safe='')};end")
    if plat == "ios" and ios:
        return ios
    return f"{_base()}/{path}"


async def _more_posts(db, exclude: str) -> list:
    """share_more_videos: popular recent videos by creators the open web may show
    (guest_safe.public_ok: a known birthday, 16+). Cached for everyone."""
    import time
    from datetime import datetime, timedelta
    # at == 0: never filled (time.monotonic() can be under 10 minutes on a fresh server).
    if not _MORE_CACHE["at"] or time.monotonic() - _MORE_CACHE["at"] > MORE_CACHE_SECONDS:
        from app.services import guest_safe
        from app.services.public_site import _visible_post, masked
        since = datetime.utcnow() - timedelta(days=21)
        docs = await db.videos.find(
            {**_visible_post(), "created_at": {"$gte": since}, "media_type": {"$ne": "photo"}},
            {"title": 1, "description": 1, "creator_id": 1, "urls": 1, "remoteUrl_CF": 1, "remoteUrl": 1,
             "stream_uid": 1, "views_count": 1, "images": 1}).sort("views_count", -1).limit(60).to_list(60)
        docs = [d for d in docs if not d.get("images")]
        ok = {str(i) for i in await guest_safe.adult_ids(db, [d.get("creator_id") for d in docs])}
        items, seen = [], set()
        for d in docs:
            c = str(d.get("creator_id"))
            if c not in ok or c in seen:
                continue
            thumb = _safe_https((d.get("urls") or {}).get("thumbnail"))
            if not thumb or thumb == DEFAULT_THUMBNAIL:
                host, uid = _stream(d)
                thumb = _stream_thumbnail(host, uid) if uid else None
            if not thumb:
                continue
            seen.add(c)
            items.append({"id": str(d["_id"]), "thumb": thumb,
                          "title": _clean(masked(d.get("title") or d.get("description") or ""), 60)})
            if len(items) >= MORE_COUNT + 1:
                break
        _MORE_CACHE.update(at=time.monotonic(), items=items)
    return [i for i in _MORE_CACHE["items"] if i["id"] != exclude][:MORE_COUNT]


def _more_html(items: list) -> str:
    if not items:
        return ""
    cells = "".join(
        f'<a href="{_e(_open_href("v/" + i["id"]))}"><img src="{_e(i["thumb"])}" alt="" loading="lazy">'
        + (f'<span>{_e(i["title"])}</span>' if i["title"] else "") + "</a>" for i in items)
    return f'<section class="more"><h2>More on Wano</h2><div class="grid">{cells}</div></section>'


def _open_pixel(path: str) -> str:
    """wa_share: a 1x1 picture that counts a browser opening this page. Link
    preview robots fetch only og:image, so they aren't counted."""
    if not _WA["on"]:
        return ""
    m = re.fullmatch(r"(v|u|tv)/([0-9a-f]{24})", path or "")
    kind, item = (m.group(1), m.group(2)) if m else ("app", "")
    q = f"k={kind}&i={item}&s={_SRC.get() or 'link'}&p={_platform()}"
    return f'<img src="{_e(_server_base())}/s/open.gif?{_e(q)}" width="1" height="1" alt="" style="position:absolute;opacity:0">'


_GIF = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\x00\x00\x00!\xf9\x04\x01\x00\x00\x00"
        b"\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;")


@router.get("/s/open.gif", include_in_schema=False)
async def open_pixel(request: Request, k: str = "", i: str = "", s: str = "", p: str = ""):
    try:
        from app.services import wa_growth
        fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        who = f"{fwd or (request.client.host if request.client else '')}|{request.headers.get('user-agent', '')[:200]}"
        await wa_growth.opened(get_database(), k[:4], i[:24], s[:8], p[:8], who)
    except Exception:
        pass
    return Response(_GIF, media_type="image/gif",
                    headers={"Cache-Control": "no-store, max-age=0", "X-Content-Type-Options": "nosniff"})


def _app_arg(path: Optional[str]) -> str:
    """Safari's "Open" banner opens the app with this: a wano:// link the app
    knows (an https invite/group link opened older apps on "Unmatched route")."""
    scheme = re.sub(r"[^a-z0-9+.-]", "", (settings.APP_SCHEME or "").lower()) or "wano"
    return f"{scheme}://{_in_app(path)}"


def _smart_banner(url: Optional[str]) -> str:
    app_id = re.sub(r"\D", "", settings.IOS_APP_STORE_ID or "")
    if not app_id:
        return ""
    arg = f", app-argument={_e(url)}" if url else ""
    return f'<meta name="apple-itunes-app" content="app-id={app_id}{arg}">'


def _not_available() -> Response:
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Wano</title><meta name="robots" content="noindex, nofollow">
<meta property="og:site_name" content="Wano"><meta property="og:title" content="Wano">
<meta property="og:description" content="This post isn't available.">
{_smart_banner(None)}<style>{_STYLE}</style></head>
<body><main class="gone"><h1>This post isn't available</h1>
<p>It may be private or removed.</p>{_cta(None)}</main></body></html>"""
    return Response(body, status_code=404, media_type="text/html; charset=utf-8",
                    headers=_headers(cache="public, max-age=60", noindex=True, frameable=False))


# ------------------------------------------------------------------ pages

@router.api_route("/v/{video_id}", methods=["GET", "HEAD"], include_in_schema=False)
async def watch_page(video_id: str, request: Request):
    _UA.set(request.headers.get("user-agent", "")[:300])
    go = await _to_site(request, f"v/{video_id}")
    if go is not None:
        return go
    db = get_database()
    video, creator = await _shareable(db, video_id)
    if not video:
        return _not_available()
    if _young(creator):
        return _simple_page(title="Wano", description="Watch on Wano", image=None,
                            url=share_url(str(video["_id"])), path=f"v/{video['_id']}",
                            heading="Open this post in Wano", sub="Watch it on the Wano app.",
                            cache="private, max-age=60")
    m = _meta(video, creator, await _small_photos(db, video))

    if m["photo"]:
        lines = m["lines"]
        media = '<div class="photos">' + "".join(
            f'<div class="frame"><img src="{_e(u)}" alt="{_e(lines[i] if i < len(lines) else "")}"></div>'
            + (f'<p class="by">{_e(lines[i])}</p>' if i < len(lines) and lines[i] else "")
            for i, u in enumerate(m["images"])) + "</div>"
    else:
        media = (f'<div class="frame"><iframe src="{_e(m["player"])}" loading="eager" '
                 'allow="accelerometer; gyroscope; autoplay; encrypted-media; picture-in-picture;" '
                 'allowfullscreen title="Video player"></iframe></div>')

    og = [
        ("og:site_name", "Wano"), ("og:url", m["url"]), ("og:title", m["title"]),
        ("og:description", m["description"]), ("og:image", m["preview"]),
        ("og:image:secure_url", m["preview"]),
    ]
    tw = [("twitter:title", m["title"]), ("twitter:description", m["description"]),
          ("twitter:image", m["preview"])]
    if m["photo"]:
        og.append(("og:type", "website"))
        tw.insert(0, ("twitter:card", "summary_large_image"))
    else:
        og += [("og:type", "video.other"), ("og:video:url", m["embed"]),
               ("og:video:secure_url", m["embed"]), ("og:video:type", "text/html"),
               ("og:video:width", "720"), ("og:video:height", "1280")]
        tw = [("twitter:card", "player"), ("twitter:player", m["embed"]),
              ("twitter:player:width", "360"), ("twitter:player:height", "640")] + tw
    tags = "\n".join(f'<meta property="{k}" content="{_e(v)}">' for k, v in og if v)
    tags += "\n" + "\n".join(f'<meta name="{k}" content="{_e(v)}">' for k, v in tw if v)

    ld = ""
    if not m["photo"] and not m["unlisted"]:
        data = {
            "@context": "https://schema.org", "@type": "VideoObject",
            "name": m["title"], "description": m["description"],
            "thumbnailUrl": [m["thumbnail"]], "embedUrl": m["embed"], "url": m["canon"],
            "mainEntityOfPage": m["canon"],
            "author": {"@type": "Person", "name": m["creator"],
                       **({"url": m["creator_url"]} if m["creator_url"] else {})},
        }
        if m["uploaded"]:
            data["uploadDate"] = m["uploaded"]
        if m["duration"]:
            data["duration"] = m["duration"]
        ld = f'<script type="application/ld+json">{_json_ld(data)}</script>'

    robots = '<meta name="robots" content="noindex, nofollow">' if m["unlisted"] else ""
    if _MORE["on"] and not m["photo"]:
        # The button stays on screen while people look at more videos underneath.
        more_and_cta = f'<div class="stick">{_cta(m["id"])}</div>{_more_html(await _more_posts(db, m["id"]))}'
    else:
        more_and_cta = _cta(m["id"])
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(m["title"])} · Wano</title>
<meta name="description" content="{_e(m["description"])}">
<link rel="canonical" href="{_e(m["canon"])}">
{robots}
{tags}
{_smart_banner(m["url"])}
{ld}
<style>{_STYLE}</style></head>
<body><main>{media}
<h1>{_e(m["title"])}</h1>
{"".join(f"<p>{_e(p)}</p>" for p in m["paragraphs"]) if m["photo"] and m["paragraphs"] else f"<p>{_e(m['description'])}</p>"}
<div class="by">{_e(m["creator"])} · Wano</div>
{more_and_cta}</main></body></html>"""
    cache = "private, max-age=60" if m["unlisted"] else "public, max-age=300"
    return Response(body, media_type="text/html; charset=utf-8",
                    headers=_headers(cache=cache, noindex=m["unlisted"], frameable=False))


@router.api_route("/og/{video_id}.jpg", methods=["GET", "HEAD"], include_in_schema=False)
async def preview_picture(video_id: str):
    """A video's link-preview picture with a play button (share_play switch), or a
    photo post's small JPEG preview (share_photo_small switch)."""
    from app.services import og_image
    await _refresh_brand()
    db = get_database()
    video, creator = await _shareable(db, video_id)
    if not video or _young(creator):
        return Response(status_code=404)
    photo = _is_photo(video)
    if (photo and not _SMALLPHOTO["on"]) or (not photo and not _PLAY["on"]):
        return Response(status_code=404)
    m = _meta(video, creator, await _small_photos(db, video))
    if not m["thumbnail"]:
        return Response(status_code=404)
    data = await og_image.picture(f'{m["id"]}:{m["thumbnail"]}', m["thumbnail"], play=not photo)
    if not data:
        return RedirectResponse(m["thumbnail"], status_code=302)
    return Response(data, media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=86400", "X-Robots-Tag": "noindex"})


@router.api_route("/embed/{video_id}", methods=["GET", "HEAD"], include_in_schema=False)
async def embed_page(video_id: str):
    await _refresh_brand()
    db = get_database()
    video, creator = await _shareable(db, video_id)
    if not video or _is_photo(video) or _young(creator):
        return _not_available()
    m = _meta(video, creator)
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(m["title"])} · Wano</title><meta name="robots" content="noindex">
<link rel="canonical" href="{_e(m["url"])}">
<style>html,body{{margin:0;height:100%;background:#000}}iframe{{border:0;width:100%;height:100%}}</style>
</head><body><iframe src="{_e(m["player"])}" allow="accelerometer; gyroscope; autoplay; encrypted-media; picture-in-picture;" allowfullscreen title="Video player"></iframe></body></html>"""
    return Response(body, media_type="text/html; charset=utf-8",
                    headers=_headers(cache="public, max-age=300", noindex=True, frameable=True))


# ------------------------------------------------------------------ crawlers

_SITEMAP_QUERY = {
    "is_active": True, "privacy": "public",
    "status": {"$nin": list(_HIDDEN_STATUSES)},
    "isReadyToStream": {"$ne": False},
    "media_type": {"$ne": "photo"},
}


def _x(value) -> str:
    """XML-escape text (also strips characters XML 1.0 forbids)."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]", "", "" if value is None else str(value))
    return html.escape(text, quote=True)


@router.get("/robots.txt", include_in_schema=False)
async def robots_txt():
    return PlainTextResponse(
        "User-agent: *\nAllow: /v/\nDisallow: /api/\nDisallow: /graphql\n"
        "Disallow: /video/\nDisallow: /embed/\nDisallow: /debug/\n"
        f"Sitemap: {_server_base()}/sitemap.xml\n",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/sitemap.xml", include_in_schema=False)
async def sitemap_index():
    db = get_database()
    total = await db.videos.count_documents(_SITEMAP_QUERY)
    pages = max(1, math.ceil(total / SITEMAP_PAGE_SIZE))
    items = "".join(f"<sitemap><loc>{_x(_server_base())}/sitemaps/videos-{n}.xml</loc></sitemap>"
                    for n in range(1, pages + 1))
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           f'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{items}</sitemapindex>')
    return Response(xml, media_type="application/xml", headers={"Cache-Control": "public, max-age=3600"})


@router.get("/sitemaps/videos-{page}.xml", include_in_schema=False)
async def sitemap_videos(page: int):
    if page < 1 or page > 10000:
        return Response(status_code=404)
    db = get_database()
    cursor = (db.videos.find(_SITEMAP_QUERY)
              .sort("_id", 1).skip((page - 1) * SITEMAP_PAGE_SIZE).limit(SITEMAP_PAGE_SIZE))
    videos = await cursor.to_list(length=SITEMAP_PAGE_SIZE)
    creator_ids = list({v["creator_id"] for v in videos if v.get("creator_id")})
    active = set()
    if creator_ids:
        from app.services.home_ground import is_minor
        async for u in db.users.find({"_id": {"$in": creator_ids}, "is_active": {"$ne": False},
                                      "is_banned": {"$ne": True}, "deleted_at": {"$in": [None]}},
                                     {"date_of_birth": 1}):
            if not is_minor(u):
                active.add(u["_id"])
    entries = []
    for v in videos:
        host, uid = _stream(v)
        if not uid or v.get("creator_id") not in active:
            continue
        m = _meta(v, {"display_name": ""})
        parts = [
            f"<loc>{_x(_server_base())}/v/{_x(m['id'])}</loc><video:video>",
            f"<video:thumbnail_loc>{_x(m['thumbnail'])}</video:thumbnail_loc>",
            f"<video:title>{_x(m['title'])}</video:title>",
            f"<video:description>{_x(m['description'])}</video:description>",
            f"<video:player_loc>{_x(m['embed'])}</video:player_loc>",
        ]
        try:
            secs = int(round(float(v.get("duration") or 0)))
        except (TypeError, ValueError, OverflowError):
            secs = 0
        if 1 <= secs <= 28800:
            parts.append(f"<video:duration>{secs}</video:duration>")
        if m["uploaded"]:
            parts.append(f"<video:publication_date>{_x(m['uploaded'])}</video:publication_date>")
        parts.append("<video:family_friendly>yes</video:family_friendly></video:video>")
        entries.append("<url>" + "".join(parts) + "</url>")
    if page > 1 and not videos:
        return Response(status_code=404)
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
           'xmlns:video="http://www.google.com/schemas/sitemap-video/1.1">'
           + "".join(entries) + "</urlset>")
    return Response(xml, media_type="application/xml", headers={"Cache-Control": "public, max-age=3600"})


# ------------------------------------------------------------------ app links

# Paths the app opens itself when it's installed (the rest stay web pages).
APP_PATHS = ("/v/*", "/u/*", "/tv/*", "/pages/feed", "/pages/feed/*", "/pages/v2/wano-tv/details")


def _csv(value: str) -> list:
    return [x.strip() for x in (value or "").split(",") if x.strip()]


@router.get("/.well-known/apple-app-site-association", include_in_schema=False)
@router.get("/apple-app-site-association", include_in_schema=False)
async def apple_app_site_association():
    app_ids = [a for a in _csv(settings.IOS_APP_IDS) if re.fullmatch(r"[A-Z0-9]{10}\.[A-Za-z0-9.\-]+", a)]
    if not app_ids:
        return JSONResponse({"detail": "Not configured"}, status_code=404)
    return JSONResponse(
        {"applinks": {
            "apps": [],
            "details": [
                {"appIDs": app_ids, "components": [{"/": p} for p in APP_PATHS]},
                *({"appID": a, "paths": list(APP_PATHS)} for a in app_ids),
            ],
        }},
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/.well-known/assetlinks.json", include_in_schema=False)
async def android_asset_links():
    package = settings.ANDROID_PACKAGE.strip()
    prints = [f.upper() for f in _csv(settings.ANDROID_SHA256_FINGERPRINTS)
              if re.fullmatch(r"([0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2}", f)]
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+", package) or not prints:
        return JSONResponse({"detail": "Not configured"}, status_code=404)
    return JSONResponse(
        [{"relation": ["delegate_permission/common.handle_all_urls"],
          "target": {"namespace": "android_app", "package_name": package,
                     "sha256_cert_fingerprints": prints}}],
        headers={"Cache-Control": "public, max-age=3600"},
    )


# ------------------------------------------------------------------ profiles, Wano TV, app

DEFAULT_OG_IMAGE = "https://wanoafrica.com/images/og-wano.jpg"   # the website's 1200x630 link picture


def _simple_page(*, title: str, description: str, image: Optional[str], url: str, path: str,
                 heading: str, sub: str, round_image: bool = False, noindex: bool = True,
                 cache: str = "public, max-age=300") -> Response:
    # Dec 2026: a page with no picture of its own (invites, Get Wano, groups without a photo)
    # still gets Wano's link-preview picture, so Facebook and WhatsApp show a picture.
    share_image = image or DEFAULT_OG_IMAGE
    og = [("og:site_name", "Wano"), ("og:url", url), ("og:title", title), ("og:description", description),
          ("og:type", "website"), ("og:image", share_image), ("og:image:secure_url", share_image)]
    tags = "\n".join(f'<meta property="{k}" content="{_e(v)}">' for k, v in og if v)
    tags += "\n" + "\n".join(f'<meta name="{k}" content="{_e(v)}">' for k, v in (
        ("twitter:card", "summary_large_image" if share_image and not round_image else "summary"),
        ("twitter:title", title), ("twitter:description", description), ("twitter:image", share_image)) if v)
    robots = '<meta name="robots" content="noindex, nofollow">' if noindex else ""
    pic = ""
    if image:
        style = ("width:120px;height:120px;border-radius:60px;object-fit:cover;display:block;margin:24px auto 0"
                 if round_image else "width:100%;max-width:320px;border-radius:12px;display:block;margin:16px auto 0")
        pic = f'<img src="{_e(image)}" alt="" style="{style}">'
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(title)}</title>
<meta name="description" content="{_e(description)}">
<link rel="canonical" href="{_e(url)}">
{robots}
{tags}
{_smart_banner(_app_arg(path))}
<style>{_STYLE}</style></head>
<body><main style="text-align:center">{pic}
<h1>{_e(heading)}</h1>
<p>{_e(sub)}</p>
{_cta(None, path)}</main></body></html>"""
    return Response(body, media_type="text/html; charset=utf-8",
                    headers=_headers(cache=cache, noindex=noindex, frameable=False))


def _gone(what: str) -> Response:
    r = _not_available()
    r.body = r.body.replace(b"This post isn't available", f"This {what} isn't available".encode())
    r.headers["content-length"] = str(len(r.body))
    return r


# ------------------------------------------------------------------ Show me asks
def _ask_who(request: Request) -> str:
    from app.api.v1.auth import _request_ip
    return f"{_request_ip(request) or ''}|{request.headers.get('user-agent', '')[:200]}"


@router.api_route("/ask/{rid}", methods=["GET", "HEAD"], include_in_schema=False)
async def ask_page(rid: str, request: Request, voted: str = ""):
    """A Show me request shared to WhatsApp: what was asked, how many are
    waiting, a "Me too" button (no account, no scripts) and Get Wano App.
    Never a name or a face: asks don't say who asked."""
    _UA.set(request.headers.get("user-agent", "")[:300])
    from app.services import show_me
    db = get_database()
    if not ObjectId.is_valid(rid) or not await show_me.on(db):
        return _gone("request")
    try:
        r = await show_me.public_get(db, rid)
    except Exception:
        return _gone("request")
    url = f"{_base()}/ask/{rid}"
    text = _clean(r["text"], 200)
    waiting = r["waiting"]
    title = f"Show me {r['to']}: {text}" if r["to"] != "a creator" else f"Show me: {text}"
    if r["answers"]:
        sub, button = "It's been filmed. Watch it on Wano.", ""
    elif not r["open"]:
        sub, button = "This request has closed.", ""
    else:
        sub = f"{waiting} {'person wants' if waiting == 1 else 'people want'} to see this."
        button = ('<p style="margin-top:14px;color:#3AB586;font-weight:600">You\'re in. Get Wano to be told when it\'s filmed.</p>'
                  if voted == "1" else
                  f'<form method="post" action="/ask/{_e(rid)}/vote" style="margin-top:16px">'
                  '<button style="width:100%;padding:14px;border:0;border-radius:10px;background:#fff;color:#0b0b0d;'
                  'font-weight:700;font-size:16px">Me too</button></form>')
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(title)}</title>
<meta name="robots" content="noindex, nofollow">
<meta property="og:site_name" content="Wano"><meta property="og:url" content="{_e(url)}">
<meta property="og:title" content="{_e(title)}"><meta property="og:description" content="{_e(sub)} Get Wano App to be told when it's filmed.">
<meta property="og:type" content="website">
{_smart_banner(_app_arg(f"ask/{rid}"))}
<style>{_STYLE}</style></head>
<body><main style="text-align:center;padding-top:40px">
<div style="font-weight:900;letter-spacing:2px;color:#F5C542">WANO</div>
<p style="margin-top:18px;font-size:13px;text-transform:uppercase;letter-spacing:1px">Show me {_e(r['to']) if r['to'] != 'a creator' else ''}</p>
<h1 style="font-size:24px">\u201c{_e(text)}\u201d</h1>
<p>{_e(sub)}</p>
{button}
<p class="get">Get told the moment it's filmed</p>
{_cta(None, f"ask/{rid}")}</main></body></html>"""
    h = _headers(cache="no-store", noindex=True, frameable=False)
    h["Content-Security-Policy"] = h["Content-Security-Policy"].replace("form-action 'none'", "form-action 'self'")
    return Response(body, media_type="text/html; charset=utf-8", headers=h)


@router.post("/ask/{rid}/vote", include_in_schema=False)
async def ask_vote(rid: str, request: Request):
    from app.services import show_me
    db = get_database()
    if ObjectId.is_valid(rid) and await show_me.on(db):
        try:
            import hashlib
            await show_me.web_vote(db, rid, hashlib.sha256(_ask_who(request).encode()).hexdigest()[:40])
        except Exception:
            pass
    return RedirectResponse(f"/ask/{rid}?voted=1" if ObjectId.is_valid(rid) else "/app", status_code=303)


@router.api_route("/invite/{code}", methods=["GET", "HEAD"], include_in_schema=False)
async def invite_page(code: str, request: Request):
    """An invite link from Find friends. Names the inviter only if they're 16+
    with a known birthday; the Play Store link carries the code so the app can
    credit the invite after sign-up."""
    _UA.set(request.headers.get("user-agent", "")[:300])
    from app.services import find_friends, guest_safe
    db = get_database()
    if not re.fullmatch(r"[A-Za-z0-9]{4,20}", code or "") or not await __import__(
            "app.services.creator_push", fromlist=["on"]).on(db, find_friends.SWITCH):
        return _gone("invite")
    u = await db.users.find_one({"invite_code": code}, {"display_name": 1, "username": 1, "date_of_birth": 1,
                                                        "is_active": 1, "is_banned": 1, "deleted_at": 1})
    name = _clean((u or {}).get("display_name") or (u or {}).get("username"), 60) if guest_safe.public_ok(u) else ""
    heading = f"{name} invited you to Wano" if name else "You're invited to Wano"
    if request.query_params.get("fan") == "1" and name and await __import__(
            "app.services.creator_push", fromlist=["on"]).on(db, find_friends.FAN_SWITCH):
        # fan_link: a creator's "Follow me on Wano" link from their TikTok or Instagram bio.
        handle = _clean((u or {}).get("username"), 40)
        heading = f"Follow {name} on Wano" + (f" (@{handle})" if handle and handle != name else "")
    return _simple_page(title=heading, description="African videos from home and abroad. Free.", image=None,
                        url=f"{_base()}/invite/{code}", path=f"invite/{code}", heading=heading,
                        sub="Watch, post and share African videos. Free on Play Store & App Store.",
                        cache="no-store")


@router.api_route("/g/{code}", methods=["GET", "HEAD"], include_in_schema=False)
async def group_page(code: str, request: Request):
    """A group's invite link on WhatsApp: name, size, the owner's welcome and
    this week's shared Wano posts. Never messages, never a member list."""
    _UA.set(request.headers.get("user-agent", "")[:300])
    from app.services import creator_push, groups
    db = get_database()
    if not re.fullmatch(r"[a-z0-9]{6,20}", code or "") or not await creator_push.on(db, groups.SWITCH):
        return _gone("group")
    g = await groups.public(db, code)
    if not g:
        return _gone("group")
    url = f"{_base()}/g/{code}"
    name = _clean(g["name"], 60)
    where = g["place"]["label"] if g.get("place") else ""
    size = f"{g['members']} member" + ("" if g["members"] == 1 else "s") + (f" \u00b7 {where}" if where else "")
    welcome = ""
    if g.get("about"):
        who = f'<b style="color:#F5C542">{_e(_clean(g["admin"], 40))}</b> <span style="color:#8d8d96">welcome</span><br>' if g.get("admin") else ""
        welcome = f'<div style="margin:18px 0 0;padding:14px;border-radius:14px;background:#1b1b20;text-align:left">{who}{_e(_clean(g["about"], 500))}</div>'
    reel = ""
    if g.get("reel"):
        tiles = "".join(f'<a href="{_e(_base())}/v/{_e(r["id"])}">'
                        + (f'<img src="{_e(_safe_https(r.get("thumbnail")) or "")}" alt="" loading="lazy">' if _safe_https(r.get("thumbnail")) else "")
                        + f'<span>{_e(_clean(r.get("title"), 60))}</span></a>' for r in g["reel"])
        reel = f'<div class="more"><h2 style="text-align:left">Filmed by members this week</h2><div class="grid">{tiles}</div></div>'
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(name)} on Wano</title>
<meta name="robots" content="noindex, nofollow">
<meta property="og:site_name" content="Wano"><meta property="og:url" content="{_e(url)}">
<meta property="og:title" content="{_e(name)}"><meta property="og:description" content="{_e(size)}. Join on Wano.">
<meta property="og:type" content="website">
<meta property="og:image" content="{_e(_safe_https(g.get("photo")) or DEFAULT_OG_IMAGE)}">
<meta name="twitter:card" content="summary_large_image"><meta name="twitter:image" content="{_e(_safe_https(g.get("photo")) or DEFAULT_OG_IMAGE)}">
{_smart_banner(_app_arg(f"g/{code}"))}
<style>{_STYLE}</style></head>
<body><main style="text-align:center;padding-top:28px">
<div style="font-weight:900;letter-spacing:2px;color:#F5C542">WANO</div>
<h1 style="font-size:26px;margin-top:14px">{_e(name)}{' <span style="font-size:12px;color:#3AB586">VERIFIED BY WANO</span>' if g.get("verified") else ''}</h1>
<p>{_e(size)}</p>
{welcome}{reel}
<p style="margin-top:16px;color:#d6d6dc">Phone number stays private \u00b7 scam shield on</p>
<div class="stick">{_cta(None, f"g/{code}")}<p class="get">Free on Play Store &amp; App Store \u00b7 for people 18 and over</p></div>
</main></body></html>"""
    return Response(body, media_type="text/html; charset=utf-8",
                    headers=_headers(cache="no-store", noindex=True, frameable=False))


@router.api_route("/u/{user_id}", methods=["GET", "HEAD"], include_in_schema=False)
async def profile_page(user_id: str, request: Request):
    _UA.set(request.headers.get("user-agent", "")[:300])
    go = await _to_site(request, f"u/{user_id}")
    if go is not None:
        return go
    from app.services.home_ground import is_minor
    if not ObjectId.is_valid(user_id):
        return _gone("profile")
    db = get_database()
    u = await db.users.find_one({"_id": ObjectId(user_id)},
                                {"display_name": 1, "username": 1, "profile_picture": 1, "is_active": 1,
                                 "date_of_birth": 1, "is_banned": 1, "deleted_at": 1})
    if not u or u.get("is_active") is False or u.get("is_banned") is True or u.get("deleted_at"):
        return _gone("profile")
    uid = str(u["_id"])
    url = f"{_base()}/u/{uid}"
    if is_minor(u):
        # Never put a young person's name or face on an open web page.
        return _simple_page(title="Wano", description="Watch on Wano", image=None, url=url, path=f"u/{uid}",
                            heading="Open this profile in Wano", sub="Watch and follow on the Wano app.")
    name = _clean(u.get("display_name") or u.get("username"), 60) or "Wano"
    handle = _clean(u.get("username"), 40)
    return _simple_page(
        title=f"{name} on Wano", description=f"Watch {name}" + (f" (@{handle})" if handle else "") + " on Wano",
        image=_safe_https(u.get("profile_picture")), url=url, path=f"u/{uid}", round_image=True,
        heading=name, sub=(f"@{handle} · " if handle else "") + "Watch and follow on Wano")


@router.api_route("/tv/{title_id}", methods=["GET", "HEAD"], include_in_schema=False)
async def tv_page(title_id: str, request: Request):
    _UA.set(request.headers.get("user-agent", "")[:300])
    go = await _to_site(request, f"tv/{title_id}") if ObjectId.is_valid(title_id) else None
    if go is not None:
        return go
    if not ObjectId.is_valid(title_id):
        return _gone("title")
    db = get_database()
    t = await db.tv_titles.find_one({"_id": ObjectId(title_id), "is_active": True},
                                    {"title": 1, "description": 1, "poster": 1, "backdrop": 1, "year": 1, "slug": 1})
    if not t:
        return _gone("title")
    # brand_links: a title with a page on wanoafrica.com (trailer, cast, how to
    # watch) goes there, rather than this thin share page duplicating it.
    slug = t.get("slug")
    if _BRAND["on"] and isinstance(slug, str) and re.fullmatch(r"[a-z0-9-]{1,80}", slug):
        return RedirectResponse(f"{SITE}/tv/{slug}", status_code=302)
    tid = str(t["_id"])
    name = _clean(t.get("title"), _TITLE_MAX) or "Wano TV"
    desc = _clean(t.get("description"), _DESC_MAX) or f"Watch {name} on Wano TV"
    return _simple_page(title=f"{name} · Wano TV", description=desc,
                        image=_safe_https(t.get("poster")) or _safe_https(t.get("backdrop")),
                        url=f"{_base()}/tv/{tid}", path=f"tv/{tid}", heading=name, sub=desc, noindex=False)


@router.api_route("/app", methods=["GET", "HEAD"], include_in_schema=False)
async def app_page(request: Request):
    _UA.set(request.headers.get("user-agent", "")[:300])
    go = await _to_site(request, "app")
    if go is not None:
        return go
    return _simple_page(title="Wano", description="Watch, post and share African videos on Wano.",
                        image=None, url=f"{_base()}/app", path="", heading="Wano",
                        sub="Watch, post and share African videos.", noindex=False,
                        cache="public, max-age=3600")


@router.api_route("/pages/feed", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/pages/feed/", methods=["GET", "HEAD"], include_in_schema=False)
async def legacy_feed_link(request: Request):
    """Links shared by app versions up to 2.3.27."""
    q = request.query_params
    vid, uid = q.get("videoId") or "", q.get("userId") or ""
    if ObjectId.is_valid(vid):
        to = f"/v/{vid}"
    elif ObjectId.is_valid(uid):
        to = f"/u/{uid}"
    else:
        to = "/app"
    return RedirectResponse(to, status_code=301, headers={"Cache-Control": "public, max-age=86400"})


@router.api_route("/pages/v2/wano-tv/details", methods=["GET", "HEAD"], include_in_schema=False)
async def legacy_tv_link(request: Request):
    tid = request.query_params.get("id") or ""
    return RedirectResponse(f"/tv/{tid}" if ObjectId.is_valid(tid) else "/app", status_code=301,
                            headers={"Cache-Control": "public, max-age=86400"})
