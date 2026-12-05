"""Liking a post that's already liked (the app's saved feed can be older than
the like): no error, so the heart stays red; nothing counted twice; unliking
still works."""

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio


async def test_LA1_like_twice_is_harmless(client, db):
    owner, _ = await make_user(db)
    vid = await make_video(db, owner)
    me, h = await make_user(db)
    r1 = await client.post(f"/api/v1/videos/{vid}/like", headers=h)
    r2 = await client.post(f"/api/v1/videos/{vid}/like", headers=h)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r2.json()["already_liked"] is True and r2.json()["current_likes"] == r1.json()["current_likes"]
    u = await db.users.find_one({"_id": ObjectId(me)})
    assert u["liked_videos"].count(ObjectId(vid)) == 1
    assert await db.notifications.count_documents({"type": "like", "post_id": ObjectId(vid)}) == 1
    assert (await client.delete(f"/api/v1/videos/{vid}/like", headers=h)).status_code == 200
    u = await db.users.find_one({"_id": ObjectId(me)})
    assert ObjectId(vid) not in u.get("liked_videos", [])
