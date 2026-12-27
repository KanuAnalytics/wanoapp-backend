"""Wano Team notes to a few named people (Admin > Wano Team > Note to named people).

Pressure points: owners only; switch off = 404; up to 10 people; unknown names reported,
never guessed; the same note twice reaches each person once (double click, retry);
money promises refused; injection-looking names refused; each person sees it only in
their own thread; it's in the activity log."""

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user
from tests.pressure.test_announce_plus import _admin, _switch

pytestmark = pytest.mark.asyncio
N = "/api/v1/team/notes"


async def _owner(db):
    oid, oh = await _admin(db)
    await db.users.update_one({"_id": ObjectId(oid)}, {"$set": {"staff_role": "owner"}})
    return oid, oh


async def test_owner_sends_once_to_named_people_only(client, db):
    await _switch(db, wano_team=True, safe_ban=True)
    _, oh = await _owner(db)
    await make_user(db, display_name="Wano Team", official=True)
    a, ah = await make_user(db, username="blaze")
    b, bh = await make_user(db, username="Dan256")
    c, ch = await make_user(db, username="someoneelse")
    body = {"usernames": ["@Blaze", "dan256", "nobody_here", "dan256"], "title": "Tag #luganda",
            "body": "Posting in Luganda? Pick Luganda when you post so speakers find you."}
    r = await client.post(N, json=body, headers=oh)
    assert r.status_code == 200, r.text
    assert sorted(r.json()["sent"]) == ["Dan256", "blaze"] and r.json()["not_found"] == ["nobody_here"]
    again = (await client.post(N, json=body, headers=oh)).json()
    assert again["sent"] == [] and sorted(again["already_sent"]) == ["Dan256", "blaze"]
    for uid in (a, b):
        assert await db.team_inbox.count_documents({"user": ObjectId(uid)}) == 1
    assert await db.team_inbox.count_documents({"user": ObjectId(c)}) == 0
    t = (await client.get("/api/v1/team/thread", headers=ah)).json()
    assert "Tag #luganda" in str(t)
    assert "Tag #luganda" not in str((await client.get("/api/v1/team/thread", headers=ch)).json())


async def test_only_owners_and_limits(client, db):
    await _switch(db, wano_team=True, safe_ban=True)
    _, oh = await _owner(db)
    _, a2h = await _admin(db)
    _, uh = await make_user(db, username="plainuser")
    ok = {"usernames": ["plainuser"], "title": "Hi", "body": "Hello"}
    assert (await client.post(N, json=ok, headers=a2h)).status_code == 403
    assert (await client.post(N, json=ok, headers=uh)).status_code == 403
    assert (await client.post(N, json=ok)).status_code == 401
    many = {**ok, "usernames": [f"u{i}" for i in range(11)]}
    assert (await client.post(N, json=many, headers=oh)).status_code == 400
    money = {**ok, "body": "Post daily and get paid to mobile money"}
    assert (await client.post(N, json=money, headers=oh)).status_code == 400
    for bad in [[], ["$ne"], ["a b"], ['x"}']]:
        assert (await client.post(N, json={**ok, "usernames": bad}, headers=oh)).status_code == 400, bad
    assert (await client.post(N, json={**ok, "title": "  "}, headers=oh)).status_code == 400


async def test_switch_off_is_404(client, db):
    await _switch(db, wano_team=False, safe_ban=True)
    _, oh = await _owner(db)
    await make_user(db, username="plain2")
    r = await client.post(N, json={"usernames": ["plain2"], "title": "Hi", "body": "Hello"}, headers=oh)
    assert r.status_code == 404
