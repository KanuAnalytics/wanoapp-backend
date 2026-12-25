"""
Wano TV endpoints

app/api/v1/tv.py

The app downloads the whole catalogue and searches/filters it on the client,
so there is no server-side search or home layout here.
"""

import logging
from datetime import datetime
from typing import List, Optional
from bson import ObjectId
from pydantic import ValidationError, Field
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from app.api.deps import get_current_active_user, get_optional_active_user
from app.core.database import get_database
from app.models.tv import TvEpisode, TvGenreResponse, TvMaker, TvSeason, TvStory, TvTitleResponse, TvWatchResponse
from app.services import tv_release, recommendations, tv_cf, tv_more, tv_popularity, tv_stream

logger = logging.getLogger(__name__)

router = APIRouter()

# How many titles the History tab shows.
HISTORY_LIMIT = 50


def _sign(url, title_id: str, viewer: str, folder: Optional[str]):
    """(url to show, ok). Our Spaces files inside the title's folder get a signed
    link; Spaces files elsewhere are refused; other hosts pass through."""
    key = tv_stream.spaces_key(url)
    if not key:
        return url, True
    if not folder or tv_stream.title_folder(key) != folder:
        return url, False
    return (tv_stream.stream_url(title_id, viewer, key) or url), True


def _sign_captions(caps, title_id: str, viewer: str, folder: Optional[str]) -> list:
    out = []
    for c in caps or []:
        if isinstance(c, dict):
            url, ok = _sign(c.get("url"), title_id, viewer, folder)
            if ok:
                c = {**c, "url": url}
        out.append(c)
    return out


def _cf_url(src: dict) -> Optional[str]:
    """A Cloudflare Stream film's signed link (made ahead by _warm_cf), or None."""
    uid = src.get("cf_uid")
    if not tv_cf.valid_uid(uid):
        return None
    if src.get("cf_ready") is not True:
        raise ValueError("film still processing")
    hit = tv_cf._tokens.get((uid, False))
    if not hit:
        raise ValueError("film link not signed")
    return tv_cf.MANIFEST.format(hit[0])


async def _warm_cf(docs: List[dict]) -> None:
    """Signs every Cloudflare film in these titles (cached for hours)."""
    import asyncio
    uids = set()
    for d in docs:
        if tv_cf.valid_uid(d.get("cf_uid")) and d.get("cf_ready") is True:
            uids.add(d["cf_uid"])
        for s in d.get("seasons") or []:
            for e in (s.get("episodes") or []) if isinstance(s, dict) else []:
                if isinstance(e, dict) and tv_release.released(e) and tv_cf.valid_uid(e.get("cf_uid")) and e.get("cf_ready") is True:
                    uids.add(e["cf_uid"])
    for uid in uids:
        try:
            await asyncio.to_thread(tv_cf.token, uid)
        except Exception as e:  # one film Cloudflare won't sign shouldn't empty the catalogue
            logger.warning("Couldn't sign Cloudflare film %s: %s", uid, e)


def _protect(data: dict, viewer: str) -> dict:
    """Films on our Spaces get an expiring signed link instead of the public file."""
    cf = _cf_url(data) if not (data.get("type") == "series" and data.get("seasons")) else None
    if cf:
        data["video_url"] = cf
        return data
    folder = tv_stream.own_folder(data)
    key = tv_stream.spaces_key(data.get("video_url"))
    if key:
        url, ok = _sign(data["video_url"], data["id"], viewer, folder)
        if ok:
            data["video_url"] = url
            data["captions"] = _sign_captions(data.get("captions"), data["id"], viewer, folder)
    return data


def _episodes(data: dict, viewer: str) -> None:
    """Series: valid episodes only, in order, with signed links; the title plays
    its first episode. A series with nothing playable raises ValueError."""
    if data.get("type") != "series" or (not data.get("seasons") and data.get("video_url")):
        data.pop("seasons", None)            # a movie, or a series still shipped as one film
        return
    folder = tv_stream.own_folder(data)
    seasons, seen = [], set()
    data["upcoming_episodes"] = []
    for season in data.get("seasons") or []:
        if not isinstance(season, dict):
            continue
        eps = []
        for ep in season.get("episodes") or []:
            if not isinstance(ep, dict) or ep.get("id") in seen:
                continue
            if not tv_release.released(ep):
                if ep.get("is_published") is not False and ep.get("publish_at"):
                    data["upcoming_episodes"].append(tv_release.preview(ep))
                continue
            try:
                cf = _cf_url(ep)
            except ValueError:
                continue
            url, ok = (cf, True) if cf else _sign(ep.get("video_url"), data["id"], viewer, folder)
            if not ok:
                logger.warning("Episode %s of %s points outside its title", ep.get("id"), data["id"])
                continue
            try:
                eps.append(TvEpisode(**{**ep, "video_url": url,
                                        "captions": _sign_captions(ep.get("captions"), data["id"], viewer, folder)}))
                seen.add(ep.get("id"))
            except (ValidationError, TypeError) as e:
                logger.warning("Skipping invalid episode %s of %s: %s", ep.get("id"), data["id"], e)
        if not eps:
            continue
        eps.sort(key=lambda e: e.number)
        try:
            seasons.append(TvSeason(number=season.get("number"), title=season.get("title"), episodes=eps))
        except (ValidationError, TypeError):
            continue
    seasons.sort(key=lambda s: s.number)
    if not seasons:
        raise ValueError("series with no playable episodes")
    data["seasons"] = seasons
    data["episode_count"] = sum(len(s.episodes) for s in seasons)
    data["video_url"] = seasons[0].episodes[0].video_url


# Credits shown per title (and looked up) at most.
MAX_CREDIT_PEOPLE = 200


def _credit_lookup(docs: List[dict]):
    """Every username / user id named in these titles' credits, for one query."""
    names, ids = set(), set()
    for doc in docs:
        credits = doc.get("credits") if isinstance(doc.get("credits"), dict) else {}
        for p in (credits.get("people") or [])[:MAX_CREDIT_PEOPLE]:
            if not isinstance(p, dict):
                continue
            if isinstance(p.get("username"), str) and 0 < len(p["username"].strip()) <= 64:
                # Usernames are stored as typed; match as written or lower case.
                names.update({p["username"].strip(), p["username"].strip().lower()})
            if isinstance(p.get("user_id"), str) and ObjectId.is_valid(p["user_id"]):
                ids.add(ObjectId(p["user_id"]))
        for m in (doc.get("makers") or [])[:MAX_CREDIT_PEOPLE]:   # stored makers: {user_id, role}
            uid = m.get("user_id") if isinstance(m, dict) else None
            if isinstance(uid, ObjectId):
                ids.add(uid)
            elif isinstance(uid, str) and ObjectId.is_valid(uid):
                ids.add(ObjectId(uid))
    return names, ids


async def _profiles(db, docs: List[dict]) -> dict:
    names, ids = _credit_lookup(docs)
    if not names and not ids:
        return {}
    ors = []
    if names:
        ors.append({"username": {"$in": sorted(names)}})
    if ids:
        ors.append({"_id": {"$in": list(ids)}})
    users = await db.users.find(
        {"$or": ors, "is_active": True},
        {"username": 1, "display_name": 1, "profile_picture": 1},
    ).to_list(length=None)
    out = {}
    for u in users:
        prof = {"id": str(u["_id"]), "username": u.get("username"),
                "display_name": u.get("display_name"), "profile_picture": u.get("profile_picture")}
        out["id:" + prof["id"]] = prof
        if isinstance(u.get("username"), str):
            out["x:" + u["username"]] = prof
            out.setdefault("u:" + u["username"].lower(), prof)
    return out


def _credits(data: dict, profiles: dict) -> None:
    credits = data.get("credits")
    if not isinstance(credits, dict):
        return
    people = []
    for p in (credits.get("people") or [])[:MAX_CREDIT_PEOPLE]:
        if not isinstance(p, dict) or not isinstance(p.get("name"), str) or not isinstance(p.get("role"), str):
            continue
        prof = None
        if isinstance(p.get("user_id"), str):
            prof = profiles.get("id:" + p["user_id"])
        if prof is None and isinstance(p.get("username"), str):
            name = p["username"].strip()
            prof = profiles.get("x:" + name) or profiles.get("u:" + name.lower())
        people.append({"name": p["name"], "role": p["role"], "profile": prof})
    data["credits"] = {**credits, "people": people}
    # Credited people with a Wano account join "Meet the Makers", after any
    # makers stored on the title, each person once.
    makers = list(data.get("makers") or [])
    seen = {m.user_id if isinstance(m, TvMaker) else m.get("user_id") for m in makers}
    for x in people:
        prof = x["profile"]
        if prof and prof["id"] not in seen:
            seen.add(prof["id"])
            makers.append(TvMaker(user_id=prof["id"], username=(prof.get("username") or "").strip(),
                                  display_name=prof.get("display_name"),
                                  profile_picture=prof.get("profile_picture"), role=x["role"]))
    data["makers"] = makers


def _makers(doc: dict, profiles: dict) -> List[TvMaker]:
    """Makers stored on the title as {user_id, role}, filled in from their
    accounts; deactivated or missing accounts are left out."""
    out, seen = [], set()
    for m in (doc.get("makers") or [])[:MAX_CREDIT_PEOPLE]:
        if not isinstance(m, dict) or not isinstance(m.get("role"), str):
            continue
        prof = profiles.get("id:" + str(m.get("user_id")))
        if not prof or prof["id"] in seen:
            continue
        seen.add(prof["id"])
        out.append(TvMaker(user_id=prof["id"], username=(prof.get("username") or "").strip(),
                           display_name=prof.get("display_name"), profile_picture=prof.get("profile_picture"),
                           role=m["role"]))
    return out


def _title_response(doc: dict, viewer: str = "", profiles: Optional[dict] = None,
                    played: Optional[dict] = None) -> Optional[TvTitleResponse]:
    """The title as the app sees it, or None (logged) if the document is malformed,
    so one bad catalogue entry can't 500 the whole list."""
    raw_id = doc.get("_id")
    try:
        data = {**doc, "id": str(doc["_id"])}
        data.pop("_id", None)
        data.pop("story", None)          # stored as {challenge_id, …}; filled in by _extras
        parts = data.get("parts")
        data["parts"] = [p for p in parts if isinstance(p, dict) and isinstance(p.get("number"), int)
                         and isinstance(p.get("start"), (int, float)) and isinstance(p.get("end"), (int, float))
                         and isinstance(p.get("title"), str)] if isinstance(parts, list) else []
        data = _protect(data, viewer)
        _episodes(data, viewer)
        data["makers"] = _makers(doc, profiles or {})
        _credits(data, profiles or {})
        if played is not None:
            data["popularity"] = int(round(tv_popularity.score(doc, played)))
        return TvTitleResponse(**data)
    except (ValidationError, KeyError, TypeError, ValueError) as e:
        logger.warning("Skipping invalid tv_titles document %s: %s", raw_id, e)
        return None


def _genre_response(doc: dict) -> Optional[TvGenreResponse]:
    try:
        return TvGenreResponse(name=doc["name"], image=doc["image"])
    except (ValidationError, KeyError, TypeError, ValueError) as e:
        logger.warning("Skipping invalid tv_genres document %s: %s", doc.get("_id"), e)
        return None


def _title_object_id(title_id: str) -> ObjectId:
    if not ObjectId.is_valid(title_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid title ID",
        )
    return ObjectId(title_id)


@router.get("/titles", response_model=List[TvTitleResponse])
async def get_titles(current_user: Optional[str] = Depends(get_optional_active_user)):
    """Every active title, most popular first. Logged out: send authenticated=false."""
    db = get_database()
    docs = await db.tv_titles.find({"is_active": True}).to_list(length=None)
    age = await tv_more.viewer_age(db, current_user)
    docs = [d for d in docs if tv_more.allowed(d, age)]
    await _warm_cf(docs)
    played = await tv_popularity.scores(db)
    docs.sort(key=lambda d: (-tv_popularity.score(d, played), str(d["_id"])))
    profiles = await _profiles(db, docs)
    titles = [t for t in (_title_response(doc, current_user or "anon", profiles, played) for doc in docs)
              if t is not None]
    if await tv_more.on(db, "tv_loves"):
        counts = await tv_more.love_counts(db)
        for t in titles:
            t.loves = counts.get(ObjectId(t.id), 0)
    await _extras(db, titles, docs)
    if await tv_more.on(db, "tv_downloads"):
        by_id = {str(d["_id"]): d for d in docs}
        for t in titles:
            d = by_id.get(t.id) or {}
            t.downloadable = tv_more.downloadable(d)
            for season in t.seasons:
                for e in season.episodes:
                    e.downloadable = tv_more.downloadable(_raw_episode(d, e.id))
    return titles


async def _extras(db, titles: List[TvTitleResponse], docs: List[dict]) -> None:
    """2.3.63 switches: episodes from one film (tv_parts), clips (tv_clip_it),
    Finish the Story (tv_story). Off: the fields stay empty, as before."""
    from app.services import creator_push, tv_cf, tv_parts
    parts_on = await creator_push.on(db, "tv_parts")
    clips_on = await creator_push.on(db, "tv_clip_it")
    story_on = await creator_push.on(db, "tv_story")
    by_id = {str(d["_id"]): d for d in docs}
    stories = {}
    if story_on:
        ids = [ObjectId(d["story"]["challenge_id"]) for d in docs
               if isinstance(d.get("story"), dict) and ObjectId.is_valid(str(d["story"].get("challenge_id") or ""))]
        if ids:
            from app.services import challenges as ch_svc
            now = ch_svc._utcnow()
            async for ch in db.challenges.find({"_id": {"$in": ids}}):
                stories[str(ch["_id"])] = (ch, ch_svc.state(ch, now))
    for t in titles:
        d = by_id.get(t.id) or {}
        if not parts_on or tv_parts.has_episodes(d):
            t.parts = []
        t.clips_allowed = bool(clips_on and d.get("clips_allowed") is True and t.type != "series"
                               and tv_cf.valid_uid(d.get("cf_uid")) and d.get("cf_ready") is True)
        st = d.get("story") if story_on else None
        hit = stories.get(str((st or {}).get("challenge_id"))) if isinstance(st, dict) else None
        if hit:
            ch, state = hit
            winner = st.get("winner_video_id") if ObjectId.is_valid(str(st.get("winner_video_id") or "")) else None
            t.story = TvStory(challenge_id=str(ch["_id"]), hashtag=ch["hashtag"], title=ch.get("title") or "",
                              ends_at=ch.get("ends_at"), live=state == "live",
                              winner_video_id=winner, winner_name=(st.get("winner_name") or None) if winner else None)
        else:
            t.story = None


def _raw_episode(doc: dict, ep_id: str) -> dict:
    for s in doc.get("seasons") or []:
        for e in (s.get("episodes") or []) if isinstance(s, dict) else []:
            if isinstance(e, dict) and e.get("id") == ep_id:
                return e
    return {}


@router.get("/stream/{token}/{path:path}", include_in_schema=False)
async def stream_playlist(token: str, path: str):
    """Signed film playback (see app/services/tv_stream.py). No login header:
    the token in the link is the permission, and it expires."""
    db = get_database()
    try:
        body = await tv_stream.serve(db, token, path)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This link has expired")
    except tv_stream.NotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    except Exception:
        logger.exception("Could not serve Wano TV playlist %s", path)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Could not load the video")
    return Response(body, media_type="application/vnd.apple.mpegurl",
                    headers={"Cache-Control": "private, max-age=60"})


# Words people put in a title's genres that are really its format.
_NOT_GENRES = {"series", "movie", "movies", "film", "films", "tv show", "show"}


def _placeholder_image(url) -> bool:
    return not isinstance(url, str) or not url or "picsum.photos" in url or "placeholder" in url.lower()


@router.get("/genres", response_model=List[TvGenreResponse])
async def get_genres(current_user: Optional[str] = Depends(get_optional_active_user)):
    """Genres that have at least one title, in display order. "Series" and other
    format words are left out, and a genre still on placeholder artwork shows
    a picture from its most popular title instead of a blank tile."""
    db = get_database()
    docs = await db.tv_genres.find({"is_active": True}).sort("order", 1).to_list(
        length=None
    )
    titles = await db.tv_titles.find(
        {"is_active": True}, {"genres": 1, "popularity": 1, "trailer.thumbnail": 1, "backdrop": 1, "poster": 1}
    ).to_list(length=None)
    art: dict = {}
    for t in sorted(titles, key=lambda t: -(t.get("popularity") if isinstance(t.get("popularity"), (int, float)) else 0)):
        trailer = t.get("trailer") if isinstance(t.get("trailer"), dict) else {}
        pic = next((u for u in (trailer.get("thumbnail"), t.get("backdrop"), t.get("poster"))
                    if isinstance(u, str) and u.startswith("https://")), None)
        for g in t.get("genres") or []:
            if isinstance(g, str) and g not in art:
                art[g] = pic
    out = []
    for doc in docs:
        name = doc.get("name")
        if not isinstance(name, str) or name.strip().lower() in _NOT_GENRES or name not in art:
            continue
        if _placeholder_image(doc.get("image")) and art.get(name):
            doc = {**doc, "image": art[name]}
        g = _genre_response(doc)
        if g is not None:
            out.append(g)
    return out


@router.get("/history", response_model=List[TvTitleResponse])
async def get_history(current_user: str = Depends(get_current_active_user)):
    """Titles the user has started watching, most recent first."""
    db = get_database()
    rows = await db.tv_watch_history.find(
        {"user_id": ObjectId(current_user)}, {"title_id": 1, "last_episode": 1}
    ).sort("watched_at", -1).limit(HISTORY_LIMIT).to_list(length=None)

    title_ids = [row["title_id"] for row in rows]
    docs = await db.tv_titles.find(
        {"_id": {"$in": title_ids}, "is_active": True}
    ).to_list(length=None)
    age = await tv_more.viewer_age(db, current_user)
    docs = [d for d in docs if tv_more.allowed(d, age)]
    await _warm_cf(docs)
    by_id = {doc["_id"]: doc for doc in docs}
    profiles = await _profiles(db, docs)

    # Keep the history order; skip titles that have since been taken down.
    out = []
    for row in rows:
        doc = by_id.get(row["title_id"])
        t = _title_response(doc, current_user, profiles) if doc else None
        if t is not None:
            if isinstance(row.get("last_episode"), str) and any(
                    e.id == row["last_episode"] for season in t.seasons for e in season.episodes):
                t.last_episode = row["last_episode"]
            out.append(t)
    await _extras(db, out, docs)
    return out


def _has_episode(doc: dict, episode: str) -> bool:
    for season in doc.get("seasons") or []:
        if isinstance(season, dict):
            for ep in season.get("episodes") or []:
                if isinstance(ep, dict) and ep.get("id") == episode and tv_release.released(ep):
                    return True
    return False


@router.post("/history/{title_id}", response_model=TvWatchResponse)
async def record_watch(
    title_id: str,
    episode: Optional[str] = Query(None, pattern=r"^s\d{1,3}e\d{1,4}$"),
    current_user: str = Depends(get_current_active_user),
):
    """Called when the user starts playing a title (and, for a series, which
    episode); moves it to the top of History. Counts as a play."""
    db = get_database()
    object_id = _title_object_id(title_id)

    doc = await db.tv_titles.find_one(
        {"_id": object_id, "is_active": True}, {"_id": 1, "seasons": 1}
    )
    if not doc or (episode and not _has_episode(doc, episode)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Title not found",
        )

    now = datetime.utcnow()
    update = {"$set": {"watched_at": now}, "$setOnInsert": {"first_watched_at": now}}
    if episode:
        update["$set"]["last_episode"] = episode
    await db.tv_watch_history.update_one(
        {"user_id": ObjectId(current_user), "title_id": object_id}, update, upsert=True,
    )
    await tv_popularity.record_play(db, object_id, current_user, logged_in=True)
    return TvWatchResponse(title_id=title_id, watched_at=now, episode=episode)


@router.post("/titles/{title_id}/play")
async def record_play(
    title_id: str,
    request: Request,
    current_user: Optional[str] = Depends(get_optional_active_user),
    x_device_id: Optional[str] = Header(None, alias="X-Device-Id"),
):
    """Called when playback starts, logged in or not. Feeds popularity; a viewer
    counts once per title per day. Logged out with no device id: not counted."""
    from app.api.v1.videos import _client_ip
    db = get_database()
    object_id = _title_object_id(title_id)
    if not await db.tv_titles.find_one({"_id": object_id, "is_active": True}, {"_id": 1}):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Title not found")
    viewer = current_user or recommendations.anon_id(x_device_id)
    if not viewer:
        return {"counted": False}
    counted = await tv_popularity.record_play(db, object_id, viewer, logged_in=bool(current_user),
                                              ip=_client_ip(request))
    return {"counted": counted}


# ---------------------------------------------------------------- Wano TV strip

from pydantic import BaseModel as _BM, ConfigDict as _CD  # noqa: E402
from typing import Literal as _Lit  # noqa: E402


class StripEventIn(_BM):
    model_config = _CD(extra="forbid")
    title_id: str
    kind: _Lit["shown", "tap", "close"]


async def _strip_on(db) -> None:
    from app.services import creator_push
    await creator_push.require(db, "tv_strip")


@router.get("/strip")
async def strip_config(current_user: Optional[str] = Depends(get_optional_active_user)):
    """What the Wano TV strip shows, on whose posts, and its rules (tv_strip)."""
    from app.services import tv_strip
    db = get_database()
    await _strip_on(db)
    return await tv_strip.config(db, current_user)


@router.post("/strip/event")
async def strip_event(body: StripEventIn, request: Request,
                      current_user: Optional[str] = Depends(get_optional_active_user)):
    from app.services import tv_strip
    db = get_database()
    await _strip_on(db)
    who = current_user or ("ip:" + (request.client.host if request.client else "?"))
    return {"counted": await tv_strip.record(db, who, body.title_id[:40], body.kind)}


class PlaybackEventIn(_BM):
    model_config = _CD(extra="forbid")
    session: str = Field(..., pattern=r"^[a-zA-Z0-9-]{16,64}$")
    kind: _Lit["trailer_start", "play_start", "progress", "complete", "error"]
    # s1e2 = a series episode; p3 = episode 3 of a film watched as episodes (tv_parts).
    episode: Optional[str] = Field(None, pattern=r"^(s\d{1,3}e\d{1,4}|p\d{1,3})$")
    trailer: bool = False
    position: float = Field(0, ge=0, le=43200, allow_inf_nan=False)
    duration: float = Field(0, ge=0, le=43200, allow_inf_nan=False)
    # 2.3.63: what went wrong when kind is "error" (the player's message), to find
    # films that don't play on some phones.
    detail: Optional[str] = Field(None, max_length=300)
    platform: Optional[_Lit["ios", "android", "web"]] = None


@router.post("/titles/{title_id}/events")
async def playback_event(title_id: str, body: PlaybackEventIn,
                         current_user: Optional[str] = Depends(get_optional_active_user),
                         x_device_id: Optional[str] = Header(None, alias="X-Device-Id"),
                         cf_ipcountry: Optional[str] = Header(None, alias="CF-IPCountry")):
    from app.services import tv_analytics, tv_reports
    viewer = current_user or recommendations.anon_id(x_device_id)
    country = await tv_reports.viewer_country(get_database(), current_user, cf_ipcountry)
    return await tv_analytics.record(get_database(), title_id, viewer, body, country)


class ClipIn(_BM):
    model_config = _CD(extra="forbid")
    start: float = Field(..., ge=0, le=43200, allow_inf_nan=False)
    length: float = Field(30, ge=1, le=120, allow_inf_nan=False)
    caption: str = Field("", max_length=300)


@router.post("/titles/{title_id}/clip", status_code=201)
async def clip_it(title_id: str, body: ClipIn, current_user: str = Depends(get_current_active_user)):
    """tv_clip_it (app 2.3.63): post a moment of a film to your feed, linked to the film."""
    from app.services import tv_clip_it
    return await tv_clip_it.make(get_database(), current_user, title_id[:40], body.start, body.length, body.caption)
