"""paid_spread: a paid creator's dump becomes a drip (2 a day on the next
days). Nobody else is ever touched, nothing is lost, and they're told once."""
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from app.services import paid_creators as pc
from app.services import scheduled_publisher
from tests.pressure.conftest import make_user, make_video
from tests.pressure.test_replies_hashtags import _stitch_body, stream_not_ready  # noqa: F401

pytestmark = pytest.mark.asyncio

CDN = "https://wano-africadev.lon1.cdn.digitaloceanspaces.com"
PHOTO = {"media_type": "photo", "images": [f"{CDN}/a.jpg"], "description": "hi", "privacy": "public"}
TOKEN = ["ExponentPushToken[spread]"]


async def _switch(db, spread=True, reminders=False):
    await db.config.insert_one({"features": {"paid_spread": spread, "paid_creators": reminders}})


async def _paid(db, **extra):
    uid, h = await make_user(db, expo_push_tokens=TOKEN, **extra)
    await db.paid_creators.insert_one({"_id": ObjectId(uid), "active": True, "target": 20, "max_per_day": 2,
                                       "min_days": 15, "added_at": datetime.utcnow()})
    return uid, h


async def _post(client, h, **over):
    r = await client.post("/api/v1/videos/post", headers=h, json={**PHOTO, **over})
    assert r.status_code in (200, 201), r.text
    return r.json()["video_id"]


async def _doc(db, vid):
    return await db.videos.find_one({"_id": ObjectId(vid)})


def _kla(dt):
    return dt + timedelta(hours=3)


def _pushes(calls):
    return [a for n, a, k in calls["pushes"] if n == "send_push_message"]


async def test_third_post_today_is_queued_for_tomorrow(client, db, calls):
    await _switch(db)
    uid, h = await _paid(db)
    a, b = await _post(client, h), await _post(client, h)
    assert (await _doc(db, a))["is_active"] is True and (await _doc(db, b))["is_active"] is True
    c = await _post(client, h)
    d = await _doc(db, c)
    assert d["is_active"] is False and d["status"] == "scheduled" and d["spread"] is True
    now_kla = _kla(datetime.utcnow())
    when = _kla(d["scheduled_at"])
    assert when.date() == (now_kla + timedelta(days=1)).date() and when.hour == 10
    # Not on the profile count yet; counted when it goes out.
    assert (await db.users.find_one({"_id": ObjectId(uid)}))["videos_count"] == 2


async def test_a_dump_of_fifteen_becomes_two_a_day(client, db, calls):
    await _switch(db)
    uid, h = await _paid(db)
    ids = [await _post(client, h) for _ in range(15)]
    docs = [await _doc(db, i) for i in ids]
    live = [d for d in docs if d["is_active"]]
    queued = sorted((d for d in docs if d.get("spread")), key=lambda d: d["scheduled_at"])
    assert len(live) == 2 and len(queued) == 13
    per_day = {}
    for d in queued:
        k = _kla(d["scheduled_at"]).date()
        per_day[k] = per_day.get(k, 0) + 1
    assert set(per_day.values()) <= {1, 2} and len(per_day) == 7         # 2,2,2,2,2,2,1
    hours = sorted({_kla(d["scheduled_at"]).hour for d in queued})
    assert hours == [10, 19]
    # One message that day, not thirteen.
    got = _pushes(calls)
    assert len(got) == 1 and "go out 2 a day" in got[0][1] and "tomorrow at 10:00" in got[0][1]


async def test_queued_post_goes_live_on_its_day_counts_then_and_no_live_push(client, db, calls):
    await _switch(db)
    uid, h = await _paid(db)
    for _ in range(3):
        last = await _post(client, h)
    calls["pushes"].clear()
    await db.videos.update_one({"_id": ObjectId(last)}, {"$set": {"scheduled_at": datetime.utcnow() - timedelta(minutes=1)}})
    assert await scheduled_publisher.publish_due_posts() == 1
    d = await _doc(db, last)
    assert d["is_active"] is True and d["status"] == "published"
    assert abs((d["created_at"] - datetime.utcnow()).total_seconds()) < 60      # dated the day it went out
    assert (await db.users.find_one({"_id": ObjectId(uid)}))["videos_count"] == 3
    assert not any("now live" in str(a) for a in _pushes(calls))


async def test_ordinary_users_are_never_touched(client, db):
    await _switch(db)
    _, h = await make_user(db)
    ids = [await _post(client, h) for _ in range(6)]
    assert all([(await _doc(db, i))["is_active"] is True for i in ids])


async def test_switch_off_or_removed_from_list_posts_now(client, db):
    await _switch(db, spread=False)
    uid, h = await _paid(db)
    ids = [await _post(client, h) for _ in range(4)]
    assert all([(await _doc(db, i))["is_active"] for i in ids])
    await db.config.insert_one({"features": {"paid_spread": True}})
    await db.paid_creators.update_one({"_id": ObjectId(uid)}, {"$set": {"active": False}})
    assert (await _doc(db, await _post(client, h)))["is_active"] is True


async def test_replies_private_unlisted_trial_and_own_schedules_are_left_alone(client, db):
    await _switch(db)
    uid, h = await _paid(db)
    await _post(client, h); await _post(client, h)                       # today's 2 are out
    other, _ = await make_user(db)
    target = await make_video(db, other)
    for over in ({"privacy": "private"}, {"privacy": "unlisted"}, {"reply_to": target}):
        d = await _doc(db, await _post(client, h, **over))
        assert not d.get("spread"), over
    mine = (datetime.utcnow() + timedelta(days=3)).isoformat()
    d = await _doc(db, await _post(client, h, scheduled_at=mine))
    assert d["status"] == "scheduled" and not d.get("spread")


async def test_cloudflare_still_processing_still_counts_as_today(client, db):
    """Videos aren't 'ready' for a minute after posting; a dump mustn't slip through."""
    await _switch(db)
    uid, h = await _paid(db)
    for _ in range(2):
        await make_video(db, uid, created_at=datetime.utcnow(), isReadyToStream=False)
    assert (await _doc(db, await _post(client, h)))["spread"] is True


async def test_creators_own_scheduled_posts_take_their_slots(db):
    await _switch(db)
    uid, _ = await _paid(db)
    now = datetime(2026, 12, 10, 9)                                       # 12:00 Kampala
    for _ in range(2):
        await make_video(db, uid, created_at=now - timedelta(hours=1))
    tomorrow_noon = datetime(2026, 12, 11, 9)
    for _ in range(2):                                                    # tomorrow already full
        await make_video(db, uid, is_active=False, status="scheduled", scheduled_at=tomorrow_noon)
    slot = await pc.spread_slot(db, uid, now)
    assert _kla(slot) == datetime(2026, 12, 12, 10)


async def test_multi_clip_dump_is_spread_too(client, db, stream_not_ready):
    from app.services import stitch_jobs
    await _switch(db)
    uid, h = await _paid(db)
    for _ in range(2):
        await make_video(db, uid, created_at=datetime.utcnow())
    r = await client.post("/api/v1/videos/stitch", headers=h, json=_stitch_body())
    assert r.status_code == 202, r.text
    job = await db.pending_videos.find_one({"_id": ObjectId(r.json()["job_id"])})
    vid = await stitch_jobs._create_post(job, {"file_url": "https://videodelivery.net/abc/manifest/video.m3u8",
                                               "stream_uid": "abc", "duration": 5})
    d = await _doc(db, vid)
    assert d["spread"] is True and d["is_active"] is False


async def test_instant_heads_up_without_spreading(client, db, calls):
    """Reminders on, spreading off: the 3rd post gets the warning at once, once."""
    await _switch(db, spread=False, reminders=True)
    uid, h = await _paid(db)
    for _ in range(5):
        await _post(client, h)
    got = _pushes(calls)
    assert len(got) == 1 and "Only 2 videos a day count" in got[0][1]
    # and the 30-minute loop doesn't add a second message that day
    assert (await pc.creator_messages(db))["sent"] == 0


async def test_board_shows_the_queue(client, db):
    await _switch(db)
    uid, h = await _paid(db)
    for _ in range(5):
        await _post(client, h)
    _, ah = await make_user(db, user_type="admin")
    p = (await client.get("/api/v1/admin/paid-creators", headers=ah)).json()["creators"][0]
    assert p["queued"] == 3 and p["counted"] == 2


async def test_nothing_breaks_posting_if_the_check_fails(client, db, monkeypatch):
    await _switch(db)
    uid, h = await _paid(db)

    def boom(*a, **k):
        raise RuntimeError("db hiccup")
    monkeypatch.setattr(pc, "_counts", boom)
    for _ in range(4):
        assert (await _doc(db, await _post(client, h)))["is_active"] is True


def test_slot_hours():
    assert [pc.slot_hour(k, 2) for k in range(2)] == [10, 19]
    assert pc.slot_hour(0, 1) == 10
    assert [round(pc.slot_hour(k, 4), 1) for k in range(4)] == [10, 13, 16, 19]
