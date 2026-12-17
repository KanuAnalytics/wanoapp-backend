"""Winning back people who left (winback.py) and "did they try it" (adoption.py).
Attacks: regulars, brand-new accounts and staff never count as coming back;
"welcome back" items never reach anyone else (nor guests); the report is admin
only and read only; tries are counted once, only inside 7 days, and a broken
counter never breaks the feature."""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from app.services import adoption, winback
from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
NOW = datetime.utcnow()
OLD = NOW - timedelta(days=200)
W = "/api/v1/whats-new"


async def _open(client, h):
    r = await client.post("/api/v1/comeback/open", headers=h)
    assert r.status_code == 200, r.text


async def _back(db, uid):
    return "returned_at" in await db.users.find_one({"_id": ObjectId(uid)})


async def test_WB1_who_counts_as_coming_back(client, db):
    await db.config.insert_one({"features": {"comeback": True, "whats_new": True}})
    gone, gh = await make_user(db, created_at=OLD, last_open=NOW - timedelta(days=45))
    regular, rh = await make_user(db, created_at=OLD, last_open=NOW - timedelta(days=3))
    newbie, nh = await make_user(db)                                       # account made today
    staff_, sh = await make_user(db, user_type="admin", created_at=OLD, last_open=NOW - timedelta(days=90))
    poster, ph = await make_user(db, created_at=OLD)                       # old app: no last_open, posted lately
    await make_video(db, poster, created_at=NOW - timedelta(days=4))
    quiet, qh = await make_user(db, created_at=OLD)                        # old app, nothing for ages
    await make_video(db, quiet, created_at=NOW - timedelta(days=120))
    for h in (gh, rh, nh, sh, ph, qh):
        await _open(client, h)
    assert await _back(db, gone) and await _back(db, quiet)
    assert not any([await _back(db, u) for u in (regular, newbie, staff_, poster)])
    # a second open the same day doesn't move it
    first = (await db.users.find_one({"_id": ObjectId(gone)}))["returned_at"]
    await _open(client, gh)
    assert (await db.users.find_one({"_id": ObjectId(gone)}))["returned_at"] == first


async def test_WB2_comeback_off_marks_nothing(client, db):
    gone, gh = await make_user(db, created_at=OLD, last_open=NOW - timedelta(days=45))
    await _open(client, gh)
    assert not await _back(db, gone)


async def test_WB3_welcome_back_items_reach_only_returners(client, db):
    await db.config.insert_one({"features": {"whats_new": True}})
    _, ah = await make_user(db, user_type="admin")
    r = await client.post("/api/v1/admin/announcements", headers=ah, json={
        "title": "Welcome back to Wano", "body": "A lot has changed since you were here.", "active": True,
        "audience": {"who": "all", "returners": True}})
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    _, back_h = await make_user(db, created_at=OLD, returned_at=NOW - timedelta(days=2))
    _, stale_h = await make_user(db, created_at=OLD, returned_at=NOW - timedelta(days=20))   # welcome window over
    _, reg_h = await make_user(db, created_at=OLD)
    got = lambda h: client.get(f"{W}/next", params={"app": "2.3.75"}, headers=h)
    assert (await got(back_h)).json()["item"]["id"] == aid
    assert (await got(stale_h)).json()["item"] is None
    assert (await got(reg_h)).json()["item"] is None
    # Settings > What's new list: not for regulars or guests either
    assert all(i["id"] != aid for i in (await client.get(W, params={"app": "2.3.75"}, headers=reg_h)).json()["items"])
    lst = (await client.get("/api/v1/admin/announcements", headers=ah)).json()["items"]
    assert [a for a in lst if a["id"] == aid][0]["audience"]["returners"] is True


async def test_WB4_report_admin_only_and_buckets(client, db):
    _, ah = await make_user(db, user_type="admin")
    _, uh = await make_user(db)
    await make_user(db, last_open=NOW - timedelta(days=1), expo_push_tokens=["t"])
    await make_user(db, last_open=NOW - timedelta(days=30))
    await make_user(db, last_open=NOW - timedelta(days=100), expo_push_tokens=["t"])
    await make_user(db, last_open=NOW - timedelta(days=500))
    p, _ = await make_user(db)
    await make_video(db, p, created_at=NOW - timedelta(days=250))
    await make_user(db, email=None)
    assert (await client.get("/api/v1/admin/winback", headers=uh)).status_code == 403
    r = await client.get("/api/v1/admin/winback", headers=ah)
    assert r.status_code == 200, r.text
    g = r.json()["groups"]
    assert g["here"]["people"] == 1 and g["here"]["push"] == 1          # the other plain user has nothing: unknown
    assert g["away_2w_2m"]["people"] == 1
    assert g["away_2m_6m"]["people"] == 1 and g["away_2m_6m"]["push"] == 1
    assert g["away_6m_1y"]["people"] == 1
    assert g["away_1y_plus"]["people"] == 1
    assert g["unknown"]["people"] == 2 and g["unknown"]["email"] == 1   # uh's account + the one with no email
    assert r.json()["total"] == 7                                       # admin not counted


async def test_WB5_tries_counted_once_and_inside_7_days(db):
    u = [ObjectId() for _ in range(5)]
    aid = ObjectId()
    a = {"_id": aid, "feature": "show_me"}
    seen = NOW - timedelta(days=10)
    for x in u[:4]:
        await db.announce_seen.insert_one({"_id": f"{aid}:{x}", "a": aid, "at": seen, "state": "shown"})
    await db.announce_seen.insert_one({"_id": f"{aid}:{u[4]}", "a": aid, "at": NOW - timedelta(days=1), "state": "shown"})
    await adoption.used(db, u[0], "show_me", now=seen + timedelta(days=2))     # tried after: counts
    await adoption.used(db, u[0], "show_me", now=seen + timedelta(days=3))     # second time: ignored
    await adoption.used(db, u[1], "show_me", now=seen - timedelta(days=2))     # already used before
    await adoption.used(db, u[2], "show_me", now=seen + timedelta(days=9))     # too late
    await adoption.used(db, u[3], "groups", now=seen + timedelta(days=1))      # a different feature
    await adoption.used(db, u[3], "not_a_feature")
    assert await db.feature_use.count_documents({}) == 4
    t = await adoption.tried(db, a, now=NOW)
    assert t == {"shown": 5, "tried_7d": 1, "already": 1, "waiting": 1, "rate": round(1 / 3, 3)}
    assert await adoption.tried(db, {"_id": aid, "feature": "quick_posts"}) is None


async def test_WB6_find_friends_and_groups_count_a_try(client, db):
    await db.config.insert_one({"features": {"find_friends": True}})
    me, h = await make_user(db)
    r = await client.post("/api/v1/find-friends/match", json={"hashes": []}, headers=h)
    assert r.status_code == 200, r.text
    assert await db.feature_use.find_one({"_id": f"find_friends:{me}"})


async def test_WB7_a_broken_counter_never_breaks_the_feature(client, db, monkeypatch):
    await db.config.insert_one({"features": {"find_friends": True}})

    async def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(db.feature_use, "insert_one", boom, raising=False)
    _, h = await make_user(db)
    assert (await client.post("/api/v1/find-friends/match", json={"hashes": []}, headers=h)).status_code == 200
