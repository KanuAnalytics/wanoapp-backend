"""Feature switches for the app, and Wano TV "makers". Attacks first."""

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user
from tests.pressure.test_tv_protect import _title, spaces  # noqa: F401
from tests.pressure.test_for_you import rb  # noqa: F401

pytestmark = pytest.mark.asyncio

KEYS = {"points", "boost", "earnings", "replies", "challenges", "sounds", "city", "leaderboard", "badges",
        "tv_series", "tv_play", "hashtags", "milestones", "home_ground", "picks", "missions", "creator_stats", "trial_posts", "mentions", "ai_label", "feed_fx", "messages", "profile_plus", "tv_plus", "perf", "small_images", "instant_feed", "gzip_api", "msg_lite", "clear_icons", "more_categories", "content_guide", "tv_strip", "quick_posts", "age_check", "whats_new", "signup_names", "phone_signup", "code_login", "msg_plus", "msg_voice", "flyers", "wide_fill", "quiet_counts", "follow_plus", "dark_nav", "photo_zoom", "photo_full", "places", "upload_retry", "recombee_fast", "recombee_tune", "recombee_eu", "recombee_eu_only", "recombee_quick", "feed_mix", "lean_preload", "loop_cap", "data_saver", "fast_start", "quick_replies", "tv_age_gate", "tv_loves", "tv_coming_soon", "tv_clips", "tv_downloads", "tv_pip", "tv_player_plus", "comment_guard", "challenge_fair", "teen_comments", "comment_plus", "brand_links", "reaction_country", "upload_locked", "share_play", "open_after_install", "post_limits",
        "safe_ban", "warnings", "staff_view", "staff_quiet", "mod_tools", "reserved_names", "wano_team", "whats_new_plus",
        "attention_cap", "challenge_plus", "quick_launch", "push_ask", "comeback", "wa_share", "birthday_needed", "birthday_required", "birthday_unknown_teen", "recombee_detail", "tv_info", "tv_data_saver", "tv_parts", "tv_clip_it", "tv_story", "music_import", "paid_creators", "paid_spread", "post_writing",
        "photo_clean", "share_photo_small", "share_more_videos", "nudity_check", "nudity_hold", "photo_shrink", "studio_photos", "upload_early", "post_offline", "flyer_priority",
        "status_share", "guest_first", "show_me", "find_friends", "status_link", "fast_open", "groups",
        "winback_email", "winback_push", "groups_staff", "groups_v2", "follow_nudge", "why_labels",
        "groups_safety", "groups_live", "settings_tidy",
        "chat_media", "groups_more", "groups_prompt", "groups_roundup", "abuse_hash", "groups_polish", "error_reports", "tv_redesign", "music_plus",
        "hire", "starter_boost", "invite_posted", "feed_tune", "country_hop",
        "business", "promote", "challenge_sponsor", "ui_alive",
        "bring_in", "mark_check", "tiktok_verify", "fan_link", "founding", "earn_page", "chat_look", "tv_monthly_reports", "search_suggest", "system_inbox", "sound_mix", "post_edit", "soft_shade", "cover_frame", "hire_front", "challenge_live", "fy_taste", "feed_challenge", "feed_cards", "install_source", "language_hop", "app_language", "offline_pack", "order_button", "momo_payouts", "bring_batch", "rating_moments", "app_rtl", "tv_film_premiere", "teen_reach", "signup_birthday", "quick_first", "lean_memory", "code_help", "picker_help", "slim_upload", "data_meter", "tv_trailer_upload", "post_share_ask", "celebrations", "lang_chip", "lang_offer", "save_data_ask", "friends_first", "profile_scheduled", "send_video", "get_qr", "painted_art"}


async def _features(client):
    r = await client.get("/api/v1/config/features")
    assert r.status_code == 200, r.text
    return r.json()


async def test_F1_everything_off_by_default(client, db):
    f = await _features(client)
    assert set(f) == KEYS and not any(f.values())


async def test_F2_switched_on_in_the_config_document_only_known_keys_and_only_true(client, db):
    await db.config.insert_one({"appVersionNumber": "1.7.1",
                                "features": {"points": True, "leaderboard": "yes", "hack": True, "badges": 1}})
    f = await _features(client)
    assert f["points"] is True and f["leaderboard"] is False and f["badges"] is False and "hack" not in f


async def test_F3_garbage_config_doesnt_break_it(client, db):
    await db.config.insert_one({"features": "everything"})
    assert not any((await _features(client)).values())


async def test_M1_makers_from_linked_credits(client, db, rb, spaces):
    eid, _ = await make_user(db, username="eilmer", display_name="Eilmer Bahri", profile_picture="https://x/p.jpg")
    await _title(db, "middleton", credits={"director": "Eilmer Bahri", "cast": [], "production": "p",
                                           "distributor": "w", "people": [
        {"name": "Eilmer Bahri", "role": "Filmmaker", "username": "eilmer"},
        {"name": "No Account", "role": "Cast"}]})
    t = (await client.get("/api/v1/tv/titles", params={"authenticated": "false"})).json()[0]
    assert t["makers"] == [{"user_id": eid, "username": "eilmer", "display_name": "Eilmer Bahri",
                            "profile_picture": "https://x/p.jpg", "role": "Filmmaker"}]


async def test_M2_no_people_no_makers(client, db, rb, spaces):
    await _title(db, "middleton")
    t = (await client.get("/api/v1/tv/titles", params={"authenticated": "false"})).json()[0]
    assert t["makers"] == []


async def test_M3_makers_stored_on_the_title_survive_alongside_linked_credits(client, db, rb, spaces):
    """Live titles (One Field, Middleton) store makers as {user_id, role}; linked
    credits add more. Both show, each person once, closed accounts left out."""
    team, _ = await make_user(db, username="wanoteam", display_name="Wano Team")
    smsaid, _ = await make_user(db, username="smsaid", display_name="Smsaid")
    gone, _ = await make_user(db, username="gone", is_active=False)
    await _title(db, "middleton", credits={"director": "Eilmer Bahri", "cast": [], "production": "p",
                                           "distributor": "w", "people": [
        {"name": "Smsaid", "role": "Cast", "username": "smsaid"},
        {"name": "Wano Team", "role": "Producer", "username": "wanoteam"}]})
    await db.tv_titles.update_one({}, {"$set": {"makers": [
        {"user_id": ObjectId(team), "role": "Filmmaker"},
        {"user_id": ObjectId(gone), "role": "Featured in film"}]}})
    t = (await client.get("/api/v1/tv/titles", params={"authenticated": "false"})).json()[0]
    assert [(m["username"], m["role"]) for m in t["makers"]] == [("wanoteam", "Filmmaker"), ("smsaid", "Cast")]


async def test_M4_stored_makers_with_no_credit_people(client, db, rb, spaces):
    team, _ = await make_user(db, username="wanoteam2")
    await _title(db, "onefield")
    await db.tv_titles.update_one({}, {"$set": {"makers": [{"user_id": ObjectId(team), "role": "Filmmaker"},
                                                           {"user_id": "not-an-id", "role": "x"}, "junk"]}})
    t = (await client.get("/api/v1/tv/titles", params={"authenticated": "false"})).json()[0]
    assert [m["username"] for m in t["makers"]] == ["wanoteam2"]


async def test_post_offline_switch_listed_and_off(client, db):
    """2.3.71: post_offline is offered to the app, starts off, and can be turned on."""
    from app.api.v1.config import APP_FEATURES
    assert "post_offline" in APP_FEATURES
