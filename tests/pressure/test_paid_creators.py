"""Paid creators: 20 videos a month, max 2 a day count, at least 15 days.
The board counts right, the messages go to the right person once, and
nothing is sent while the switch is off."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import paid_creators as pc
from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio

API = "/api/v1/admin/paid-creators"
TOKEN = ["ExponentPushToken[pc]"]


def _utc(y, m, d, h=9):
    """A Kampala wall-clock time (UTC+3) as naive UTC, the way posts are stored."""
    return datetime(y, m, d, h) - timedelta(hours=3)


async def _switch(db, on=True):
    await db.config.insert_one({"features": {"paid_creators": on}})


async def _creator(db, **extra):
    uid, h = await make_user(db, expo_push_tokens=TOKEN, **extra)
    await db.paid_creators.insert_one({"_id": ObjectId(uid), "active": True, "target": 20, "max_per_day": 2,
                                       "min_days": 15, "added_at": datetime.utcnow()})
    return uid


async def _posts(db, uid, days, per_day=1, month=(2026, 11), **extra):
    for d in days:
        for i in range(per_day):
            await make_video(db, uid, created_at=_utc(*month, d, 9 + i), **extra)


async def _progress(db, uid, now):
    row = await db.paid_creators.find_one({"_id": ObjectId(uid)})
    user = await db.users.find_one({"_id": ObjectId(uid)})
    return await pc.progress(db, row, user, now)


def _pushes(calls):
    return [(a[1], a[3] if len(a) > 3 else None) for n, a, k in calls["pushes"] if n == "send_push_message"]


# ---------------------------------------------------------------- counting

async def test_only_two_a_day_count_and_days_matter(db):
    uid = await _creator(db)
    await _posts(db, uid, [8], per_day=4)                  # Okello's style: 4 on one day
    await _posts(db, uid, [29], per_day=9)                 # ...and 9 on the last Sunday
    await _posts(db, uid, [10, 14, 17], per_day=1)
    p = await _progress(db, uid, _utc(2026, 11, 30, 20))
    assert p["posted"] == 16 and p["counted"] == 2 + 2 + 3 and p["days_posted"] == 5
    assert p["bunched_days"] == ["2026-11-08", "2026-11-29"]


async def test_month_done_only_when_spread_over_enough_days(db):
    uid = await _creator(db)
    await _posts(db, uid, range(1, 11), per_day=2)         # 20 counted, but on 10 days
    p = await _progress(db, uid, _utc(2026, 11, 20))
    assert p["counted"] == 20 and p["status"] == "spread"
    await _posts(db, uid, range(11, 16), per_day=1)        # 5 more days
    p = await _progress(db, uid, _utc(2026, 11, 20))
    assert p["days_posted"] == 15 and p["status"] == "exceeded" and p["counted"] == 25


async def test_deleted_private_held_and_unready_posts_dont_count(db):
    uid = await _creator(db)
    await _posts(db, uid, [3], is_active=False)
    await _posts(db, uid, [4], privacy="private")
    await _posts(db, uid, [5], privacy="unlisted")
    await _posts(db, uid, [6], moderation={"state": "held"})
    await _posts(db, uid, [7], isReadyToStream=False)
    await _posts(db, uid, [8])
    p = await _progress(db, uid, _utc(2026, 11, 20))
    assert p["counted"] == 1 and p["days_posted"] == 1


async def test_days_follow_the_creators_country(db):
    uid = await _creator(db)                               # Uganda, UTC+3
    # 22:30 UTC on the 9th is 01:30 on the 10th in Kampala: two different local days.
    await make_video(db, uid, created_at=datetime(2026, 11, 9, 20, 0))
    await make_video(db, uid, created_at=datetime(2026, 11, 9, 22, 30))
    p = await _progress(db, uid, _utc(2026, 11, 20))
    assert sorted(p["per_day"]) == ["2026-11-09", "2026-11-10"]


async def test_on_track_behind_and_quiet(db):
    a, b, c = await _creator(db), await _creator(db), await _creator(db)
    await _posts(db, a, range(1, 16))                      # 15 by the 15th: on track
    await _posts(db, b, [1, 2, 13, 14])                    # 4 by the 15th (10 expected): behind
    await _posts(db, c, range(1, 10))                      # 9, then nothing since the 9th
    now = _utc(2026, 11, 15, 18)
    assert (await _progress(db, a, now))["status"] == "on_track"
    assert (await _progress(db, b, now))["status"] == "behind"
    assert (await _progress(db, c, now))["status"] == "quiet"


async def test_past_month_is_final(client, db):
    uid = await _creator(db)
    await _posts(db, uid, range(1, 10))
    _, ah = await make_user(db, user_type="admin")
    r = await client.get(API + "?month=2026-10", headers=ah)
    assert r.status_code == 200
    r = await client.get(API + "?month=2026-11", headers=ah)
    p = r.json()["creators"][0]
    assert p["counted"] == 9 and p["finished"] is True and p["status"] == "ended_short"


# ---------------------------------------------------------------- messages

def _p(**kw):
    base = {"month": "2026-12", "month_name": "December", "target": 20, "max_per_day": 2, "min_days": 15,
            "counted": 0, "days_posted": 0, "days_left": 20, "days_since_last": 0, "today_posts": 0, "finished": False}
    base.update(kw)
    return base


MORNING = datetime(2026, 12, 12, 10)


def test_milestone_then_done_then_applause():
    assert pc.message_for(_p(counted=4, days_posted=4), set(), MORNING) is None
    k, t, b = pc.message_for(_p(counted=11, days_posted=11), set(), MORNING)
    assert k == "progress:2026-12:10" and "11 of your 20" in b and "9 to go" in b
    k, t, b = pc.message_for(_p(counted=20, days_posted=15), set(), MORNING)
    assert k == "done:2026-12" and "hit your 20" in t
    k, t, b = pc.message_for(_p(counted=21, days_posted=16), {"done:2026-12"}, MORNING)
    assert k == "applause:2026-12:1" and "👏" in t and "1 more than your 20" in b
    assert pc.message_for(_p(counted=23, days_posted=17), {"done:2026-12", "applause:2026-12:1"}, MORNING) is None
    k, *_ = pc.message_for(_p(counted=25, days_posted=18), {"done:2026-12", "applause:2026-12:1"}, MORNING)
    assert k == "applause:2026-12:5"


def test_hitting_20_on_too_few_days_asks_to_spread():
    k, t, b = pc.message_for(_p(counted=20, days_posted=10), set(), MORNING)
    assert k == "spread:2026-12" and "5 more days" in b


def test_third_post_today_gets_the_heads_up_once():
    k, t, b = pc.message_for(_p(counted=6, days_posted=4, today_posts=3), {"progress:2026-12:5"}, MORNING)
    assert k == "bunch:2026-12-12" and "Only 2 videos a day count" in b
    assert pc.message_for(_p(counted=6, days_posted=4, today_posts=3), {"progress:2026-12:5", "bunch:2026-12-12"}, MORNING) is None


def test_quiet_nudge_only_in_the_morning_and_every_three_days():
    p = _p(counted=6, days_posted=6, days_since_last=3)
    sent = {"progress:2026-12:5"}
    assert pc.message_for(p, sent, datetime(2026, 12, 12, 16)) is None           # afternoon: wait
    k, t, b = pc.message_for(p, sent, MORNING)
    assert k.startswith("quiet:2026-12:") and "3 days" in b and "14 videos to go" in b
    assert pc.message_for(p, sent | {k}, MORNING + timedelta(days=1)) is None    # same 3-day bucket
    assert pc.message_for(_p(counted=6, days_posted=6, days_since_last=2), sent, MORNING) is None


def test_finished_month_sends_nothing():
    assert pc.message_for(_p(counted=25, days_posted=20, finished=True), set(), MORNING) is None


async def test_switch_off_sends_nothing(db, calls):
    await _switch(db, False)
    uid = await _creator(db)
    now = datetime.now(timezone.utc)
    await _posts(db, uid, [now.day], per_day=3, month=(now.year, now.month))
    assert (await pc.creator_messages(db))["sent"] == 0
    assert _pushes(calls) == []


async def test_one_message_a_day_to_the_creator_only(db, calls, monkeypatch):
    await _switch(db)
    uid = await _creator(db)
    other, _ = await make_user(db, expo_push_tokens=["ExponentPushToken[other]"])
    for d in range(1, 12):
        await make_video(db, uid, created_at=_utc(2026, 12, d, 9))
    now = _utc(2026, 12, 12, 10)
    r = await pc.creator_messages(db, now)
    assert r["sent"] == 1
    got = _pushes(calls)
    assert len(got) == 1 and got[0][1].startswith("Nice one") and "11 of your 20" in got[0][0]
    # Same day: nothing more, even with a new reason (3 posts today).
    for _ in range(3):
        await make_video(db, uid, created_at=_utc(2026, 12, 12, 9))
    assert (await pc.creator_messages(db, now + timedelta(hours=1)))["sent"] == 0
    # Lower milestone (5) was marked as passed: it never arrives later.
    assert await db.paid_creator_sends.find_one({"_id": f"{uid}:progress:2026-12:5"})


async def test_no_messages_at_night_or_without_the_app(db, calls):
    await _switch(db)
    uid = await _creator(db)
    await db.users.update_one({"_id": ObjectId(uid)}, {"$set": {"expo_push_tokens": []}})
    for d in range(1, 12):
        await make_video(db, uid, created_at=_utc(2026, 12, d, 9))
    assert (await pc.creator_messages(db, _utc(2026, 12, 12, 10)))["sent"] == 0
    await db.users.update_one({"_id": ObjectId(uid)}, {"$set": {"expo_push_tokens": TOKEN}})
    assert (await pc.creator_messages(db, _utc(2026, 12, 12, 23)))["sent"] == 0      # 11pm Kampala
    assert (await pc.creator_messages(db, _utc(2026, 12, 13, 9)))["sent"] == 1


async def test_removed_creator_gets_nothing(client, db, calls):
    await _switch(db)
    uid = await _creator(db)
    for d in range(1, 12):
        await make_video(db, uid, created_at=_utc(2026, 12, d, 9))
    _, ah = await make_user(db, user_type="admin")
    assert (await client.delete(f"{API}/{uid}", headers=ah)).status_code == 200
    assert (await pc.creator_messages(db, _utc(2026, 12, 12, 10)))["sent"] == 0


async def test_monday_summary_to_admins_once(db, calls):
    await _switch(db)
    a = await _creator(db, display_name="Shami")
    for d in range(1, 8):
        await make_video(db, a, created_at=_utc(2026, 12, d, 9))
    await make_user(db, user_type="admin", expo_push_tokens=["ExponentPushToken[boss]"])
    monday = _utc(2026, 12, 7, 10)                          # Monday 10:00 Kampala
    assert (await pc.admin_summary(db, monday))["sent"] == 1
    assert (await pc.admin_summary(db, monday + timedelta(minutes=30)))["sent"] == 0
    assert (await pc.admin_summary(db, _utc(2026, 12, 8, 10)))["sent"] == 0       # Tuesday
    body, title = [x for x in _pushes(calls) if x[1] and x[1].startswith("Paid creators")][0]
    assert "Shami 7/20" in body


# ---------------------------------------------------------------- admin API

async def test_admin_add_edit_remove_and_guards(client, db):
    uid, h = await make_user(db, username="ShamiVlogUg")
    _, ah = await make_user(db, user_type="admin")
    assert (await client.get(API, headers=h)).status_code in (401, 403)            # not for creators
    assert (await client.post(API, headers=h, json={"user": "ShamiVlogUg"})).status_code in (401, 403)
    r = await client.post(API, headers=ah, json={"user": "@ShamiVlogUg", "note": "UGX 100k/month"})
    assert r.status_code == 200, r.text
    row = await db.paid_creators.find_one({"_id": ObjectId(uid)})
    assert (row["target"], row["max_per_day"], row["min_days"]) == (20, 2, 15)
    assert (await client.post(API, headers=ah, json={"user": "nobody_here"})).status_code == 404
    assert (await client.post(API, headers=ah, json={"user": "x", "target": 0})).status_code == 422
    assert (await client.patch(f"{API}/{uid}", headers=ah, json={"target": 25})).status_code == 200
    b = (await client.get(API, headers=ah)).json()
    assert b["switch_on"] is False and b["creators"][0]["target"] == 25 and b["creators"][0]["note"] == "UGX 100k/month"
    assert (await client.delete(f"{API}/{uid}", headers=ah)).status_code == 200
    assert (await client.get(API, headers=ah)).json()["creators"] == []
    assert (await client.delete(f"{API}/{uid}", headers=ah)).status_code == 404
    assert (await client.patch(f"{API}/nonsense", headers=ah, json={"target": 3})).status_code == 404
    assert await db.admin_log.count_documents({"action": {"$regex": "^paid_creator_"}}) == 3


async def test_board_never_shows_contact_details(client, db):
    uid = await _creator(db, email="secret@example.com", phone_number="+256700000000")
    _, ah = await make_user(db, user_type="admin")
    text = (await client.get(API, headers=ah)).text
    assert "secret@example.com" not in text and "+256700000000" not in text and "ExponentPushToken" not in text


async def test_board_with_the_servers_real_clock(client, db):
    """Production passes timezone-aware 'now'; the board must not trip over it."""
    uid = await _creator(db)
    now = datetime.now(timezone.utc)
    await make_video(db, uid, created_at=now.replace(tzinfo=None) - timedelta(minutes=5))
    _, ah = await make_user(db, user_type="admin")
    r = await client.get(API, headers=ah)
    assert r.status_code == 200, r.text
    p = r.json()["creators"][0]
    assert p["counted"] == 1 and p["today_posts"] in (0, 1)
    assert (await pc.creator_messages(db))["sent"] == 0      # switch off


def test_above_target_never_says_0_to_go():
    for n in range(20, 40):
        msg = pc.message_for(_p(counted=n, days_posted=16), {"done:2026-12"} | {f"applause:2026-12:{s}" for s in range(0, 40)}, MORNING)
        assert msg is None or "0 to go" not in msg[2]
