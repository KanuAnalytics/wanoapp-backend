"""install_source (Dec 2026, app 2.3.84): which store each account's app came from.

Pressure points:
- switch off = 404 and nothing stored; testers-only = testers only;
- a troll: made-up stores refused, can't move an account to another store, can't count
  for someone else (the account comes from the token), signed-out calls refused;
- a first-timer: reported once after sign-in; a repeat is harmless;
- Admin numbers: per store accounts, new this week, posted; admins only.
"""

import random
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user
from app.services import install_source as svc

pytestmark = pytest.mark.asyncio
U = "/api/v1/install-source"


async def _switch(db, on=True, testers=None):
    await db.config.delete_many({})
    doc = {"features": {"install_source": bool(on and testers is None)}}
    if testers is not None:
        doc["features_testers_only"] = {"install_source": True}
        doc["feature_testers"] = testers
    await db.config.insert_one(doc)


async def test_off_is_404_and_stores_nothing(client, db):
    await _switch(db, on=False)
    uid, ah = await make_user(db)
    r = await client.post(U, headers=ah, json={"store": "palmstore"})
    assert r.status_code == 404
    assert "install_source" not in await db.users.find_one({"_id": ObjectId(uid)})


async def test_records_first_store_once(client, db):
    await _switch(db)
    uid, ah = await make_user(db)
    r = await client.post(U, headers=ah, json={"store": "palmstore"})
    assert r.status_code == 200 and r.json()["recorded"] is True
    r = await client.post(U, headers=ah, json={"store": "palmstore"})
    assert r.json()["recorded"] is False
    r = await client.post(U, headers=ah, json={"store": "play"})
    assert r.status_code == 200 and r.json()["recorded"] is False
    u = await db.users.find_one({"_id": ObjectId(uid)})
    assert u["install_source"] == "palmstore" and isinstance(u["install_source_at"], datetime)


@pytest.mark.parametrize("bad", ["", None, "PalmStoreX", "huawei", "$ne", {"$gt": ""}, ["play"], 1, "play ' or 1"])
async def test_made_up_stores_refused(client, db, bad):
    await _switch(db)
    uid, ah = await make_user(db)
    r = await client.post(U, headers=ah, json={"store": bad})
    assert r.status_code == 400
    assert "install_source" not in await db.users.find_one({"_id": ObjectId(uid)})


async def test_case_and_spaces_are_fine(client, db):
    await _switch(db)
    uid, ah = await make_user(db)
    assert (await client.post(U, headers=ah, json={"store": "  PalmStore "})).json()["recorded"] is True
    assert (await db.users.find_one({"_id": ObjectId(uid)}))["install_source"] == "palmstore"


async def test_signed_out_refused(client, db):
    await _switch(db)
    r = await client.post(U, json={"store": "play"})
    assert r.status_code == 401


async def test_cannot_count_for_someone_else(client, db):
    await _switch(db)
    other, _ = await make_user(db)
    _, ah = await make_user(db)
    r = await client.post(U, headers=ah, json={"store": "palmstore", "user_id": other, "_id": other})
    assert r.status_code == 200
    assert "install_source" not in await db.users.find_one({"_id": ObjectId(other)})


async def test_testers_only(client, db):
    tid, tah = await make_user(db)
    _, ah = await make_user(db)
    await _switch(db, testers=[tid])
    assert (await client.post(U, headers=ah, json={"store": "play"})).status_code == 404
    assert (await client.post(U, headers=tah, json={"store": "play"})).status_code == 200


async def test_admin_counts(client, db):
    await _switch(db)
    _, admin = await make_user(db, user_type="admin")
    _, plain = await make_user(db)
    old = datetime.utcnow() - timedelta(days=30)
    for i in range(3):
        await make_user(db, install_source="palmstore", install_source_at=datetime.utcnow(), videos_count=i)
    await make_user(db, install_source="palmstore", install_source_at=old)
    await make_user(db, install_source="play", install_source_at=old, videos_count=4)
    assert (await client.get(f"{U}/admin", headers=plain)).status_code == 403
    r = await client.get(f"{U}/admin", headers=admin)
    assert r.status_code == 200
    by = {x["store"]: x for x in r.json()["stores"]}
    assert by["palmstore"] == {**by["palmstore"], "accounts": 4, "new": 3, "posted": 2}
    assert by["play"]["accounts"] == 1 and by["play"]["new"] == 0 and by["play"]["posted"] == 1
    assert by["appstore"]["accounts"] == 0
    assert set(by) == set(svc.STORES)


async def test_random_world(client, db):
    """100 rounds of people reporting stores in any order: each keeps its first valid one."""
    await _switch(db)
    rnd = random.Random(84)
    people = [await make_user(db) for _ in range(12)]
    first = {}
    for _ in range(100):
        uid, ah = rnd.choice(people)
        store = rnd.choice(list(svc.STORES) + ["bad", "", "PLAY"])
        r = await client.post(U, headers=ah, json={"store": store})
        ok = store.strip().lower() in svc.STORES
        assert r.status_code == (200 if ok else 400)
        if ok:
            first.setdefault(uid, store.strip().lower())
    for uid, _ in people:
        u = await db.users.find_one({"_id": ObjectId(uid)})
        assert u.get("install_source") == first.get(uid)
