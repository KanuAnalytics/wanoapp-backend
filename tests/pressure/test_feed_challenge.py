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
