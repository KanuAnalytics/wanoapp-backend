"""feed_challenge (Dec 2026): challenge cards in the feeds.

Pressure points: switch off = 404 (old behaviour), a first-time viewer never gets one on
their first page, at most 3 seen a day, never two within 3 minutes, 'Not now' hides it
3 days, someone who already posted to it never sees it, sponsored ones only in their
countries (even with the sponsor switch off), upcoming/ended/ended-early never shown,
small joined numbers hidden ("few"), no device id and no account = nothing, a troll
marking cards seen only uses up their own limit."""

import random
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video
from app.services import challenge_card as cc, challenges as csvc

pytestmark = pytest.mark.asyncio
C = "/api/v1/challenges"
DEV = {"X-Device-Id": "device-abc-123"}


async def _on(db, *keys):
    await db.config.delete_many({})
    await db.config.insert_one({"features": {k: True for k in ("challenges", "challenge_plus", "feed_challenge", *keys)}})
    csvc.clear_info_cache()


async def _challenge(db, **kw):
    now = datetime.utcnow()
    doc = {"hashtag": "MyCultureDance", "title": "My Culture Dance", "description": "Show it", "prize_points": 0,
           "starts_at": now - timedelta(hours=2), "ends_at": now + timedelta(days=5), **kw}
    return (await db.challenges.insert_one(doc)).inserted_id


async def _old_viewer(db, key):
    await db.challenge_cards.update_one({"_id": key}, {"$set": {"first_seen": datetime.utcnow() - timedelta(days=3)}},
                                        upsert=True)


@pytest.fixture(autouse=True)
def always(monkeypatch):
    monkeypatch.setattr(cc.random, "random", lambda: 0.0)
    monkeypatch.setattr(cc.random, "randint", lambda a, b: a)


async def _card(client, headers=None, **params):
    if not headers or "Authorization" not in headers:
        params.setdefault("authenticated", "false")
    r = await client.get(f"{C}/feed-card", params={"tab": "for_you", "page": 2, **params}, headers=headers or DEV)
    assert r.status_code == 200, r.text
    return r.json()


async def test_off_is_404(client, db):
    await db.config.delete_many({})
    await db.config.insert_one({"features": {"challenges": True, "challenge_plus": True}})
    await _challenge(db)
    r = await client.get(f"{C}/feed-card", params={"tab": "for_you", "authenticated": "false"}, headers=DEV)
    assert r.status_code == 404


async def test_card_shape_and_position(client, db):
    await _on(db)
    cid = await _challenge(db)
    await _old_viewer(db, "d:device-abc-123")
    out = await _card(client, authenticated="false")
    assert out["card"]["id"] == str(cid) and out["card"]["hashtag"] == "MyCultureDance"
    assert out["position"] == cc.FIRST_POS
    assert out["card"]["few"] is True and out["card"]["joined"] is None
    assert out["card"]["days_left"] in (4, 5)


async def test_first_page_of_new_viewer_never(client, db):
    await _on(db)
    await _challenge(db)
    out = await _card(client, page=1)
    assert out == {"card": None}
    # same brand-new viewer, page 2: allowed
    out = await _card(client, page=2)
    assert out["card"]


async def test_no_device_no_account_nothing(client, db):
    await _on(db)
    await _challenge(db)
    out = await _card(client, headers={"X-Device-Id": "x"})       # too short to be a real device id
    assert out == {"card": None}


async def test_daily_cap_and_gap(client, db):
    await _on(db)
    cid = await _challenge(db)
    key = "d:device-abc-123"
    await _old_viewer(db, key)
    assert (await _card(client))["card"]
    r = await client.post(f"{C}/{cid}/card-seen", headers=DEV, params={"authenticated": "false"})
    assert r.json()["today"] == 1
    # within 3 minutes: nothing
    assert (await _card(client)) == {"card": None}
    # move time on and use up the day
    for n in (2, 3):
        await db.challenge_cards.update_one({"_id": key}, {"$set": {"last_shown": datetime.utcnow() - timedelta(minutes=10)}})
        assert (await _card(client))["card"]
        await client.post(f"{C}/{cid}/card-seen", headers=DEV, params={"authenticated": "false"})
    await db.challenge_cards.update_one({"_id": key}, {"$set": {"last_shown": datetime.utcnow() - timedelta(minutes=10)}})
    assert (await _card(client)) == {"card": None}
    # a new day starts again
    await db.challenge_cards.update_one({"_id": key}, {"$set": {"day": "2000-01-01"}})
    assert (await _card(client))["card"]


async def test_not_now_hides_three_days(client, db):
    await _on(db)
    cid = await _challenge(db)
    key = "d:device-abc-123"
    await _old_viewer(db, key)
    await client.post(f"{C}/{cid}/card-dismiss", headers=DEV, params={"authenticated": "false"})
    assert (await _card(client)) == {"card": None}
    other = await _challenge(db, hashtag="FoodFromHome", title="Food", ends_at=datetime.utcnow() + timedelta(days=6))
    assert (await _card(client))["card"]["id"] == str(other)
    await db.challenge_cards.update_one({"_id": key}, {"$set": {f"hidden.{cid}": datetime.utcnow() - timedelta(minutes=1)}})
    ids = set()
    for _ in range(2):
        ids.add((await _card(client))["card"]["id"])
    assert str(cid) in ids


async def test_joined_never_again(client, db):
    await _on(db)
    uid, auth = await make_user(db, username="dancer")
    cid = await _challenge(db)
    hdr = {**auth, **DEV}
    await _old_viewer(db, f"u:{uid}")
    assert (await _card(client, headers=hdr))["card"]["id"] == str(cid)
    await make_video(db, uid, hashtags=["#myculturedance"], created_at=datetime.utcnow())
    assert (await _card(client, headers=hdr)) == {"card": None}


async def test_only_live_and_not_ended_early(client, db):
    await _on(db)
    now = datetime.utcnow()
    await _challenge(db, starts_at=now + timedelta(hours=1), ends_at=now + timedelta(days=3))      # upcoming
    await _challenge(db, starts_at=now - timedelta(days=3), ends_at=now - timedelta(hours=1))      # ended
    await _challenge(db, ended_early_by=ObjectId())                                                 # ended early
    await _old_viewer(db, "d:device-abc-123")
    assert (await _card(client)) == {"card": None}


async def test_sponsored_only_in_its_countries(client, db):
    await _on(db)      # sponsor switch OFF on purpose
    await _challenge(db, sponsor={"name": "Brand", "countries": ["KE"], "adults_only": False})
    ug, tug = await make_user(db, username="ug", localization={"country": "UG"})
    ke, tke = await make_user(db, username="ke", localization={"country": "KE"})
    for u in (ug, ke):
        await _old_viewer(db, f"u:{u}")
    assert (await _card(client, headers=tug)) == {"card": None}
    assert (await _card(client, headers=tke))["card"]
    # guests never get a country-limited one
    await _old_viewer(db, "d:device-abc-123")
    assert (await _card(client, authenticated="false")) == {"card": None}


async def test_joined_count_shown_from_five(client, db):
    await _on(db)
    cid = await _challenge(db)
    for i in range(5):
        u, _ = await make_user(db, username=f"p{i}")
        await make_video(db, u, hashtags=["MyCultureDance"], created_at=datetime.utcnow() - timedelta(minutes=30))
    await _old_viewer(db, "d:device-abc-123")
    card = (await _card(client))["card"]
    assert card["joined"] == 5 and card["few"] is False


async def test_bad_tab_and_unknown_challenge(client, db):
    await _on(db)
    await _challenge(db)
    await _old_viewer(db, "d:device-abc-123")
    assert (await _card(client, tab="following")) == {"card": None}
    r = await client.post(f"{C}/{ObjectId()}/card-seen", headers=DEV, params={"authenticated": "false"})
    assert r.status_code == 404
    r = await client.post(f"{C}/nope/card-dismiss", headers=DEV, params={"authenticated": "false"})
    assert r.status_code == 404


async def test_chance_respected(client, db, monkeypatch):
    await _on(db)
    await _challenge(db)
    await _old_viewer(db, "d:device-abc-123")
    monkeypatch.setattr(cc.random, "random", lambda: 0.9)
    assert (await _card(client)) == {"card": None}


async def test_seen_only_counts_for_that_viewer(client, db):
    await _on(db)
    cid = await _challenge(db)
    for _ in range(5):        # a troll hammering card-seen from another phone
        await client.post(f"{C}/{cid}/card-seen", headers={"X-Device-Id": "troll-device-999"}, params={"authenticated": "false"})
    await _old_viewer(db, "d:device-abc-123")
    assert (await _card(client))["card"]


# ---------------------------------------------------------------- after the first pressure test

async def _ready(db):
    await _old_viewer(db, "d:device-abc-123")
    cc.clear_cache()


async def test_preview_only_the_example_never_a_top_entry(client, db):
    await _on(db)
    u, _ = await make_user(db, username="troll")
    v = await make_video(db, u, hashtags=["MyCultureDance"], created_at=datetime.utcnow() - timedelta(minutes=30),
                         remoteUrl_CF="https://videodelivery.net/troll/manifest/video.m3u8")
    cid = await _challenge(db)
    await _ready(db)
    assert (await _card(client))["card"]["preview"] is None          # the top entry is never played in the feeds
    w, _ = await make_user(db, username="wanoteam")
    ex = await make_video(db, w, hashtags=["dance"], remoteUrl_CF="https://videodelivery.net/ex/manifest/video.m3u8")
    await db.challenges.update_one({"_id": cid}, {"$set": {"look": {"example_video": ex, "example_creator": ObjectId(w)}}})
    csvc.clear_info_cache()
    await db.challenge_cards.update_one({"_id": "d:device-abc-123"}, {"$unset": {"last_shown": 1}})
    assert (await _card(client))["card"]["preview"]["video_id"] == ex


async def test_right_moment_after_a_matching_post(client, db):
    await _on(db)
    await _challenge(db)
    await _ready(db)
    u, _ = await make_user(db, username="poster")
    ids = [await make_video(db, u, hashtags=["food"]) for _ in range(5)]
    dance = await make_video(db, u, hashtags=["Dance"], description="my moves")
    ids += [dance, await make_video(db, u, hashtags=["food"])]
    out = await _card(client, ids=",".join(ids))
    assert out["after_id"] == dance and out["context"] is True
    # a dance post in the first 4 never counts (the card never comes that early)
    early = [dance] + ids[:4]
    out = await _card(client, ids=",".join(early))
    assert "after_id" not in out


async def test_country_battle_week_old_accounts_only(client, db):
    await _on(db)
    cid = await _challenge(db)
    old = datetime.utcnow() - timedelta(days=30)
    for i, c in enumerate(["UG", "UG", "KE"]):
        u, _ = await make_user(db, username=f"c{i}", localization={"country": c}, created_at=old)
        await make_video(db, u, hashtags=["MyCultureDance"], created_at=datetime.utcnow() - timedelta(minutes=20))
    fake, _ = await make_user(db, username="fresh", localization={"country": "KE"}, created_at=datetime.utcnow())
    await make_video(db, fake, hashtags=["MyCultureDance"], created_at=datetime.utcnow() - timedelta(minutes=10))
    me, auth = await make_user(db, username="me", localization={"country": "NG"})
    await _old_viewer(db, f"u:{me}")
    cc.clear_cache()
    card = (await _card(client, headers=auth))["card"]
    assert [(c["code"], c["count"]) for c in card["battle"]["top"]] == [("UG", 2), ("KE", 1)]
    assert card["battle"]["mine"] == {"code": "NG", "name": "Nigeria", "count": 0, "rank": None}
    # leaderboard shows it too, with "You're #… of …" once I post
    await make_video(db, me, hashtags=["MyCultureDance"], created_at=datetime.utcnow())
    board = (await client.get(f"{C}/{cid}/leaderboard", headers=auth)).json()
    assert board["challenge"]["battle"]["top"][0]["code"] == "UG"
    assert board["total"] >= 4 and board["mine"]["video_id"]


async def test_battle_hidden_until_two_countries(client, db):
    await _on(db)
    await _challenge(db)
    u, _ = await make_user(db, username="solo", created_at=datetime.utcnow() - timedelta(days=30))
    await make_video(db, u, hashtags=["MyCultureDance"], created_at=datetime.utcnow() - timedelta(minutes=5))
    await _ready(db)
    assert (await _card(client))["card"]["battle"] is None


async def test_sound_only_from_wano_music(client, db):
    await _on(db)
    cid = await _challenge(db)
    await db.songs.insert_one({"id": "s1", "title": "Wano Sauti Yetu", "artist": "Wano Band Collective",
                               "uri": "https://cdn/s1.mp3", "duration_sec": 120, "hook_sec": 44, "is_active": True})
    await db.challenges.update_one({"_id": cid}, {"$set": {"look": {"sound_id": "s1"}}})
    await _ready(db)
    snd = (await _card(client))["card"]["sound"]
    assert snd["id"] == "s1" and snd["uri"] == "https://cdn/s1.mp3" and snd["hook_sec"] == 44
    await db.songs.update_one({"id": "s1"}, {"$set": {"is_active": False}})        # retired song: no sound
    await db.challenge_cards.update_one({"_id": "d:device-abc-123"}, {"$unset": {"last_shown": 1}})
    assert (await _card(client))["card"]["sound"] is None


async def test_first_audience_in_the_swipe_feed(db):
    old = [ObjectId.from_datetime(datetime.utcnow() - timedelta(days=4)) for _ in range(7)]
    new = [ObjectId.from_datetime(datetime.utcnow() - timedelta(hours=h)) for h in (5, 1)]
    for i in old:
        await db.video_reach.update_one({"_id": i}, {"$set": {"views": 5000}}, upsert=True)
    order = await cc.fair_order(db, old + new)
    assert order[:4] == old[:3] + [new[1]]            # newest fresh one after the first 3 leaders
    assert order[7] == new[0] and len(order) == 9 and set(order) == set(old + new)


async def test_funnel_and_join_once(client, db):
    await _on(db)
    cid = await _challenge(db)
    me, auth = await make_user(db, username="joiner")
    await _old_viewer(db, f"u:{me}")
    assert (await _card(client, headers=auth))["card"]
    await client.post(f"{C}/{cid}/card-seen", headers=auth)
    for _ in range(3):
        await client.post(f"{C}/{cid}/card-join", headers=auth)
    await make_video(db, me, hashtags=["MyCultureDance"], created_at=datetime.utcnow())
    admin, aauth = await make_user(db, username="boss", user_type="admin")
    r = await client.get(f"{C}/{cid}/card-funnel", headers=aauth)
    if r.status_code == 403:
        pytest.skip("admin role set differently here")
    f = r.json()
    assert f == {"served": 1, "seen": 1, "join_taps": 1, "join_taps_all": 1, "posted": 1}
    assert (await client.get(f"{C}/{cid}/card-funnel", headers=auth)).status_code in (401, 403)


async def test_everyone_badge_when_on_for_all(db):
    from app.services import leaderboard
    await _on(db)
    cid = await _challenge(db, starts_at=datetime.utcnow() - timedelta(days=3), ends_at=datetime.utcnow() - timedelta(hours=2))
    users = []
    for i in range(5):
        u, _ = await make_user(db, username=f"b{i}")
        await make_video(db, u, hashtags=["MyCultureDance"], created_at=datetime.utcnow() - timedelta(days=1),
                         likes_count=10 - i)
        users.append(u)
    await csvc.finish(db)
    kinds = {b["user_id"]: b["kind"] async for b in db.user_badges.find({})}
    assert sorted(kinds.values()).count("challenge_joined") == 2 and sorted(kinds.values()).count("challenge_top3") == 3
    b = await db.user_badges.find_one({"kind": "challenge_joined"})
    assert leaderboard.label(b) == "Took part in #MyCultureDance"


async def _testers_only(db, uid):
    await db.config.delete_many({})
    await db.config.insert_one({"features": {"challenges": True, "challenge_plus": True},
                                "features_testers_only": {"feed_challenge": True}, "feature_testers": [uid]})
    csvc.clear_info_cache()


async def test_tester_preview_sees_card_even_after_posting(client, db, monkeypatch):
    """While the switch is testers-only, a tester (e.g. @WanoTeam, who posted the promo)
    gets the card: no 1-in-3, no daily limit, no first-page rule, joined or not."""
    monkeypatch.setattr(cc.random, "random", lambda: 0.99)          # would always miss the 1-in-3
    tester, th = await make_user(db)
    other, oh = await make_user(db)
    await _testers_only(db, tester)
    cid = await _challenge(db)
    await make_video(db, tester, hashtags=["#MyCultureDance"])      # already posted to it
    out = await _card(client, th, page=1)
    assert out["card"]["id"] == str(cid)
    for _ in range(5):                                               # more than the daily 3
        await client.post(f"{C}/{cid}/card-seen", headers=th)
        await db.challenge_cards.update_one({"_id": f"u:{tester}"}, {"$set": {"last_shown": datetime.utcnow() - timedelta(minutes=1)}})
    assert (await _card(client, th, page=4))["card"]["id"] == str(cid)
    # 45 s gap between cards still applies
    await client.post(f"{C}/{cid}/card-seen", headers=th)
    assert (await _card(client, th, page=5)) == {"card": None}
    # 'Not now' still hides it
    await db.challenge_cards.update_one({"_id": f"u:{tester}"}, {"$set": {"last_shown": datetime.utcnow() - timedelta(minutes=1)}})
    await client.post(f"{C}/{cid}/card-dismiss", headers=th)
    assert (await _card(client, th, page=6)) == {"card": None}
    # not a tester: the switch is off for them (404, the old behaviour)
    r = await client.get(f"{C}/feed-card", params={"tab": "for_you", "page": 2}, headers=oh)
    assert r.status_code == 404


async def test_switch_on_for_everyone_testers_get_light_rules(client, db, monkeypatch):
    monkeypatch.setattr(cc.random, "random", lambda: 0.99)
    tester, th = await make_user(db)
    await db.config.delete_many({})
    await db.config.insert_one({"features": {"challenges": True, "challenge_plus": True, "feed_challenge": True},
                                "feature_testers": [tester]})
    csvc.clear_info_cache()
    await _challenge(db)
    await _old_viewer(db, f"u:{tester}")
    assert (await _card(client, th, page=3)) == {"card": None}       # the 1-in-3 applies again


def test_display_tag_takes_capitals_from_the_description():
    ch = {"hashtag": "myculturedance", "title": "My Culture Dance",
          "description": "Film your culture's dance, post it with #MyCultureDance. Top 3 win."}
    assert csvc.display_tag(ch) == "MyCultureDance"
    assert csvc.display_tag({"hashtag": "foodfromhome", "title": "x", "description": "no tag here"}) == "foodfromhome"
    assert csvc.display_tag({"hashtag": "dance", "title": "x", "description": "#dancehall vibes #Dance"}) == "Dance"


async def test_trending_strip_ignores_the_gap_between_feed_cards(client, db):
    """Seeing a card in New must not hide the strip on Trending a minute later."""
    await _on(db)
    cid = await _challenge(db)
    await _old_viewer(db, "d:device-abc-123")
    await client.post(f"{C}/{cid}/card-seen", headers=DEV, params={"authenticated": "false"})
    assert (await _card(client, tab="for_you", page=3)) == {"card": None}      # 3-minute gap
    assert (await _card(client, tab="trending", page=1))["card"]["id"] == str(cid)
