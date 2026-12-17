"""Win-back email and push (winback_send.py). Attacks: off means nothing; a step
must be chosen too; only people who really left; never staff, known minors,
fake addresses, unsubscribed people or brand-new accounts; once per person
ever; daytime email, evening push; steps only go up one at a time; the
unsubscribe link can't be forged and a link checker opening it changes nothing."""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from app.services import winback_send as ws
from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
DAY = datetime(2026, 12, 20, 9, 0)      # 12:00 in Kampala
EVE = datetime(2026, 12, 20, 15, 30)    # 18:30 in Kampala
OLD = DAY - timedelta(days=300)


@pytest.fixture
def sent(monkeypatch):
    got = []

    async def fake(u):
        got.append(u["email"])
        return True
    monkeypatch.setattr(ws, "_send_email", fake)
    return got


async def _on(db, *keys, percent=100):
    await db.config.insert_one({"features": {k: True for k in keys}})
    for k in ("email", "push"):
        await db.winback_settings.insert_one({"_id": k, "percent": percent})


async def test_WS1_off_or_no_step_sends_nothing(db, sent):
    await make_user(db, created_at=OLD, last_open=DAY - timedelta(days=60), email="gone@gmail.com")
    assert (await ws.email_run(db, DAY))["sent"] == 0                 # switch off
    await db.config.insert_one({"features": {"winback_email": True}})
    assert (await ws.email_run(db, DAY))["sent"] == 0                 # on, but no step chosen
    assert sent == []


async def test_WS2_email_only_to_people_who_really_left_once(db, sent):
    await _on(db, "winback_email")
    gone, _ = await make_user(db, created_at=OLD, last_open=DAY - timedelta(days=60), email="gone@gmail.com")
    await make_user(db, created_at=OLD, last_open=DAY - timedelta(days=2), email="here@gmail.com")
    await make_user(db, created_at=DAY - timedelta(days=5), email="new@gmail.com")
    await make_user(db, user_type="admin", created_at=OLD, email="staff@gmail.com")
    await make_user(db, created_at=OLD, email="teen@gmail.com", date_of_birth=DAY - timedelta(days=365 * 15))
    await make_user(db, created_at=OLD, email="fake@example.com")
    await make_user(db, created_at=OLD, email="nope@gmail.com", email_optout=True)
    poster, _ = await make_user(db, created_at=OLD, email="poster@gmail.com")
    await make_video(db, poster, created_at=DAY - timedelta(days=3))
    quiet, _ = await make_user(db, created_at=OLD, email="quiet@yahoo.com")          # old app, never seen
    await ws.email_run(db, DAY)
    assert sorted(sent) == ["gone@gmail.com", "quiet@yahoo.com"]
    await ws.email_run(db, DAY + timedelta(days=3))
    assert len(sent) == 2                                             # once ever
    assert (await db.winback_stats.find_one({"_id": "email"}))["sent"] == 2


async def test_WS3_email_waits_for_their_daytime(db, sent):
    await _on(db, "winback_email")
    await make_user(db, created_at=OLD, last_open=DAY - timedelta(days=60), email="gone@gmail.com")
    await ws.email_run(db, datetime(2026, 12, 20, 1, 0))              # 04:00 in Kampala
    assert sent == []
    await ws.email_run(db, DAY)
    assert sent == ["gone@gmail.com"]


async def test_WS4_one_percent_means_about_one_percent(db, sent):
    await _on(db, "winback_email", percent=1)
    for i in range(300):
        await make_user(db, created_at=OLD, last_open=DAY - timedelta(days=60), email=f"p{i}@gmail.com")
    for _ in range(5):
        await ws.email_run(db, DAY)
    assert 0 < len(sent) <= 12


async def test_WS5_steps_one_at_a_time_and_admin_only(client, db):
    _, ah = await make_user(db, user_type="admin")
    _, uh = await make_user(db)
    U = "/api/v1/admin/winback/send"
    assert (await client.get(U, headers=uh)).status_code == 403
    assert (await client.put(f"{U}/email", json={"percent": 10}, headers=ah)).status_code == 400   # skipped 1%
    assert (await client.put(f"{U}/email", json={"percent": 1}, headers=ah)).json()["email"]["percent"] == 1
    assert (await client.put(f"{U}/email", json={"percent": 0}, headers=ah)).status_code == 400    # never back
    assert (await client.put(f"{U}/sms", json={"percent": 1}, headers=ah)).status_code == 400
    s = (await client.get(U, headers=ah)).json()
    assert s["email"]["on"] is False and s["push"]["percent"] == 0 and s["email"]["reply_to"] == ws.REPLY_TO


async def test_WS6_unsubscribe_cannot_be_forged_and_opening_changes_nothing(client, db, sent):
    await _on(db, "winback_email")
    uid, _ = await make_user(db, created_at=OLD, last_open=DAY - timedelta(days=60), email="gone@gmail.com")
    other, _ = await make_user(db, created_at=OLD, last_open=DAY - timedelta(days=60), email="other@gmail.com")
    tok = ws.unsub_token(uid)
    assert (await client.get(f"/unsubscribe/{tok}")).status_code == 200          # just the page
    assert not (await db.users.find_one({"_id": ObjectId(uid)})).get("email_optout")
    forged = f"{other}.{tok.split('.')[1]}"
    assert (await client.post(f"/unsubscribe/{forged}")).status_code == 404
    assert (await client.post(f"/unsubscribe/{tok}")).status_code == 200
    assert (await db.users.find_one({"_id": ObjectId(uid)}))["email_optout"] is True
    await ws.email_run(db, DAY)
    assert sent == ["other@gmail.com"]


async def test_WS7_the_email_itself(db):
    uid, _ = await make_user(db, display_name="amina <b>k</b>")
    u = await db.users.find_one({"_id": ObjectId(uid)})
    subject, text, html, unsub = ws.email_parts(u)
    assert text.startswith("Hi Amina,") and "<b>" not in html.split("Hi ")[1][:20]
    assert unsub in text and unsub in html and "/unsubscribe/" in unsub
    for bad in ("payout", "earn money", "mobile money", "your password:", "enter your code"):
        assert bad not in (text + html).lower()
    assert "never ask for your password" in text


async def test_WS8_push_once_in_the_evening_to_people_who_still_have_the_app(db, calls):
    await _on(db, "winback_push")
    await make_user(db, created_at=OLD, last_open=EVE - timedelta(days=30), expo_push_tokens=["tok-a"])
    await make_user(db, created_at=OLD, last_open=EVE - timedelta(days=5), expo_push_tokens=["tok-b"])     # still here
    await make_user(db, created_at=OLD, last_open=EVE - timedelta(days=250), expo_push_tokens=["tok-c"])   # too long ago
    await make_user(db, created_at=OLD, expo_push_tokens=["tok-d"])                                         # old account, never seen
    await make_user(db, created_at=EVE - timedelta(days=40), expo_push_tokens=["tok-e"])                   # newer, never seen
    await make_user(db, created_at=OLD, last_open=EVE - timedelta(days=30), expo_push_tokens=["tok-f"],
                    notification_prefs={"new_posts": False})
    await make_user(db, user_type="admin", created_at=OLD, last_open=EVE - timedelta(days=30), expo_push_tokens=["tok-g"])
    await ws.push_run(db, DAY - timedelta(hours=6))                   # morning: nothing
    await ws.push_run(db, EVE)
    await ws.push_run(db, EVE + timedelta(days=2))
    to = [m["to"] for name, a, k in calls["pushes"] if name == "send_push_batch_data" for m in a[0]]
    assert sorted(to) == ["tok-a", "tok-e"]
    msg = [m for name, a, k in calls["pushes"] if name == "send_push_batch_data" for m in a[0]][0]
    assert msg["title"] == ws.PUSH_TITLE and msg["data"]["type"] == "winback"
