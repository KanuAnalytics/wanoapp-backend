import re

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.core.database import get_database

router = APIRouter()


class VersionResponse(BaseModel):
    appVersionNumber: str
    appVersionIos: str | None = None
    appVersionAndroid: str | None = None
    showReviewAndroid: bool = False
    showReviewIos: bool = False
    showUpdateAndroid: bool = False
    showUpdateIos: bool = False


# The App Store's Wano needs iOS 16.4 or later (Darwin 22.4). An iPhone on an
# older iOS can't install it, so the update box (which can't be skipped) would
# lock it out of the app: such phones are never told to update. iPhone apps
# send "Wano/2.3.41 CFNetwork/1410.0.3 Darwin/22.4.0"; raise this when a build
# needs a newer iOS.
IOS_MIN_DARWIN = (22, 4)
_DARWIN = re.compile(r"\bDarwin/(\d{1,3})\.(\d{1,3})")


def ios_too_old(user_agent: str | None) -> bool:
    m = _DARWIN.search(user_agent or "")
    return bool(m) and (int(m.group(1)), int(m.group(2))) < IOS_MIN_DARWIN


@router.get("/version", response_model=VersionResponse)
async def get_app_version(request: Request):
    """Return the current app version from the config collection."""
    db = get_database()

    doc = await db.config.find_one(
        {},
        projection={
            "appVersionNumber": 1,
            "appVersionIos": 1,
            "appVersionAndroid": 1,
            "showReviewAndroid": 1,
            "showReviewIos": 1,
            "showUpdateAndroid": 1,
            "showUpdateIos": 1,
        },
        sort=[("_id", -1)],
    )

    if not doc or "appVersionNumber" not in doc:
        raise HTTPException(status_code=404, detail="App version not found")

    raw_version = doc.get("appVersionNumber")
    normalized_version = raw_version.strip('"') if isinstance(raw_version, str) else str(raw_version)

    if ios_too_old(request.headers.get("user-agent")):
        return VersionResponse(
            appVersionNumber="0.0.0", appVersionIos="0.0.0", appVersionAndroid=doc.get("appVersionAndroid"),
            showReviewAndroid=doc.get("showReviewAndroid", False), showReviewIos=doc.get("showReviewIos", False),
            showUpdateAndroid=doc.get("showUpdateAndroid", False), showUpdateIos=False)

    return VersionResponse(
        appVersionNumber=normalized_version,
        appVersionIos=doc.get("appVersionIos"),
        appVersionAndroid=doc.get("appVersionAndroid"),
        showReviewAndroid=doc.get("showReviewAndroid", False),
        showReviewIos=doc.get("showReviewIos", False),
        showUpdateAndroid=doc.get("showUpdateAndroid", False),
        showUpdateIos=doc.get("showUpdateIos", False),
    )


# Switches for new app features, set in the config document as
# {"features": {"points": true, ...}}. Anything missing, unknown or not exactly
# true is off, so an app release can ship the screens before they're turned on.
APP_FEATURES = ("points", "boost", "earnings", "replies", "challenges", "sounds", "city", "leaderboard",
                "badges", "tv_series", "tv_play", "hashtags", "milestones", "home_ground",
                "picks", "missions", "creator_stats", "trial_posts", "mentions", "ai_label", "feed_fx", "messages",
                "profile_plus", "tv_plus",
                "perf", "small_images", "instant_feed",
                "gzip_api", "msg_lite", "clear_icons",
                "more_categories", "content_guide", "tv_strip",
                "quick_posts", "age_check", "whats_new", "signup_names",
                "phone_signup", "code_login", "msg_plus", "msg_voice", "flyers",
                "wide_fill", "quiet_counts", "follow_plus", "dark_nav", "photo_zoom", "photo_full", "places", "upload_retry", "paid_creators", "paid_spread", "post_writing",
                "recombee_fast", "recombee_tune", "recombee_eu", "recombee_eu_only", "recombee_quick", "feed_mix",
                "lean_preload", "loop_cap", "data_saver", "fast_start", "quick_replies",
                "tv_age_gate", "tv_loves", "tv_coming_soon", "tv_clips", "tv_downloads", "tv_pip", "tv_player_plus",
                "comment_guard", "challenge_fair", "teen_comments", "comment_plus", "brand_links", "reaction_country", "upload_locked", "share_play", "open_after_install", "post_limits",
                # Nov 2026 (server first; the app parts need 2.3.60)
                "safe_ban", "warnings", "staff_view", "staff_quiet", "mod_tools", "reserved_names",
                "wano_team", "whats_new_plus", "attention_cap", "challenge_plus",
                # Nov 2026, app 2.3.61
                "quick_launch", "push_ask", "comeback",
                # Nov 2026, app 2.3.62
                "wa_share", "birthday_needed", "birthday_required", "birthday_unknown_teen", "recombee_detail",
                # Nov 2026, app 2.3.63 (Wano TV)
                "tv_info", "tv_data_saver", "tv_parts", "tv_clip_it", "tv_story", "music_import", "music_plus",
                # Dec 2026, server only (every app version)
                "photo_clean", "share_photo_small", "share_more_videos", "nudity_check", "nudity_hold",
                # Dec 2026, app 2.3.67
                "photo_shrink", "studio_photos",
                # Dec 2026, app 2.3.70
                "upload_early", "post_offline", "flyer_priority",
                # Dec 2026, app 2.3.74 (growth)
                "status_share", "guest_first",
                # Dec 2026, app 2.3.75
                "show_me", "find_friends", "status_link", "fast_open", "groups",
                # Dec 2026, server only: winning back people who left
                "winback_email", "winback_push",
                # Dec 2026, app 2.3.76
                "groups_staff", "groups_v2", "follow_nudge", "why_labels",
                # Dec 2026, groups after the pressure tests (server now, app 2.3.77)
                "groups_safety", "groups_live",
                # Dec 2026, app 2.3.76 (235): features moved out of Settings to where people look
                "settings_tidy",
                # Dec 2026, 2.3.78: photos and videos in chats, more group tools, Wano's weekly prompt,
                # daily round-ups, and the known-abuse picture check (needs PHOTODNA_KEY)
                "chat_media", "groups_more", "groups_prompt", "groups_roundup", "abuse_hash",
                # Dec 2026, 2.3.78 (238): groups easier to find and to enjoy
                "groups_polish",
                # 2.3.78 (239): app error reports (message and stack only)
                "error_reports",
                "tv_redesign",
                # Dec 2026, app 2.3.82 (growth): hire a creator, a guaranteed audience for new creators,
                # invite points only once the friend posts, tune your feed, hop between countries
                "hire", "starter_boost", "invite_posted", "feed_tune", "country_hop",
                # Dec 2026 (money): business accounts and the Business plan, Promote (paid reach),
                # sponsored challenges
                "business", "promote", "challenge_sponsor",
                # Dec 2026, app 2.3.82: the app answers every touch (press-in, light haptics, warm depth)
                "ui_alive",
                # Dec 2026, app 2.3.82: creators coming over from other apps: bring your videos, watermark
                # check, TikTok sign-in, fan link, Founding Creators, "How you earn" page
                "bring_in", "mark_check", "tiktok_verify", "fan_link", "founding", "earn_page",
                # Dec 2026, app 2.3.82: chats and profiles that feel like the big apps (one bubble color,
                # owner posts as cards, "here now" in groups, link previews, one strong Follow button)
                "chat_look",
                # Dec 2026: Wano TV owners get last month's numbers by email on the 1st of each month
                "tv_monthly_reports",
                # Dec 2026, app 2.3.82: the search screen shows trending tags, live challenges,
                # creators to follow and recent searches before anyone types
                "search_suggest",
                # Dec 2026, app 2.3.82: a pinned "Wano" row in Notifications with account notices,
                # upload problems, appeal answers and Wano announcements
                "system_inbox",
                # Dec 2026, app 2.3.82: a picked song starts as "Song only" in the editor, with
                # one-tap "Song + your voice" (app only; the server already mixes what it's sent)
                "sound_mix",
                # Dec 2026, app 2.3.82: fix a post's caption after posting (15 free minutes, then 3 edits
                # within 7 days), "Edited" label, earlier versions kept for staff
                "post_edit",
                # Dec 2026, app 2.3.82: the backing behind a post's name and words fades in and is lighter,
                # so captions burned into videos aren't hidden under a dark box (app only)
                "soft_shade",
                # Dec 2026, app 2.3.82: "Edit cover" lets people pick any moment of their video as the
                # cover, with an optional title drawn on it (app only; the cover uploads as before)
                "cover_frame",
                # Dec 2026, app 2.3.82: "Hire a creator" named and placed where businesses look (first on
                # Discover, + button, business profile) and a Hire button on Hire-ready creators' profiles
                "hire_front",
                # Dec 2026, app 2.3.82: challenges that look alive - a video playing, how many joined
                # with faces, views on entries, swipe through all entries, a sticky Join button
                "challenge_live",
                # Dec 2026: For You learns from the viewer's own last 3 days - creators they finish move up,
                # creators they swipe away twice (never finishing) move to the back (server only)
                "fy_taste",
                # Dec 2026, app 2.3.83: a live challenge pops up now and then in For You and New (and on
                # top of Trending): about 1 in 3 pages, max 3 a day, "Not now" hides it 3 days
                "feed_challenge",
                # Dec 2026, app 2.3.83: more kinds of feed card made on the Admin page (Wano TV title,
                # announcement, sponsor), sharing the challenge cards' place and limits
                "feed_cards",
                # Dec 2026, app 2.3.84: the app says once which store it came from (Google Play, Palm Store,
                # App Store) so Admin can count what each store brings (counts only)
                "install_source",
                # Jan 2027, app 2.3.84: feeds by spoken language (Luganda, Swahili, Yoruba...) and an
                # optional "language spoken" pick when posting
                "language_hop",
                # Jan 2027, app 2.3.84: menus and buttons in Kiswahili (more interface languages later)
                "app_language",
                # Dec 2026, app 2.3.83: today's short trending videos download on Wi-Fi to watch with no data
                "offline_pack",
                # Dec 2026, app 2.3.83: approved businesses add "Order on WhatsApp" (item + price) to their videos
                "order_button",
                # Dec 2026, app 2.3.83: payouts to mobile money networks (MTN, M-Pesa, Airtel...), paid with a reference
                "momo_payouts",
                # Dec 2026, app 2.3.83: bring in several videos at once (up to 10, labelled once), sent one
                # after another by the post queue; the per-post limits (30 a day, 300 in all) still apply
                "bring_batch",
                # Dec 2026, app 2.3.84: ask for a store rating after posting and following too, and
                # "Rate Wano" in Settings; still only the stores' own card, at most once a session
                "rating_moments",
                # Jan 2027, app 2.3.84: Arabic shows right to left (mirrored layout) once the app is
                # reopened; off = Arabic words in the usual left-to-right layout
                "app_rtl",
                # Dec 2026, server only: a Coming soon film with an automatic premiere time goes Live by
                # itself at that time (series already did), and Remind me people are told
                "tv_film_premiere",
                # Jan 2027, server only: like TikTok, under-16 creators' videos stay out of For You,
                # New and Trending for strangers; their followers still see them
                "teen_reach",
                # Jan 2027, app 2.3.84: sign-up asks for a birthday (13+, like TikTok and Instagram)
                "signup_birthday",
                # Jan 2027, app 2.3.84: the first video of a launch starts faster (warm-up + smaller first copy)
                "quick_first",
                # Jan 2027, app 2.3.84: Android lets go of pictures in memory when Wano goes to the background
                "lean_memory",
                # Jan 2027, app 2.3.84: the code screen says to check Spam and confirms a resend
                "code_help",
                # Jan 2027, app 2.3.84 (264): after posting, "Your video is live: share it?" (Status / WhatsApp)
                "post_share_ask",
                # Jan 2027, app 2.3.84: "Choose from your files" in the upload gallery (Android 8/9, empty gallery)
                "picker_help",
                # Jan 2027, app 2.3.84: 540p uploads on slow mobile data or for big posts (with upload_early)
                "slim_upload",
                # Jan 2027, app 2.3.84: Settings > Data shows about how much video data Wano used today
                "data_meter",
                # Jan 2027, Admin only: upload a title's trailer straight to Cloudflare from Wano TV titles
                "tv_trailer_upload",
                # Jan 2027, app 2.3.85 (build 265)
                "celebrations", "lang_chip", "lang_offer", "save_data_ask", "friends_first", "profile_scheduled", "send_video", "get_qr",
                "painted_art")


@router.get("/features")
async def get_app_features(request: Request):
    db = get_database()
    from app.services import features
    # Testers mode (Dec 2026): a signed-in tester also sees the testers-only switches.
    # A missing or bad token is fine here: it just means everyone's switches.
    viewer = None
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        try:
            from app.api.deps import get_current_user
            viewer = await get_current_user(auth[7:].strip())
        except Exception:
            viewer = None
    out = await features.for_viewer(db, viewer)
    # A switch that needs another one is off to the apps while that one is off
    # (comment_plus without comment_guard would break signed-out reading).
    from app.services.features import NEEDS
    for k, needed in NEEDS.items():
        if out.get(k) and not out.get(needed):
            out[k] = False
    return out
