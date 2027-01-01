"""post_share_ask (Jan 2027): GET /videos/{id}/share-card, "is my new post
watchable, and which shares will work?". Attacks first: other people's posts,
junk ids, switch off, not ready, moderation, private/scheduled/deleted posts,
every age band, Status switched off, photos, long videos, and no view counted."""
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
ADULT = datetime(1994, 4, 4)


def _yrs(y, extra_days=0):
    return datetime.utcnow() - timedelta(days=round((y + 0.5) * 365.25) + extra_days)


async def _on(db, share=True, status=True):
    await db.config.update_one({}, {"$set": {"features.post_share_ask": share, "features.status_share": status}},
                               upsert=True)


async def _card(client, h, vid):
    return await client.get(f"/api/v1/videos/{vid}/share-card", headers=h)


async def test_SA1_switch_off_is_404_and_nothing_leaks(client, db):
    await _on(db, share=False)
    me, h = await make_user(db, date_of_birth=ADULT)
    vid = await make_video(db, me)
    r = await _card(client, h, vid)
    assert r.status_code == 404
    assert "ready" not in r.text


async def test_SA2_adult_ready_gets_status_and_link(client, db):
    await _on(db)
    me, h = await make_user(db, date_of_birth=ADULT)
    vid = await make_video(db, me, title="Kampala at night", metadata={"duration": 21})
    r = await _card(client, h, vid)
    assert r.status_code == 200, r.text
    assert r.json() == {"ready": True, "status": True, "link": True, "title": "Kampala at night"}


async def test_SA3_only_the_creator_may_ask(client, db):
    await _on(db)
    me, _ = await make_user(db, date_of_birth=ADULT)
    _, other_h = await make_user(db, date_of_birth=ADULT)
    vid = await make_video(db, me)
    assert (await _card(client, other_h, vid)).status_code == 404
    assert (await client.get(f"/api/v1/videos/{vid}/share-card")).status_code in (401, 403)


async def test_SA4_junk_and_missing_ids(client, db):
    await _on(db)
    _, h = await make_user(db, date_of_birth=ADULT)
    for bad in ("nope", "0" * 24, str(ObjectId()), "%24ne", "a" * 300):
        r = await _card(client, h, bad)
        assert r.status_code in (404, 422), (bad, r.status_code)


async def test_SA5_not_watchable_yet_then_ready(client, db):
    await _on(db)
    me, h = await make_user(db, date_of_birth=ADULT)
    vid = await make_video(db, me, isReadyToStream=False)
    assert (await _card(client, h, vid)).json() == {"ready": False}
    await db.videos.update_one({"_id": ObjectId(vid)}, {"$set": {"isReadyToStream": True}})
    assert (await _card(client, h, vid)).json()["ready"] is True


async def test_SA6_moderation_held_or_removed_never_ready_and_says_gone(client, db):
    await _on(db)
    me, h = await make_user(db, date_of_birth=ADULT)
    for state in ("held", "removed"):
        vid = await make_video(db, me, moderation={"state": state})
        assert (await _card(client, h, vid)).json() == {"ready": False, "gone": True}


async def test_SA7_private_scheduled_deleted_cancelled(client, db):
    await _on(db)
    me, h = await make_user(db, date_of_birth=ADULT)
    priv = await make_video(db, me, privacy="private")
    assert (await _card(client, h, priv)).json() == {"ready": False}
    sched = await make_video(db, me, status="scheduled")
    assert (await _card(client, h, sched)).json() == {"ready": False}
    gone = await make_video(db, me, is_active=False)
    assert (await _card(client, h, gone)).status_code == 404
    canc = await make_video(db, me, status="cancelled")
    assert (await _card(client, h, canc)).status_code == 404


async def test_SA8_age_bands(client, db):
    await _on(db)
    cases = [
        (_yrs(14), False, False),      # under 16: no public page, no Status
        (_yrs(16), False, True),       # 16-17: public page, no Status (Status is 18+)
        (_yrs(17), False, True),
        (_yrs(19), True, True),
        (None, False, False),          # unknown birthday: neither
        (datetime(1880, 1, 1), False, False),   # impossible date counts as unknown
    ]
    for dob, status, link in cases:
        me, h = await make_user(db, date_of_birth=dob)
        vid = await make_video(db, me, metadata={"duration": 15})
        body = (await _card(client, h, vid)).json()
        assert body["ready"] is True
        assert (body["status"], body["link"]) == (status, link), (dob, body)


async def test_SA9_status_rules(client, db):
    me, h = await make_user(db, date_of_birth=ADULT)
    # Status switched off for everyone: link only.
    await _on(db, status=False)
    vid = await make_video(db, me, metadata={"duration": 15})
    assert (await _card(client, h, vid)).json()["status"] is False
    await _on(db)
    # The creator turned Status off for their videos.
    off, oh = await make_user(db, date_of_birth=ADULT, status_share_off=True)
    v2 = await make_video(db, off)
    assert (await _card(client, oh, v2)).json() == {"ready": True, "status": False, "link": True, "title": "clip"}
    # Longer than Status allows.
    from app.services import status_share
    v3 = await make_video(db, me, metadata={"duration": status_share.MAX_SECONDS + 1})
    assert (await _card(client, h, v3)).json()["status"] is False
    # Photo post: a link, never Status.
    v4 = await make_video(db, me, media_type="photo", images=["https://x/a.jpg"])
    assert (await _card(client, h, v4)).json()["status"] is False


async def test_SA10_asking_never_counts_a_view_or_writes(client, db):
    await _on(db)
    me, h = await make_user(db, date_of_birth=ADULT)
    vid = await make_video(db, me)
    before = await db.videos.find_one({"_id": ObjectId(vid)})
    for _ in range(25):
        assert (await _card(client, h, vid)).status_code == 200
    after = await db.videos.find_one({"_id": ObjectId(vid)})
    assert after == before
    assert await db.status_files.count_documents({}) == 0


async def test_SA11_title_is_trimmed_and_safe(client, db):
    await _on(db)
    me, h = await make_user(db, date_of_birth=ADULT)
    vid = await make_video(db, me, title="x" * 500)
    assert len((await _card(client, h, vid)).json()["title"]) == 100
    v2 = await make_video(db, me, title=None, description="Lagos rain")
    assert (await _card(client, h, v2)).json()["title"] == "Lagos rain"
    v3 = await make_video(db, me, title={"$gt": ""}, description=None)
    assert (await _card(client, h, v3)).json()["title"] == ""


async def test_SA12_banned_or_deleted_creator_gets_no_link(client, db):
    await _on(db)
    me, h = await make_user(db, date_of_birth=ADULT)
    vid = await make_video(db, me)
    await db.users.update_one({"_id": ObjectId(me)}, {"$set": {"is_banned": True}})
    r = await _card(client, h, vid)
    if r.status_code == 200:      # a banned account may still be signed in on a phone
        assert r.json().get("link") is False
