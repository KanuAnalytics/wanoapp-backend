"""The same post sent twice makes one post (post_offline switch). Attacks: a
video retried after a lost reply, photos retried, a third and fourth retry,
the post limit not counting a retry, switch off (two posts, as before),
different photos (two posts), someone else's video (still refused), and a
deleted post retried (made again: they meant it)."""

import secrets

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user

pytestmark = pytest.mark.asyncio
CF = "https://videodelivery.net/{}/manifest/video.m3u8"
CDN = "https://wano-africadev.lon1.cdn.digitaloceanspaces.com/wanoafrica-dospaces-key/images"


async def _switch(db, on):
    await db.config.update_one({}, {"$set": {"features.post_offline": on}}, upsert=True)
    from app.services import features
    if hasattr(features, "_forget_cached"):
        features._forget_cached()


async def _video(client, h, uid, **over):
    body = {"remoteUrl": f"https://x/{uid}.mp4", "remoteUrl_CF": CF.format(uid), "title": "Kampala rain",
            "isReadyToStream": False, **over}
    return await client.post("/api/v1/videos/post", headers=h, json=body)


async def _photos(client, h, images, **over):
    body = {"media_type": "photo", "images": images, "title": "Owino market", **over}
    return await client.post("/api/v1/videos/post", headers=h, json=body)


async def test_PD1_video_retried_makes_one_post(client, db):
    await _switch(db, True)
    me, h = await make_user(db)
    uid = secrets.token_hex(16)
    r1 = await _video(client, h, uid)
    assert r1.status_code == 201, r1.text
    for _ in range(3):                                   # the queue can retry several times
        r = await _video(client, h, uid)
        assert r.status_code == 201 and r.json()["video_id"] == r1.json()["video_id"]
        assert r.json()["already_posted"] is True
    assert await db.videos.count_documents({"creator_id": ObjectId(me)}) == 1


async def test_PD2_photos_retried_make_one_post(client, db):
    await _switch(db, True)
    me, h = await make_user(db)
    imgs = [f"{CDN}/{secrets.token_hex(8)}.jpg" for _ in range(3)]
    r1 = await _photos(client, h, imgs)
    assert r1.status_code == 201, r1.text
    r2 = await _photos(client, h, imgs)
    assert r2.json() == {"message": "Already posted", "video_id": r1.json()["video_id"], "already_posted": True}
    # different photos (or the same in another order: a new post) -> a new post
    assert (await _photos(client, h, list(reversed(imgs)))).json().get("already_posted") is None
    assert (await _photos(client, h, [f"{CDN}/{secrets.token_hex(8)}.jpg"])).json().get("already_posted") is None
    assert await db.videos.count_documents({"creator_id": ObjectId(me)}) == 3


async def test_PD3_switch_off_as_before(client, db):
    await _switch(db, False)
    me, h = await make_user(db)
    imgs = [f"{CDN}/{secrets.token_hex(8)}.jpg"]
    assert (await _photos(client, h, imgs)).status_code == 201
    assert (await _photos(client, h, imgs)).status_code == 201
    assert await db.videos.count_documents({"creator_id": ObjectId(me)}) == 2


async def test_PD4_someone_elses_video_still_refused(client, db):
    await _switch(db, True)
    _, h1 = await make_user(db)
    _, h2 = await make_user(db)
    uid = secrets.token_hex(16)
    assert (await _video(client, h1, uid)).status_code == 201
    r = await _video(client, h2, uid)
    assert r.status_code == 400 and "already used by another post" in r.json()["detail"]


async def test_PD5_deleted_then_sent_again_is_made_again(client, db):
    await _switch(db, True)
    me, h = await make_user(db)
    imgs = [f"{CDN}/{secrets.token_hex(8)}.jpg"]
    vid = (await _photos(client, h, imgs)).json()["video_id"]
    await db.videos.delete_one({"_id": ObjectId(vid)})
    r = await _photos(client, h, imgs)
    assert r.status_code == 201 and r.json()["video_id"] != vid


async def test_PD6_a_retry_is_not_counted_against_the_post_limit(client, db, monkeypatch):
    await _switch(db, True)
    from app.services import post_limits
    calls = []

    async def check(db_, user):
        calls.append(user)
    monkeypatch.setattr(post_limits, "check", check)
    _, h = await make_user(db)
    uid = secrets.token_hex(16)
    await _video(client, h, uid)
    await _video(client, h, uid)
    assert len(calls) == 1
