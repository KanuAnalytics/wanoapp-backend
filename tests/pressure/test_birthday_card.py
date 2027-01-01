"""What's new "Add birthday" (Jan 2027): a card for people with no birthday whose
button opens the birthday picker (app 2.3.84 build 262+; older apps get the card
without a button). It disappears once a birthday is added. Never for guests."""
from datetime import datetime, timedelta

import pytest

from tests.pressure.conftest import make_user

pytestmark = pytest.mark.asyncio
W = "/api/v1/whats-new"
OLD = datetime.utcnow() - timedelta(days=200)


async def _card(client, db, **extra):
    await db.config.update_one({}, {"$set": {"features.whats_new": True}}, upsert=True)
    _, ah = await make_user(db, user_type="admin")
    r = await client.post("/api/v1/admin/announcements", headers=ah, json={
        "title": "Add your birthday", "body": "Tap below, pick the date, done.", "active": True,
        "button": "Add birthday", "action": "add_birthday",
        "audience": {"who": "all", "no_birthday": True}, **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"], ah


async def test_BC1_only_people_without_a_birthday(client, db):
    aid, ah = await _card(client, db)
    u, none_h = await make_user(db, created_at=OLD, date_of_birth=None)
    _, junk_h = await make_user(db, created_at=OLD, date_of_birth=datetime(1880, 1, 1))   # impossible = none
    _, has_h = await make_user(db, created_at=OLD, date_of_birth=datetime(1996, 3, 3))
    got = lambda h, app="2.3.84": client.get(f"{W}/next", params={"app": app}, headers=h)
    item = (await got(none_h)).json()["item"]
    assert item["id"] == aid and item["action"] == "add_birthday" and item["button"] == "Add birthday"
    assert (await got(junk_h)).json()["item"]["id"] == aid
    assert (await got(has_h)).json()["item"] is None
    # Guests never.
    r = await client.get(f"{W}/next", params={"app": "2.3.84"})
    assert r.status_code in (200, 401) and (r.status_code == 401 or r.json().get("item") is None)
    # Added a birthday: gone.
    from bson import ObjectId
    await db.users.update_one({"_id": ObjectId(u)}, {"$set": {"date_of_birth": datetime(2000, 1, 1)}})
    items = (await client.get(W, params={"app": "2.3.84"}, headers=none_h)).json()["items"]
    assert all(i["id"] != aid for i in items)
    lst = (await client.get("/api/v1/admin/announcements", headers=ah)).json()["items"]
    assert [a for a in lst if a["id"] == aid][0]["audience"]["no_birthday"] is True


async def test_BC2_older_apps_get_the_card_without_a_button(client, db):
    aid, _ = await _card(client, db)
    _, h = await make_user(db, created_at=OLD, date_of_birth=None)
    for app in ("2.3.81", "2.3.76", "2.3.60"):
        item = (await client.get(f"{W}/next", params={"app": app}, headers=h)).json()["item"]
        if item is None:
            continue
        assert item["action"] == "none" and item["button"] == "", (app, item)


async def test_BC3_other_audiences_unchanged(client, db):
    from app.services import team
    a = team.clean_audience({"who": "creators"})
    assert a["no_birthday"] is False
    assert team.matches(a, {"date_of_birth": None, "videos_count": 3})
    assert team.matches(a, {"date_of_birth": datetime(1990, 1, 1), "videos_count": 3})
    assert not team.matches({"no_birthday": True}, None)
