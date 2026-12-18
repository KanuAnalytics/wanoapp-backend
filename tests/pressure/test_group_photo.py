"""Group photos (app 2.3.76): only the group's admins set one, only from
Wano's own storage, and Wano's nudity check looks at it like a profile
picture (with nudity_hold on, a clear nude photo comes down at once)."""

from datetime import datetime

import pytest
from bson import ObjectId

from app.services import groups as gsvc
from tests.pressure.conftest import make_user
from tests.pressure.test_nudity_check import CDN, fake  # noqa: F401  (fixture)
from tests.pressure.test_v276 import _group, _switch

pytestmark = pytest.mark.asyncio
G = "/api/v1/groups"


async def test_GP1_owner_sets_and_removes_a_photo(client, db):
    await _switch(db, groups=True)
    owner, h = await make_user(db)
    gid = await _group(db, owner)
    url = CDN + "profile-pictures/abc_group.jpg"
    r = await client.patch(f"{G}/{gid}", json={"photo": url}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["photo"] == url
    assert (await client.get(f"{G}/{gid}", headers=h)).json()["photo"] == url
    d = (await client.get(f"{G}/mine", headers=h)).json()
    assert d["groups"][0]["photo"] == url
    r = await client.patch(f"{G}/{gid}", json={"photo": ""}, headers=h)
    assert r.json()["photo"] is None
    assert "photo" not in await db.groups.find_one({"_id": gid})


async def test_GP2_only_wano_storage(client, db):
    await _switch(db, groups=True)
    owner, h = await make_user(db)
    gid = await _group(db, owner)
    for bad in ("https://evil.example.com/p.jpg", "http://" + CDN[8:] + "x.jpg", "javascript:alert(1)",
                "https://user:pw@" + CDN[8:] + "x.jpg", "data:image/png;base64,AAAA"):
        r = await client.patch(f"{G}/{gid}", json={"photo": bad}, headers=h)
        assert r.status_code == 422, bad
    assert (await client.patch(f"{G}/{gid}", json={"photo": 5}, headers=h)).status_code == 422


async def test_GP3_members_and_strangers_cant_change_it(client, db):
    await _switch(db, groups=True)
    owner, _ = await make_user(db)
    member, hm = await make_user(db)
    _, hs = await make_user(db)
    gid = await _group(db, owner)
    await db.group_members.insert_one({"_id": f"{gid}:{member}", "group_id": gid, "user_id": ObjectId(member),
                                       "role": "member", "state": "member", "joined_at": datetime.utcnow()})
    url = CDN + "profile-pictures/x.jpg"
    assert (await client.patch(f"{G}/{gid}", json={"photo": url}, headers=hm)).status_code == 403
    assert (await client.patch(f"{G}/{gid}", json={"photo": url}, headers=hs)).status_code == 403
    assert "photo" not in await db.groups.find_one({"_id": gid})


async def test_GP4_nude_photo_comes_down_with_hold_on(db, fake):  # noqa: F811
    await db.config.insert_one({"features": {"nudity_check": True, "nudity_hold": True}})
    owner, _ = await make_user(db)
    gid = await _group(db, owner)
    url = CDN + "profile-pictures/bad.jpg"
    await db.groups.update_one({"_id": gid}, {"$set": {"photo": url}})
    fake["tag"] = b"NUDE"
    assert await gsvc.check_photo(db, gid, url) == "strong"
    g = await db.groups.find_one({"_id": gid})
    assert "photo" not in g and g["photo_held"] == url
    rec = await db.nudity_checks.find_one({"kind": "group_photo"})
    assert rec and rec["held"] is True


async def test_GP5_clean_or_switch_off_leaves_it(db, fake):  # noqa: F811
    owner, _ = await make_user(db)
    gid = await _group(db, owner)
    url = CDN + "profile-pictures/ok.jpg"
    await db.groups.update_one({"_id": gid}, {"$set": {"photo": url}})
    await db.config.insert_one({"features": {"nudity_check": False}})
    fake["tag"] = b"NUDE"
    assert await gsvc.check_photo(db, gid, url) == "off"
    await db.config.delete_many({})
    await db.config.insert_one({"features": {"nudity_check": True, "nudity_hold": False}})
    assert await gsvc.check_photo(db, gid, url) == "strong"       # looked at and recorded, not taken down
    assert (await db.groups.find_one({"_id": gid}))["photo"] == url
    fake["tag"] = None
    url2 = CDN + "profile-pictures/ok2.jpg"
    await db.groups.update_one({"_id": gid}, {"$set": {"photo": url2}})
    assert await gsvc.check_photo(db, gid, url2) == "clean"
