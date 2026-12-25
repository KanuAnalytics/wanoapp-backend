"""Edit a post after posting ("post_edit", Dec 2026).

Honest people: a typo fixed right after posting is free and unlabelled; 3 more
edits within 7 days; a scheduled post changes freely.
Tricksters: no 4th edit, no edits after 7 days, can't add a link, phone number,
rude word or live challenge hashtag after the post has views, can't edit someone
else's post or one under review; earlier versions are kept; off = as before.
"""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio


async def _on(db):
    await db.config.delete_many({})
    await db.config.insert_one({"features": {"post_edit": True}})


async def _post(db, uid, minutes_ago=60, **kw):
    return await make_video(db, uid, title="Kampla nights", description="best food #kampala",
                            hashtags=["kampala"], created_at=datetime.utcnow() - timedelta(minutes=minutes_ago), **kw)


def U(v):
    return f"/api/v1/videos/{v}"


async def test_e1_free_fix_then_three_edits(client, db):
    await _on(db)
    uid, h = await make_user(db)
    v = await _post(db, uid, minutes_ago=2)
    r = await client.put(U(v), json={"title": "Kampala nights"}, headers=h)
    assert r.status_code == 200, r.text
    d = await db.videos.find_one({"_id": ObjectId(v)})
    assert d["title"] == "Kampala nights" and not d.get("edited_at") and d["free_edits"] == 1
    assert d["edit_history"][0]["title"] == "Kampla nights"
    st = (await client.get(f"{U(v)}/edit-state", headers=h)).json()
    assert st["edits_left"] == 3 and st["free_until"]


async def test_e2_limit_and_label(client, db):
    await _on(db)
    uid, h = await make_user(db)
    v = await _post(db, uid)
    for i in range(3):
        r = await client.put(U(v), json={"description": f"best food {i} #kampala"}, headers=h)
        assert r.status_code == 200, r.text
    r = await client.put(U(v), json={"description": "one more #kampala"}, headers=h)
    assert r.status_code == 403 and "3 edits" in r.text
    d = await db.videos.find_one({"_id": ObjectId(v)})
    assert d["edit_count"] == 3 and d.get("edited_at") and len(d["edit_history"]) == 3
    # the same words again isn't an edit and doesn't fail
    assert (await client.put(U(v), json={"description": d["description"]}, headers=h)).status_code == 200
    # privacy and comments still change freely
    assert (await client.put(U(v), json={"comments_enabled": False}, headers=h)).status_code == 200
    # Everyone sees "Edited" in feeds
    from app.api.v1.feed import FeedVideo, _with_replies
    out = await _with_replies([FeedVideo(id=v, creator_id=uid, views_count=0, likes_count=0)])
    assert out[0].edited is True


async def test_e3_after_seven_days(client, db):
    await _on(db)
    uid, h = await make_user(db)
    v = await _post(db, uid, minutes_ago=8 * 24 * 60)
    r = await client.put(U(v), json={"title": "new"}, headers=h)
    assert r.status_code == 403 and "7 days" in r.text


async def test_e4_no_bait_and_switch(client, db):
    await _on(db)
    uid, h = await make_user(db)
    v = await _post(db, uid)
    for bad in ("DM me www.easy-money.ug", "call +256 772 123456 now", "you are a bitch"):
        r = await client.put(U(v), json={"description": bad}, headers=h)
        assert r.status_code == 400, bad
    await db.challenges.insert_one({"hashtag": "DanceUG", "starts_at": datetime.utcnow() - timedelta(days=1),
                                    "ends_at": datetime.utcnow() + timedelta(days=1)})
    r = await client.put(U(v), json={"description": "joining #DanceUG"}, headers=h)
    assert r.status_code == 400 and "live challenge" in r.text
    d = await db.videos.find_one({"_id": ObjectId(v)})
    assert d["description"] == "best food #kampala" and not d.get("edit_count")


async def test_e5_hashtags_follow_words(client, db):
    await _on(db)
    uid, h = await make_user(db)
    v = await _post(db, uid)
    r = await client.put(U(v), json={"description": "street food #KampalaEats #ugfood", "hashtags": ["spam"]}, headers=h)
    assert r.status_code == 200
    d = await db.videos.find_one({"_id": ObjectId(v)})
    assert d["hashtags"] == ["KampalaEats", "ugfood"]


async def test_e6_not_yours_held_scheduled(client, db):
    await _on(db)
    uid, h = await make_user(db)
    _, other = await make_user(db)
    v = await _post(db, uid)
    assert (await client.put(U(v), json={"title": "x"}, headers=other)).status_code == 403
    assert (await client.get(f"{U(v)}/edit-state", headers=other)).status_code == 404
    held = await _post(db, uid, moderation={"state": "held"})
    assert (await client.put(U(held), json={"title": "x"}, headers=h)).status_code == 409
    sched = await _post(db, uid, minutes_ago=60 * 24 * 10, status="scheduled")
    for i in range(6):
        assert (await client.put(U(sched), json={"title": f"t{i} www.ok.com"}, headers=h)).status_code == 200
    d = await db.videos.find_one({"_id": ObjectId(sched)})
    assert not d.get("edited_at") and not d.get("edit_count")


async def test_e7_off_is_as_before(client, db):
    await db.config.delete_many({})
    await db.config.insert_one({"features": {}})
    uid, h = await make_user(db)
    v = await _post(db, uid, minutes_ago=60 * 24 * 30)
    for i in range(5):
        assert (await client.put(U(v), json={"title": f"t{i}"}, headers=h)).status_code == 200
    assert (await client.get(f"{U(v)}/edit-state", headers=h)).status_code == 404


async def test_e8_two_saves_at_once_cant_make_four(client, db, monkeypatch):
    """Both Saves read "1 left"; only one may land."""
    await _on(db)
    uid, h = await make_user(db)
    v = await _post(db, uid, edit_count=3)
    from app.services import post_edit
    real = post_edit.state
    monkeypatch.setattr(post_edit, "state", lambda video, now=None: {**real(video, now), "can_edit": True, "why": None})
    r = await client.put(U(v), json={"title": "sneaky"}, headers=h)
    assert r.status_code == 409
    d = await db.videos.find_one({"_id": ObjectId(v)})
    assert d["title"] == "Kampla nights" and d["edit_count"] == 3


async def test_e9_dates_and_prices_arent_phone_numbers(client, db):
    await _on(db)
    uid, h = await make_user(db)
    v = await _post(db, uid)
    r = await client.put(U(v), json={"description": "Show on 2026-12-31, 50000 UGX, 1,000,000 views #kampala"}, headers=h)
    assert r.status_code == 200, r.text
    r = await client.put(U(v), json={"description": "WhatsApp 0772 123 456"}, headers=h)
    assert r.status_code == 400
