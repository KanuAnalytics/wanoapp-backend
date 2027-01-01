from typing import Union, List, Optional
from datetime import datetime
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from app.core.database import get_database
from app.api.deps import get_current_user, get_optional_active_user, oauth2_scheme_optional
from app.services.metrics_service import metrics_buffer
from app.services import for_you, guest_safe, new_feed, post_writing, thumbnails, trending
from app.services.recommendations import viewer_id
from pydantic import BaseModel
from bson import ObjectId
import logging
logger = logging.getLogger(__name__)

router = APIRouter()

# Discover keeps followed creators in when fewer posts than this exist without them.
DISCOVER_MIN = 200
#deploy

# Fields the client may sort the v1 feed by; anything else falls back to created_at.
SORTABLE_FIELDS = {"created_at", "views_count", "likes_count"}

class FeedSound(BaseModel):
    id: Optional[str] = None
    title: Optional[str] = None
    uri: Optional[str] = None
    artist: Optional[str] = None

class FeedVideo(BaseModel):
    id: str
    creator_id: str
    title: Optional[str] = None
    description: Optional[str] = None
    thumbnail: Optional[str] = None
    remoteUrl: Optional[str] = None
    remoteUrl_CF: Optional[str] = None
    media_type: str = "video"
    images: List[str] = []
    views_count: int
    likes_count: int
    comments_count: int = 0
    is_ad: bool = False
    # Include buffered counts
    buffered_views: int = 0
    buffered_likes: int = 0
    user: dict = {}
    has_liked: bool = False
    is_bookmarked: bool = False
    is_following: bool = False
    recomm_id: Optional[str] = None
    # For You only: which source picked it and the A/B variant (for measurement).
    source: Optional[str] = None
    variant: Optional[str] = None
    # 2.3.76, For You only: why this post is here ("why_labels") and whether the
    # app may offer "Follow" on it ("follow_nudge"). See app/services/feed_extras.py.
    why: Optional[str] = None
    nudge_ok: bool = False
    supports_landscape: bool = False
    created_at: Optional[datetime] = None
    # The song on the post, if one was picked. Older posts have none.
    sound: Optional[FeedSound] = None
    # New tab with include_own=true: the viewer's own recent posts, pinned on
    # top with "processing" or "live".
    pinned: bool = False
    status: Optional[str] = None
    # Replies: how many this post has, and (when it is one) the post it answers,
    # as {"video_id", "type", "username"}; null when that post is no longer visible.
    replies_count: int = 0
    reply_to: Optional[dict] = None
    # The creator (or an admin) says this post was made with AI (ai_label switch).
    ai_generated: bool = False
    # post_edit: the caption was changed after posting
    edited: bool = False
    # Show me (2.3.75): this post answers a request. {"text", "asked_from",
    # "asked_by", "waiting"}; the app shows "Requested from London · 23 waiting".
    show_me: Optional[dict] = None
    # Trending board only (feed_fx): place on the chart, places moved since about
    # a day ago ("new" if it wasn't on it), views in roughly the last hour.
    rank: Optional[int] = None
    rank_change: Optional[Union[int, str]] = None
    views_last_hour: Optional[int] = None
    # Posts: writing (post_writing switch): {"lines": [...], "card": "green", "language": "Luganda"}.
    writing: Optional[dict] = None
    # 2.3.82 ("promote"): a business paid to show this post. {"name", "promo_id",
    # "business_id"}; the app shows "Sponsored · name" and "Not interested".
    # Only sent to apps that ask with sponsored=1.
    sponsor: Optional[dict] = None
    # order_button (2.3.83): {item, price, currency, label} on an approved business's post.
    order: Optional[dict] = None
    # bring_in: "First posted on TikTok · Mar 2026" for a video made for another app.
    first_posted_on: Optional[str] = None


def _count(value) -> int:
    """A counter from a document that may hold junk (None, strings, negatives)."""
    try:
        n = int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0
    return max(n, 0)


def _text(value) -> Optional[str]:
    if value is None:
        return None
    return value if isinstance(value, str) else str(value)


def _first_posted_on(video: dict) -> Optional[str]:
    from app.services import bring_in
    return bring_in.label(video)


def promote_label(p: dict) -> dict:
    from app.services import promote
    return promote.label_for(p)


def _feed_video(video: dict, **fields) -> FeedVideo:
    """
    Build a FeedVideo from a projected (or raw) video document. Older documents
    can be missing fields or hold null in them, so every value falls back to a
    safe default instead of failing validation for the whole page.
    """
    sound = video.get("sound")
    thumbnail = video.get("thumbnail")
    if thumbnail is None and isinstance(video.get("urls"), dict):
        thumbnail = video["urls"].get("thumbnail")
    images = video.get("images")
    return FeedVideo(
        creator_id=str(video.get("creator_id")),
        title=_text(video.get("title")),
        description=_text(video.get("description")),
        thumbnail=thumbnails.best_thumbnail(video, thumbnail if isinstance(thumbnail, str) else None),
        views_count=_count(video.get("views_count")),
        likes_count=_count(video.get("likes_count")),
        comments_count=_count(video.get("comments_count")),
        remoteUrl=video.get("remoteUrl") if isinstance(video.get("remoteUrl"), str) else None,
        remoteUrl_CF=video.get("remoteUrl_CF") if isinstance(video.get("remoteUrl_CF"), str) else None,
        media_type=video.get("media_type") if isinstance(video.get("media_type"), str) else "video",
        images=[i for i in images if isinstance(i, str)] if isinstance(images, list) else [],
        user=video.get("user") if isinstance(video.get("user"), dict) else {},
        supports_landscape=bool(video.get("supports_landscape")),
        created_at=video.get("created_at"),
        sound=sound if isinstance(sound, dict) and sound.get("title") else None,
        writing=post_writing.writing_for_feed(video),
        first_posted_on=_first_posted_on(video),
        **fields,
    )


async def _with_replies(videos: List["FeedVideo"]) -> List["FeedVideo"]:
    """Fills replies_count, reply_to and ai_generated for a page (one extra query). Never
    breaks the feed: on any error the page goes out without them."""
    try:
        from app.services import replies
        ids = [ObjectId(v.id) for v in videos if ObjectId.is_valid(v.id)]
        if not ids:
            return videos
        db = get_database()
        docs = await db.videos.find({"_id": {"$in": ids}},
                                    {"remix_count": 1, "reply_to": 1, "ai_generated": 1, "show_me": 1, "edited_at": 1,
                                     "order": 1, "creator_id": 1}).to_list(len(ids))
        by_id = {str(d["_id"]): d for d in docs}
        links = await replies.feed_links(db, docs)
        from app.services import features
        current = await features.current(db)
        ai_on = current.get("ai_label") is True
        show_me_on = current.get("show_me") is True
        edit_on = await features.is_on(db, "post_edit")
        from app.services import order_button
        orders = await order_button.for_page(db, {v.id: by_id[v.id] for v in videos if v.id in by_id}) if await features.is_on(db, order_button.SWITCH) else {}
        for v in videos:
            d = by_id.get(v.id)
            if not d:
                continue
            v.replies_count = replies.count_of(d)
            v.reply_to = links.get(d["_id"])
            v.ai_generated = ai_on and d.get("ai_generated") is True
            v.edited = edit_on and bool(d.get("edited_at"))
            v.order = orders.get(v.id)
            sm = d.get("show_me")
            if isinstance(sm, dict) and isinstance(sm.get("text"), str) and show_me_on:
                v.show_me = {"text": sm["text"][:200], "asked_from": sm.get("asked_from") if isinstance(sm.get("asked_from"), str) else None,
                             "asked_by": sm.get("asked_by") if isinstance(sm.get("asked_by"), str) else None,
                             "waiting": int(sm.get("waiting") or 0) if isinstance(sm.get("waiting"), int) else 0}
    except Exception:
        logger.exception("Could not add reply info to a feed page")
    return videos


@router.get("/", response_model=List[FeedVideo])
@guest_safe.adults_only_for_guests
async def get_feed(
    response: Response,
    current_user: Optional[str] = Depends(get_optional_active_user),
    skip: int = Query(0, ge=0, le=100_000),
    limit: int = Query(20, ge=1, le=50),
    cursor: Optional[str] = Query(None, max_length=512),
    user_id: Optional[str] = None,
    video_id: Optional[str] = None,
    saved: bool = False,
    exclude_following: bool = False,
    sorted_by: Optional[str] = None,
    exclude_watched: bool = False,
    include_own: bool = False,
    group_id: Optional[str] = Query(None, max_length=40),
    group_start: Optional[str] = Query(None, max_length=40),
    challenge_id: Optional[str] = Query(None, max_length=40),
    challenge_start: Optional[str] = Query(None, max_length=40),
    country: Optional[str] = Query(None, max_length=2),
    language: Optional[str] = Query(None, max_length=8),
):
    """Get personalized video feed, videos from a specific user, or saved videos.

    group_id (2.3.78): the Wano videos shared in one group (members only), newest
    first, so a video opened from a group keeps you among that group's videos.
    group_start (sent with every page) is the video that was opened: it leads the
    first page (with video_id) and is left out of the rest.

    The New tab: send cursor=start, then the X-Next-Cursor header from each
    response. Without a cursor it pages by skip, as older app builds do."""
    db = get_database()
    if cursor is not None and (saved or (sorted_by or "created_at") != "created_at"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="cursor works only with the newest-first feed")
    next_cursor = None
    pinned_docs = []

    if user_id is not None and not ObjectId.is_valid(user_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid user_id format",
        )
    if video_id is not None and not ObjectId.is_valid(video_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid video_id format",
        )

    user_doc = None
    liked_video_ids = set()
    bookmarked_video_ids = set()
    blocked_users = []
    blocked_by = []
    following_ids = set()

    if current_user:
        user_doc = await db.users.find_one(
            {"_id": ObjectId(current_user)},
            {
                "liked_videos": 1,
                "bookmarked_videos": 1,
                "blocked_users": 1,
                "blocked_by": 1,
                "following": 1,
            },
        ) or {}

        liked_video_ids = set(str(v) for v in user_doc.get("liked_videos", []))
        bookmarked_video_ids = set(str(v) for v in user_doc.get("bookmarked_videos", []))
        blocked_users = user_doc.get("blocked_users", [])
        blocked_by = user_doc.get("blocked_by", [])
        following_ids = set(str(v) for v in user_doc.get("following", []))

    # Single unified pipeline that handles all scenarios
    if group_id is not None:
        docs, has_more = await _group_videos(db, current_user, group_id, group_start or video_id, skip, limit)
        saved = False
    elif challenge_id is not None:
        # challenge_live (2.3.82): swipe through a challenge's entries, best first.
        docs, has_more = await _challenge_videos(db, current_user, challenge_id, challenge_start or video_id, skip, limit)
        saved = False
    elif saved:
        if not current_user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required to access saved videos",
            )
        # Saved videos are private to their owner: always the caller's own
        # list, whatever user_id says.
        viewer_oid = ObjectId(current_user)
        raw_saved = (user_doc or {}).get("bookmarked_videos") or []
        # has_more comes from the raw slice, before inactive/private videos
        # are filtered out, so a page with hidden entries still pages on.
        has_more = len(raw_saved[skip:skip + limit]) == limit
        pipeline = [
            {"$match": {"_id": viewer_oid}},
            {
            "$project": {
                "bookmarked_videos": {
                "$slice": ["$bookmarked_videos", skip, limit]
                }
            }
            },
            {
            "$lookup": {
                "from": "videos",
                "localField": "bookmarked_videos",
                "foreignField": "_id",
                "as": "videos",
            }
            },
            {"$unwind": "$videos"},
            {"$match": {
            "videos.is_active": True,
            "$and": [
                {"$or": [
                    {"videos.isReadyToStream": True},
                    {"videos.isReadyToStream": {"$exists": False}}
                ]},
                # A post saved while public and since made private stays
                # visible only to its creator.
                {"$or": [
                    {"videos.privacy": "public"},
                    {"videos.creator_id": viewer_oid},
                ]},
            ],
            }},
            # The creator, so saved posts show who posted them like the other feeds do.
            {
                "$lookup": {
                    "from": "users",
                    "localField": "videos.creator_id",
                    "foreignField": "_id",
                    "as": "creator",
                }
            },
            {"$unwind": {"path": "$creator", "preserveNullAndEmptyArrays": True}},
            {
                "$addFields": {
                    "videos.user": {
                        "username": "$creator.username",
                        "display_name": "$creator.display_name",
                        "profile_picture": "$creator.profile_picture",
                        "is_active": "$creator.is_active", "tier": "$creator.tier",
                    }
                }
            },
            {"$project": {"videos": 1}},
        ]
        docs = await db.users.aggregate(pipeline).to_list(length=limit)
    else:
        # For all other cases, use videos collection with dynamic match conditions
        match_conditions = {
            "is_active": True,
            "$and": [new_feed.ready_filter()],
        }

        if user_id:
            # Get videos from specific user
            match_conditions.update(
                {
                    "creator_id": ObjectId(user_id),
                    "privacy": "public",
                }
            )
        elif current_user:
            # Get personalized feed
            # Exclude blocked users, the current user's own videos, and (optionally) followed creators
            exclude_creator_ids = set(blocked_users + blocked_by)
            exclude_creator_ids.add(ObjectId(current_user))
            if exclude_following:
                user_following_ids = user_doc.get("following", []) if user_doc else []
                following_oids = {ObjectId(uid) for uid in user_following_ids if ObjectId.is_valid(str(uid))}
                # Discover hides people you already follow. Someone who follows
                # nearly everyone (the founder's account follows thousands) was
                # left with an empty Discover. When fewer than DISCOVER_MIN posts
                # exist outside the people they follow, followed creators stay in.
                # The check stops counting at DISCOVER_MIN, so it stays cheap.
                if following_oids:
                    outside = await db.videos.count_documents(
                        {"is_active": True, "privacy": "public",
                         "creator_id": {"$nin": list(exclude_creator_ids | following_oids)}},
                        limit=DISCOVER_MIN)
                    if outside >= DISCOVER_MIN:
                        exclude_creator_ids.update(following_oids)

            match_conditions.update({"privacy": "public"})
            # bring_in.py: posts made for another app aren't "new"; ones showing another app's logo
            # reach followers only.
            match_conditions["brought_in"] = {"$exists": False}
            match_conditions["reach_limited"] = {"$ne": True}
            # Political posts reach people who follow the writer, not strangers (post_writing).
            followed = [ObjectId(u) for u in (user_doc or {}).get("following", []) if ObjectId.is_valid(str(u))]
            match_conditions["$or"] = [{"political": {"$ne": True}}, {"creator_id": {"$in": followed[:2000]}}]
            # "teen_reach": under-16 creators reach people who follow them, not strangers (like TikTok).
            from app.services import teen_reach
            young = set(await teen_reach.all_young(db)) - set(followed) - {ObjectId(current_user)}
            if young:
                match_conditions.setdefault("$and", []).append({"creator_id": {"$nin": list(young)}})
            if exclude_creator_ids:
                match_conditions["creator_id"] = {"$nin": list(exclude_creator_ids)}
        else:
            # Anonymous feed: show public, active videos only (no political posts)
            match_conditions.update(
                {
                    "privacy": "public",
                    "political": {"$ne": True},
                    "brought_in": {"$exists": False},
                    "reach_limited": {"$ne": True},
                }
            )

        if country is not None and not user_id:
            # "country_hop" (app 2.3.82): one country's newest posts.
            from app.services import creator_push, feed_tune
            await creator_push.require(db, feed_tune.HOP_SWITCH)
            match_conditions["country"] = {"$in": [feed_tune.country_param(country),
                                                   feed_tune.country_param(country).lower()]}
            # Posts from creators with no country saved were stamped "NG" by default.
            unknown = await feed_tune.unknown_country_creators(db)
            if unknown:
                cid = match_conditions.get("creator_id")
                if isinstance(cid, dict) and "$nin" in cid:
                    match_conditions["creator_id"] = {"$nin": list(cid["$nin"]) + unknown}
                else:
                    match_conditions["$and"] = list(match_conditions.get("$and") or []) + [
                        {"creator_id": {"$nin": unknown}}]

        if language is not None and not user_id:
            # "language_hop" (app 2.3.84): the newest posts in one spoken language.
            from app.services import creator_push, language_hop
            await creator_push.require(db, language_hop.SWITCH)
            code = language_hop.clean(language)
            match_conditions["$and"] = list(match_conditions.get("$and") or []) + [language_hop.match(code)]

        # sorted_by lands straight in $sort, so an unrecognised field name means an
        # unindexed in-memory sort (capped at 32MB). Fall back to created_at instead.
        # The _id tiebreaker keeps $skip/$limit paging stable: without it, docs sharing
        # a sort value have no defined order between requests, so a page boundary can
        # repeat or drop videos.
        sort_field = sorted_by if sorted_by in SORTABLE_FIELDS else "created_at"
        sort_stage = {sort_field: -1, "_id": -1}

        # Exclusion only makes sense for the generic discovery feed -- a
        # profile grid (user_id) should show all of a creator's videos, and
        # saved videos are handled in the branch above entirely. Anonymous
        # requests have no stable identity to key watch_history on.
        #
        # exclude_watched is an explicit client opt-in, not just "has a
        # current_user": an app build that predates this feature sends
        # neither this flag, and keeps computing skip locally exactly as
        # before. Gating on it means an unupdated client gets byte-for-byte
        # its old behavior until it ships the exclusion-aware code.
        apply_watch_filter = bool(current_user) and not user_id and exclude_watched

        # skip/limit stay exactly as-is regardless of filtering: this pipeline
        # doesn't backfill past `limit` to compensate for filtered-out
        # videos, so the raw window a page covers is always [skip, skip+limit)
        # -- unaffected by how many of those turn out to be watched. That
        # keeps skip stable across pages at the cost of pages sometimes
        # coming back shorter than `limit` (or empty) when several of the
        # raw candidates happen to already be watched.
        project = {
                    "_id": {"$toString": "$_id"},
                    "creator_id": {"$toString": "$creator_id"},
                    "title": 1,
                    "description": 1,
                    "remoteUrl": 1,
                    "remoteUrl_CF": 1,
                    "views_count": 1,
                    "likes_count": 1,
                    "comments_count": 1,
                    "created_at": 1,
                    "thumbnail": "$urls.thumbnail",
                    "media_type": {"$ifNull": ["$media_type", "video"]},
                    "images": {"$ifNull": ["$images", []]},
                    "sound": 1, "writing": 1, "brought_in": 1, "first_posted": 1,
                    "is_active": 1,
                    "supports_landscape": 1,
                    "user": {
                        "username": "$creator.username",
                        "display_name": "$creator.display_name",
                        "profile_picture": "$creator.profile_picture",
                        "is_active": "$creator.is_active", "tier": "$creator.tier"
                    },
        }

        first_page = cursor == new_feed.START or (cursor is None and skip == 0)
        featured_slot = 1 if video_id and first_page else 0
        if include_own and current_user and not user_id and first_page and sort_field == "created_at":
            pinned_docs = await new_feed.own_pinned(db, current_user, project)
            if cursor is not None:
                # Always leave at least one slot for the feed itself.
                pinned_docs = pinned_docs[:max(0, limit - 1 - featured_slot)]
        # With a cursor, pinned and shared posts take slots from the page rather
        # than pushing posts off its end (those would be skipped by the cursor).
        reserve = len(pinned_docs) + featured_slot

        if cursor is not None:
            docs, next_cursor = await new_feed.cursor_page(
                db, match_conditions, limit=max(1, limit - reserve), cursor=cursor,
                viewer=None if user_id else current_user,
                exclude_watched=apply_watch_filter, cap_creators=not user_id, project=project,
                exclude=[ObjectId(video_id)] if video_id and first_page else None,
            )
            has_more = next_cursor is not None
            apply_watch_filter = False   # already applied while paging
        else:
            new_tab = not user_id and sort_field == "created_at"
            skip_match = match_conditions if user_id else await new_feed.skip_exclusions(
                db, match_conditions, current_user, floods=new_tab)
            pipeline = [
                {"$match": skip_match},
                {"$sort": sort_stage},
                {"$skip": skip},
                {"$limit": limit},
                {"$lookup": {"from": "users", "localField": "creator_id",
                             "foreignField": "_id", "as": "creator"}},
                {"$unwind": {"path": "$creator", "preserveNullAndEmptyArrays": True}},
                {"$project": project},
            ]
            docs = await db.videos.aggregate(pipeline).to_list(length=limit)
        # Captured before watch-filtering below can shrink docs: has_more
        # reflects whether the raw skip/limit window was actually full, not
        # how many of those survived filtering. Those are different
        # questions once filtering happens post-fetch -- a full raw window
        # with 3 watched videos filtered out still means more content exists
        # at the next skip, even though this page comes back short.
            has_more = len(docs) == limit

            # Bounded to this batch's own ids -- never the user's full watch
            # history -- so this stays cheap no matter how much they've
            # watched in total. "Not interested" always applies; watched
            # posts only when the client opted in.
            if current_user and docs and not user_id:
                candidate_ids = [ObjectId(d["_id"]) for d in docs]
                q = {"user_id": ObjectId(current_user), "video_id": {"$in": candidate_ids}}
                if not apply_watch_filter:
                    q["not_interested"] = True
                rows = [w async for w in db.watch_history.find(q, {"video_id": 1, "not_interested": 1})]
                never = {str(w["video_id"]) for w in rows if w.get("not_interested") is True}
                watched = {str(w["video_id"]) for w in rows} - never
                fresh = [d for d in docs if d["_id"] not in never and d["_id"] not in watched]
                # Someone who has watched nearly everything would otherwise get
                # empty pages one after another (Discover looked dead). Unseen
                # posts come first; watched ones fill the page back up.
                if apply_watch_filter and len(fresh) < (len(docs) + 1) // 2:
                    fresh += [d for d in docs if d["_id"] in watched]
                docs = fresh
            # Posts of accounts that were deactivated before their posts were.
            if not user_id:
                docs = [d for d in docs if (d.get("user") or {}).get("is_active") is not False]
            if new_tab:
                docs = new_feed.spread(docs)

    videos = []
    for doc in docs:
        # For saved videos, video data is in doc["videos"], otherwise it's directly in doc
        video = doc.get("videos", doc) if saved else doc
        feed_video_id = str(video["_id"])
        has_liked = feed_video_id in liked_video_ids
        is_bookmarked = feed_video_id in bookmarked_video_ids
        is_following = str(video["creator_id"]) in following_ids
        # Get buffered counts
        buffered = await metrics_buffer.get_buffered_counts(feed_video_id)
        videos.append(
            _feed_video(
                video,
                id=feed_video_id,
                is_ad=False,
                buffered_views=buffered["views"],
                buffered_likes=buffered["likes"],
                has_liked=has_liked,
                is_bookmarked=is_bookmarked,
                is_following=is_following,
            )
        )

    if pinned_docs:
        pinned_ids = {str(d["_id"]) for d in pinned_docs}
        videos = [v for v in videos if v.id not in pinned_ids]
        pins = []
        for d in pinned_docs:
            pid = str(d["_id"])
            buffered = await metrics_buffer.get_buffered_counts(pid)
            pins.append(_feed_video(
                d, id=pid, is_ad=False, buffered_views=buffered["views"], buffered_likes=buffered["likes"],
                has_liked=pid in liked_video_ids, is_bookmarked=pid in bookmarked_video_ids,
                is_following=False, pinned=True, status=d.get("_pin_status"),
            ))
        videos = pins + videos
    # Skip paging can't give slots back, so there the pins sit on top of a full page.
    page_cap = limit if cursor is not None else limit + len(pinned_docs)
    videos = videos[:page_cap]

    # The post that was tapped leads the first page the app asks for. Grids
    # (Discover, profiles, Trending) open the watch screen at the tile's own
    # position (skip=N) and send video_id only with that first request, so
    # this must not depend on skip being 0: when it did, every tile but the
    # first opened whatever post sat at position N of a fresh list.
    if video_id and cursor in (None, new_feed.START):
        featured_pipeline = [
            {
                "$match": {
                    "_id": ObjectId(video_id),
                    "is_active": True,
                    "$or": [
                        {"isReadyToStream": True},
                        {"isReadyToStream": {"$exists": False}},
                    ],
                }
            },
            {
                "$lookup": {
                    "from": "users",
                    "localField": "creator_id",
                    "foreignField": "_id",
                    "as": "creator",
                }
            },
            {
                "$unwind": {
                    "path": "$creator",
                    "preserveNullAndEmptyArrays": True,
                }
            },
            {
                "$project": {
                    "_id": {"$toString": "$_id"},
                    "creator_id": {"$toString": "$creator_id"},
                    "title": 1,
                    "description": 1,
                    "remoteUrl": 1,
                    "remoteUrl_CF": 1,
                    "views_count": 1,
                    "likes_count": 1,
                    "comments_count": 1,
                    "thumbnail": "$urls.thumbnail",
                    "media_type": {"$ifNull": ["$media_type", "video"]},
                    "images": {"$ifNull": ["$images", []]},
                    "sound": 1, "writing": 1, "brought_in": 1, "first_posted": 1,
                    "privacy": 1,
                    "supports_landscape": 1,
                    "created_at": 1,
                    "user": {
                        "username": "$creator.username",
                        "display_name": "$creator.display_name",
                        "profile_picture": "$creator.profile_picture",
                        "is_active": "$creator.is_active", "tier": "$creator.tier",
                    },
                }
            },
        ]

        featured_doc = await db.videos.aggregate(featured_pipeline).to_list(length=1)
        if featured_doc:
            featured = featured_doc[0]
            if featured.get("privacy") == "public" or (
                current_user and str(featured.get("creator_id")) == current_user
            ):
                featured_id = str(featured["_id"])
                buffered = await metrics_buffer.get_buffered_counts(featured_id)

                videos = [v for v in videos if v.id != featured_id]
                videos.insert(
                    0,
                    _feed_video(
                        featured,
                        id=featured_id,
                        is_ad=False,
                        buffered_views=buffered["views"],
                        buffered_likes=buffered["likes"],
                        has_liked=featured_id in liked_video_ids,
                        is_bookmarked=featured_id in bookmarked_video_ids,
                        is_following=str(featured["creator_id"]) in following_ids,
                    ),
                )
                if len(videos) > page_cap:
                    videos = videos[:page_cap]

    # Signals whether the raw skip/limit window was full, independent of the
    # returned list's length -- see the has_more comment above. v2 has no
    # equivalent header: Recombee already tops up short batches internally
    # (see get_feed_v2's fallback_result logic) and reports true exhaustion
    # as a genuinely empty response, so the client's existing empty-page
    # check is already a reliable signal there.
    response.headers["X-Has-More"] = "true" if has_more else "false"
    if next_cursor:
        response.headers["X-Next-Cursor"] = next_cursor

    return await _with_replies(videos)


async def _challenge_videos(db, current_user, challenge_id, video_id, skip: int, limit: int):
    """challenge_live: a challenge's entries in board order (the tapped one is put
    first by video_id). Same visibility as the challenge itself."""
    from app.services import challenges as csvc, creator_push as _cp
    if not ObjectId.is_valid(challenge_id) or not await _cp.on(db, csvc.LIVE_SWITCH):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Challenge not found")
    ch = await db.challenges.find_one({"_id": ObjectId(challenge_id)})
    if not ch:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Challenge not found")
    if await _cp.on(db, csvc.SPONSOR_SWITCH) and isinstance(ch.get("sponsor"), dict):
        viewer = await db.users.find_one({"_id": ObjectId(current_user)},
                                         {"localization": 1, "date_of_birth": 1}) if current_user else None
        if not csvc.sponsor_visible(ch, viewer):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Challenge not found")
    tapped = ObjectId(video_id) if video_id and ObjectId.is_valid(video_id) else None
    ids = [ObjectId(r["video_id"]) for r in await csvc._rows(db, ch) if ObjectId.is_valid(r.get("video_id", ""))]
    ids = [i for i in ids if i != tapped]
    from app.services import challenge_card
    if await _cp.on(db, challenge_card.SWITCH):
        ids = await challenge_card.fair_order(db, ids)     # every fresh entry gets a first audience
    page = ids[skip:skip + limit]
    has_more = len(ids) > skip + limit
    if not page:
        return [], has_more
    project = {
        "_id": {"$toString": "$_id"}, "creator_id": {"$toString": "$creator_id"}, "title": 1, "description": 1,
        "remoteUrl": 1, "remoteUrl_CF": 1, "views_count": 1, "likes_count": 1, "comments_count": 1, "created_at": 1,
        "thumbnail": "$urls.thumbnail", "media_type": {"$ifNull": ["$media_type", "video"]},
        "images": {"$ifNull": ["$images", []]}, "sound": 1, "writing": 1, "brought_in": 1, "first_posted": 1, "is_active": 1,
        "supports_landscape": 1,
        "user": {"username": "$creator.username", "display_name": "$creator.display_name",
                 "profile_picture": "$creator.profile_picture", "is_active": "$creator.is_active",
                 "tier": "$creator.tier", "date_of_birth": "$creator.date_of_birth"},
    }
    pipeline = [
        {"$match": {"_id": {"$in": page}, "is_active": True, "privacy": "public",
                    "moderation.state": {"$nin": ["held", "removed"]},
                    "$or": [{"isReadyToStream": True}, {"isReadyToStream": {"$exists": False}}]}},
        {"$lookup": {"from": "users", "localField": "creator_id", "foreignField": "_id", "as": "creator"}},
        {"$unwind": {"path": "$creator", "preserveNullAndEmptyArrays": True}},
        {"$project": project},
    ]
    found = {d["_id"]: d async for d in db.videos.aggregate(pipeline)}
    from app.services import guest_safe
    docs = []
    for i in page:
        d = found.get(str(i))
        if not d or (d.get("user") or {}).get("is_active") is False:
            continue
        if not current_user and not guest_safe.public_ok({"date_of_birth": (d.get("user") or {}).get("date_of_birth")}):
            continue                                  # signed out: 16+ creators only, as everywhere else
        (d.get("user") or {}).pop("date_of_birth", None)
        docs.append(d)
    return docs, has_more


async def _group_videos(db, current_user, group_id, video_id, skip: int, limit: int):
    """2.3.78: the public Wano videos shared in a group, newest first (the tapped
    one is put first by video_id, like any opened post). Members only."""
    from app.services import groups as gsvc
    if not current_user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sign in to see this group")
    await gsvc.require(db, current_user)
    _, g, _ = await gsvc._need(db, group_id, current_user)
    ids, seen = [], set()
    tapped = ObjectId(video_id) if video_id and ObjectId.is_valid(video_id) else None
    async for m in db.group_messages.find({"group_id": g["_id"], "kind": "post", "deleted": {"$ne": True},
                                           "hidden": {"$ne": True}}, {"post_id": 1}).sort("_id", -1).limit(500):
        pid = m.get("post_id")
        if isinstance(pid, ObjectId) and pid not in seen and pid != tapped:
            seen.add(pid)
            ids.append(pid)
    page = ids[skip:skip + limit]
    has_more = len(ids) > skip + limit
    if not page:
        return [], has_more
    project = {
        "_id": {"$toString": "$_id"}, "creator_id": {"$toString": "$creator_id"}, "title": 1, "description": 1,
        "remoteUrl": 1, "remoteUrl_CF": 1, "views_count": 1, "likes_count": 1, "comments_count": 1, "created_at": 1,
        "thumbnail": "$urls.thumbnail", "media_type": {"$ifNull": ["$media_type", "video"]},
        "images": {"$ifNull": ["$images", []]}, "sound": 1, "writing": 1, "brought_in": 1, "first_posted": 1, "is_active": 1, "supports_landscape": 1,
        "user": {"username": "$creator.username", "display_name": "$creator.display_name",
                 "profile_picture": "$creator.profile_picture", "is_active": "$creator.is_active",
                 "tier": "$creator.tier"},
    }
    pipeline = [
        {"$match": {"_id": {"$in": page}, "is_active": True, "privacy": "public",
                    "$or": [{"isReadyToStream": True}, {"isReadyToStream": {"$exists": False}}]}},
        {"$lookup": {"from": "users", "localField": "creator_id", "foreignField": "_id", "as": "creator"}},
        {"$unwind": {"path": "$creator", "preserveNullAndEmptyArrays": True}},
        {"$project": project},
    ]
    found = {d["_id"]: d async for d in db.videos.aggregate(pipeline)}
    docs = [found[str(i)] for i in page if str(i) in found and (found[str(i)].get("user") or {}).get("is_active") is not False]
    return docs, has_more


class NewCountCreator(BaseModel):
    id: str
    username: Optional[str] = None
    display_name: Optional[str] = None
    profile_picture: Optional[str] = None


class NewCount(BaseModel):
    count: int
    more: bool
    creators: List[NewCountCreator]
    newest_at: Optional[str] = None
    last_post_at: Optional[str] = None
    poll_after_seconds: int


@router.get("/new-count", response_model=NewCount)
@guest_safe.adults_only_for_guests
async def new_count(
    response: Response,
    since: str = Query(..., min_length=24, max_length=24,
                       description="id of the newest video the app is showing on New"),
    current_user: Optional[str] = Depends(get_optional_active_user),
):
    """For the "▲ 5 new videos" bubble on New: how many posts New would show above
    `since`, up to three of their creators, and when the last post was made (for
    "You're all caught up · last post 3h ago"). Poll every poll_after_seconds."""
    if not ObjectId.is_valid(since):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid since")
    db = get_database()
    match = {"is_active": True, "privacy": "public", "$and": [new_feed.ready_filter()]}
    if current_user:
        user_doc = await db.users.find_one({"_id": ObjectId(current_user)},
                                           {"blocked_users": 1, "blocked_by": 1, "following": 1}) or {}
        exclude = {ObjectId(current_user)}
        for key in ("blocked_users", "blocked_by"):
            exclude.update(x for x in (user_doc.get(key) or []) if isinstance(x, ObjectId))
        match["creator_id"] = {"$nin": list(exclude)}
        # "teen_reach": the bubble counts only what New shows (under-16s reach followers only).
        from app.services import teen_reach
        followed = {x for x in (user_doc.get("following") or []) if isinstance(x, ObjectId)}
        young = set(await teen_reach.all_young(db)) - followed - {ObjectId(current_user)}
        if young:
            match["$and"].append({"creator_id": {"$nin": list(young)}})
    result = await new_feed.new_count(db, match, ObjectId(since), current_user)
    response.headers["Cache-Control"] = "private, max-age=15"
    return result


RECOMBEE_SCENARIOS = {"for-you", "trending", "explore", "default"}


@router.get("/v2", response_model=List[FeedVideo])
@guest_safe.adults_only_for_guests
async def get_feed_v2(
    scenario: str,
    current_user: Optional[str] = Depends(get_optional_active_user),
    limit: int = Query(20, ge=1, le=50),
    next_recomm_id: Optional[str] = None,
    video_id: Optional[str] = None,
    sponsored: bool = False,
    x_device_id: Optional[str] = Header(None, alias="X-Device-Id"),
    response: Response = None,
):
    """For You feed. See app/services/for_you.py for how a page is put together.

    sponsored=1 (2.3.82+): this app shows the "Sponsored" label, so it may get a
    promoted post (app/services/promote.py decides who and how often)."""
    import asyncio
    import time as _time
    t0 = _time.perf_counter()
    db = get_database()
    viewer = viewer_id(current_user, x_device_id)
    # Recombee refuses a scenario that wasn't made in its admin (403), which
    # left that page with no personal picks. Anything else asks as For You.
    if scenario not in RECOMBEE_SCENARIOS:
        scenario = "for-you"

    featured = None
    if video_id and ObjectId.is_valid(video_id):
        f = await db.videos.find_one({"_id": ObjectId(video_id), "is_active": True},
                                     {"creator_id": 1, "privacy": 1})
        if f and (f.get("privacy") in ("public", "unlisted")
                  or (current_user and str(f.get("creator_id")) == current_user)):
            featured = f
        if featured and not current_user and not await guest_safe.adult_ids(db, [featured.get("creator_id")]):
            featured = None   # signed out: only posts by creators with a known birthday, 16+

    async def _user_doc():
        if not current_user:
            return {}
        return await db.users.find_one(
            {"_id": ObjectId(current_user)},
            {"liked_videos": 1, "bookmarked_videos": 1, "following": 1, "localization": 1,
             "created_at": 1, "date_of_birth": 1, "home_ground": 1, "promo_hidden": 1, "is_active": 1, "is_banned": 1},
        ) or {}

    # The page and the viewer's likes/follows at the same time.
    page, user_doc = await asyncio.gather(
        for_you.build_page(
            db, viewer=viewer, current_user=current_user, scenario=scenario, limit=limit,
            next_recomm_id=next_recomm_id, featured=featured,
        ),
        _user_doc(),
    )
    t_build = _time.perf_counter()
    items = ([{"id": str(featured["_id"]), "source": "featured"}] if featured else []) + page.items
    if sponsored and current_user and len(items) >= 2:
        from app.services import promote
        promo = await promote.pick(db, viewer, user_doc, {items[0]["id"]} if featured else set())
        if promo:
            # Already on the page by itself: it's shown once, as the sponsored one.
            items = [it for it in items if it["id"] != str(promo["video_id"])]
            # Never the first post on a page: always after at least two real ones.
            items.insert(min(2, len(items)), {"id": str(promo["video_id"]), "source": "sponsored", "promo": promo})
    if not items:
        return []
    liked_video_ids = set(str(v) for v in user_doc.get("liked_videos", []))
    bookmarked_video_ids = set(str(v) for v in user_doc.get("bookmarked_videos", []))
    following_ids = set(str(v) for v in user_doc.get("following", []))

    oids = [ObjectId(it["id"]) for it in items]
    pipeline = [
        {"$match": {"_id": {"$in": oids}, "is_active": True}},
        {"$lookup": {"from": "users", "localField": "creator_id", "foreignField": "_id", "as": "creator"}},
        {"$unwind": {"path": "$creator", "preserveNullAndEmptyArrays": True}},
        {"$project": {
            "_id": {"$toString": "$_id"},
            "creator_id": {"$toString": "$creator_id"},
            "title": 1, "description": 1, "remoteUrl": 1, "remoteUrl_CF": 1,
            "views_count": 1, "likes_count": 1, "comments_count": 1,
            "thumbnail": "$urls.thumbnail",
            "media_type": {"$ifNull": ["$media_type", "video"]},
            "images": {"$ifNull": ["$images", []]},
            "sound": 1, "writing": 1, "brought_in": 1, "first_posted": 1, "supports_landscape": 1, "created_at": 1, "country": 1,
            "user": {
                "username": "$creator.username",
                "display_name": "$creator.display_name",
                "profile_picture": "$creator.profile_picture",
                "is_active": "$creator.is_active", "tier": "$creator.tier",
            },
            # Server-side only (follow_nudge): never sent to the app.
            "_creator_check": {"date_of_birth": "$creator.date_of_birth", "is_active": "$creator.is_active",
                               "is_banned": "$creator.is_banned", "deleted_at": "$creator.deleted_at"},
        }},
    ]
    from app.services import feed_extras, features
    (docs, switches) = await asyncio.gather(db.videos.aggregate(pipeline).to_list(length=len(oids)), features.current(db))
    why_on, nudge_on = switches.get(feed_extras.WHY_SWITCH) is True, switches.get(feed_extras.NUDGE_SWITCH) is True
    doc_map = {d["_id"]: d for d in docs}
    viewer_country = (user_doc.get("localization") or {}).get("country") if isinstance(user_doc.get("localization"), dict) else None

    videos, served = [], []
    for it in items:
        video = doc_map.get(it["id"])
        if not video:
            continue
        buffered = await metrics_buffer.get_buffered_counts(it["id"])
        videos.append(_feed_video(
            video,
            id=it["id"],
            buffered_views=buffered["views"],
            buffered_likes=buffered["likes"],
            has_liked=it["id"] in liked_video_ids,
            is_bookmarked=it["id"] in bookmarked_video_ids,
            is_following=str(video["creator_id"]) in following_ids,
            recomm_id=page.recomm_id,
            source=it.get("source"),
            variant=page.variant,
            why=(f"Sponsored · {it['promo'].get('business') or 'a business'}" if it.get("promo") else
                 feed_extras.why(it.get("source"), video.get("country") if isinstance(video.get("country"), str) else None,
                                 viewer_country if isinstance(viewer_country, str) else None) if why_on else None),
            nudge_ok=False if it.get("promo") else (
                feed_extras.nudge_ok(video.get("_creator_check"), str(video.get("creator_id")), current_user,
                                     following_ids) if nudge_on else False),
            sponsor=promote_label(it["promo"]) if it.get("promo") else None,
        ))
        if it.get("promo"):
            from app.services import promote
            await promote.count_reach(db, viewer, it["promo"])
        served.append(it)
        if len(videos) >= limit:
            break

    _, out = await asyncio.gather(
        for_you.record_impressions(
            db, viewer=viewer, current_user=current_user, variant=page.variant,
            recomm_id=page.recomm_id, items=served,
        ),
        _with_replies(videos),
    )
    if response is not None:
        # Where the time goes, readable in any browser's network panel.
        t_end = _time.perf_counter()
        parts = [f"{k};dur={v:.0f}" for k, v in (getattr(page, "timing", None) or {}).items()]
        response.headers["Server-Timing"] = ", ".join(
            parts + [f"build;dur={(t_build - t0) * 1000:.0f}", f"total;dur={(t_end - t0) * 1000:.0f}"])
    return out


async def _viewer_if_signed_in(token: Optional[str] = Depends(oauth2_scheme_optional)) -> Optional[str]:
    if not token:
        return None
    try:
        return await get_current_user(token)
    except HTTPException:
        return None


@router.get("/offline-pack")
async def offline_pack_today(country: Optional[str] = Query(None, min_length=2, max_length=2),
                             current_user: Optional[str] = Depends(_viewer_if_signed_in),
                             x_device_id: Optional[str] = Header(None, alias="X-Device-Id")):
    """offline_pack (app 2.3.83): today's short videos to download on Wi-Fi and watch without data.
    At most offline_pack.DAILY_PHONES phones a day get one (Cloudflare minutes)."""
    from app.services import creator_push, offline_pack
    import re as _re
    db = get_database()
    await creator_push.require(db, offline_pack.SWITCH)
    device = _re.sub(r"[^A-Za-z0-9_-]", "", x_device_id or "")[:64]
    viewer = current_user or (f"d:{device}" if len(device) >= 8 else None)
    if not await offline_pack.take_daily_slot(db, viewer):
        return {"pack": None, "items": [], "full": True}
    if current_user and ObjectId.is_valid(current_user):
        u = await db.users.find_one({"_id": ObjectId(current_user)}, {"localization": 1}) or {}
        mine = (u.get("localization") or {}).get("country")
        if isinstance(mine, str) and len(mine) == 2:
            country = mine
    return await offline_pack.pack(db, country)


@router.get("/trending", response_model=List[FeedVideo])
@guest_safe.adults_only_for_guests
async def get_trending(
    country: Optional[str] = Query(None, min_length=2, max_length=8),
    limit: int = Query(20, ge=1, le=100),
    current_user: Optional[str] = Depends(_viewer_if_signed_in),
):
    """What is taking off on Wano right now: the viewer's country first (or
    `country`), then the rest. See app/services/trending.py."""
    db = get_database()
    user_doc = {}
    if current_user and ObjectId.is_valid(current_user):
        user_doc = await db.users.find_one(
            {"_id": ObjectId(current_user)},
            {"liked_videos": 1, "bookmarked_videos": 1, "following": 1, "localization": 1, "is_active": 1},
        ) or {}
        if user_doc.get("is_active") is False:
            user_doc, current_user = {}, None
    if not country:
        country = ((user_doc.get("localization") or {}).get("country")) or None

    docs = await trending.top(db, country=country, limit=limit)
    if not docs:
        return []
    return await _hydrate_trending(db, [d["_id"] for d in docs], user_doc)


async def _hydrate_trending(db, oids: list, user_doc: dict, extra: Optional[dict] = None) -> list:
    """Feed items for these posts, in this order. `extra` adds fields per id."""
    pipeline = [
        {"$match": {"_id": {"$in": oids}}},
        {"$lookup": {"from": "users", "localField": "creator_id", "foreignField": "_id", "as": "creator"}},
        {"$unwind": {"path": "$creator", "preserveNullAndEmptyArrays": True}},
        {"$project": {
            "_id": {"$toString": "$_id"}, "creator_id": {"$toString": "$creator_id"},
            "title": 1, "description": 1, "remoteUrl": 1, "remoteUrl_CF": 1,
            "views_count": 1, "likes_count": 1, "comments_count": 1,
            "thumbnail": "$urls.thumbnail", "media_type": {"$ifNull": ["$media_type", "video"]},
            "images": {"$ifNull": ["$images", []]}, "sound": 1, "writing": 1, "brought_in": 1, "first_posted": 1, "supports_landscape": 1, "created_at": 1,
            "user": {"username": "$creator.username", "display_name": "$creator.display_name",
                     "profile_picture": "$creator.profile_picture", "is_active": "$creator.is_active", "tier": "$creator.tier"},
        }},
    ]
    by_id = {d["_id"]: d for d in await db.videos.aggregate(pipeline).to_list(length=len(oids))}
    liked = {str(v) for v in user_doc.get("liked_videos", [])}
    saved = {str(v) for v in user_doc.get("bookmarked_videos", [])}
    following = {str(v) for v in user_doc.get("following", [])}
    out = []
    for oid in oids:
        vid = str(oid)
        video = by_id.get(vid)
        if not video:
            continue
        buffered = await metrics_buffer.get_buffered_counts(vid)
        item = _feed_video(
            video, id=vid, buffered_views=buffered["views"], buffered_likes=buffered["likes"],
            has_liked=vid in liked, is_bookmarked=vid in saved,
            is_following=video["creator_id"] in following, source="trending",
        )
        for k, val in (extra or {}).get(vid, {}).items():
            setattr(item, k, val)
        out.append(item)
    return await _with_replies(out)


@router.get("/trending-board", response_model=List[FeedVideo])
@guest_safe.adults_only_for_guests
async def get_trending_board(
    country: Optional[str] = Query(None, min_length=2, max_length=2),
    skip: int = Query(0, ge=0, le=200),
    limit: int = Query(12, ge=1, le=30),
    current_user: Optional[str] = Depends(_viewer_if_signed_in),
):
    """Trending as a chart (feed_fx): strict per country or all of Wano, with rank,
    movement and recent views. See app/services/feed_fx.py."""
    from app.services import creator_push as feature_gate, feed_fx
    db = get_database()
    await feature_gate.require(db, "feed_fx")
    rows = await feed_fx.board(db, country=country, skip=skip, limit=limit)
    if not rows:
        return []
    user_doc = {}
    if current_user and ObjectId.is_valid(current_user):
        user_doc = await db.users.find_one({"_id": ObjectId(current_user)},
                                           {"liked_videos": 1, "bookmarked_videos": 1, "following": 1}) or {}
    extra = {r["id"]: {"rank": r["rank"], "rank_change": r["change"], "views_last_hour": r["views_last_hour"]}
             for r in rows}
    return await _hydrate_trending(db, [ObjectId(r["id"]) for r in rows], user_doc, extra)


@router.get("/trending-countries")
async def get_trending_countries():
    """Countries with posts trending now, for the chips above the chart (feed_fx)."""
    from app.services import creator_push as feature_gate, feed_fx
    db = get_database()
    await feature_gate.require(db, "feed_fx")
    return {"items": await feed_fx.countries(db)}
