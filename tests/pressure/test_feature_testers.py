"""Testers mode for feature switches (services/features.py, Dec 2026).

Attacks: a non-tester (or a guest, or a forged token) seeing a testers-only switch;
a tester's request leaking "on" into the next person's request; a background job
treating a testers-only switch as on; unknown usernames silently ignored; more
than 20 testers; a non-admin changing testers; the emergency "all off" leaving
testers on; a switch that needs another one turning on for testers without it."""

import pytest

from tests.pressure.conftest import make_user
from app.services import features, creator_push

pytestmark = pytest.mark.asyncio
CF = "/api/v1/config/features"
AF = "/api/v1/admin/features"


async def _setup(client, db, key="chat_look"):
    _, ha = await make_user(db, user_type="admin", username="boss")
    tid, ht = await make_user(db, username="eilmer")
    _, hn = await make_user(db, username="someone")
    await db.config.insert_one({"features": {}})
    r = await client.put(f"{AF}/testers", json={"usernames": ["@Eilmer"]}, headers=ha)
    assert r.status_code == 200, r.text
    r = await client.put(f"{AF}/testers-only", json={"key": key, "testers_only": True}, headers=ha)
    assert r.status_code == 200, r.text
    return ha, ht, hn, tid


async def test_t1_only_testers_see_it(client, db):
    ha, ht, hn, _ = await _setup(client, db)
    assert (await client.get(CF, headers=ht)).json()["chat_look"] is True
    assert (await client.get(CF, headers=hn)).json()["chat_look"] is False
    assert (await client.get(CF)).json()["chat_look"] is False
    assert (await client.get(CF, headers={"Authorization": "Bearer forged.token.here"})).json()["chat_look"] is False
    # and the admin's normal switch list still says off for everyone
    assert (await client.get(AF, headers=ha)).json()["chat_look"] is False


async def test_t2_server_parts_work_for_testers_only(client, db):
    _, ht, hn, _ = await _setup(client, db)
    url = "/api/v1/link-preview?url=https://example.org/a"
    assert (await client.get(url, headers=ht)).status_code == 200
    assert (await client.get(url, headers=hn)).status_code == 404


async def test_t3_no_leak_between_requests_or_into_background_jobs(client, db):
    _, ht, hn, _ = await _setup(client, db)
    assert (await client.get(CF, headers=ht)).json()["chat_look"] is True
    assert (await client.get(CF)).json()["chat_look"] is False                  # next request, a guest
    assert (await client.get("/api/v1/link-preview?url=https://example.org/a", headers=hn)).status_code == 404
    features.note_viewer(None)
    assert await creator_push.on(db, "chat_look") is False                    # a background job: no viewer


async def test_t4_admin_rules(client, db):
    ha, ht, hn, _ = await _setup(client, db)
    r = await client.put(f"{AF}/testers", json={"usernames": ["eilmer", "ghost_nobody"]}, headers=ha)
    assert r.status_code == 404 and "ghost_nobody" in r.text
    r = await client.put(f"{AF}/testers", json={"usernames": [f"u{i}" for i in range(21)]}, headers=ha)
    assert r.status_code in (400, 422)
    assert (await client.put(f"{AF}/testers", json={"usernames": ["someone"]}, headers=hn)).status_code == 403
    assert (await client.put(f"{AF}/testers-only", json={"key": "chat_look", "testers_only": False}, headers=ht)).status_code == 403
    st = (await client.get(f"{AF}/testers", headers=ha)).json()
    assert [p["username"] for p in st["people"]] == ["eilmer"] and st["testers_only"] == {"chat_look": True}


async def test_t5_all_off_includes_testers(client, db):
    ha, ht, _, _ = await _setup(client, db)
    assert (await client.post(f"{AF}/all-off", headers=ha)).status_code == 200
    assert (await client.get(CF, headers=ht)).json()["chat_look"] is False


async def test_t6_needs_still_respected(client, db):
    ha, ht, _, _ = await _setup(client, db, key="comment_plus")      # needs comment_guard, which is off
    assert (await client.get(CF, headers=ht)).json()["comment_plus"] is False
    await client.put(f"{AF}/testers-only", json={"key": "comment_guard", "testers_only": True}, headers=ha)
    j = (await client.get(CF, headers=ht)).json()
    assert j["comment_plus"] is True and j["comment_guard"] is True


async def test_t7_everyone_switch_still_works(client, db):
    ha, ht, hn, _ = await _setup(client, db)
    assert (await client.put(AF, json={"key": "ui_alive", "on": True}, headers=ha)).status_code == 200
    assert (await client.get(CF, headers=hn)).json()["ui_alive"] is True
    assert (await client.get(CF)).json()["ui_alive"] is True
