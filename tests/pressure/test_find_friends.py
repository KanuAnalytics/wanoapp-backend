"""Find friends (app/services/find_friends.py). Attacks: switch off, minors and
unknown birthdays never found, blocked people hidden, people who opted out,
junk and huge uploads, scrambles never stored, invite points once per new
account, not for old accounts, self-invites or the same phone, monthly cap."""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from app.services.find_friends import INVITE_POINTS, INVITES_PER_MONTH, scramble
from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
F = "/api/v1/find-friends"


async def _on(db):
    await db.config.insert_one({"features": {"find_friends": True}})


def _num(i: int) -> str:
    return f"+25677{i:07d}"


async def test_ff1_off_is_404(client, db):
    _, h = await make_user(db)
    assert (await client.post(f"{F}/match", json={"hashes": []}, headers=h)).status_code == 404
    assert (await client.get(f"/invite/abcd1234")).status_code in (200, 404, 410)


async def test_ff2_finds_only_allowed_people(client, db):
    await _on(db)
    me, h = await make_user(db, phone_number=_num(1))
    mum, _ = await make_user(db, phone_number=_num(2), display_name="Mum")
    teen, _ = await make_user(db, phone_number=_num(3), date_of_birth=datetime.utcnow() - timedelta(days=365 * 14))
    nob, _ = await make_user(db, phone_number=_num(4), date_of_birth=None)
    hidden, _ = await make_user(db, phone_number=_num(5), findable_by_phone=False)
    blocker, _ = await make_user(db, phone_number=_num(6), blocked_users=[ObjectId(me)])
    banned, _ = await make_user(db, phone_number=_num(7), is_banned=True)
    await make_video(db, mum, urls={"thumbnail": "https://x/t.jpg"})
    hashes = [scramble(_num(i)) for i in range(1, 9)] + ["junk", 5 * "z"]
    r = await client.post(f"{F}/match", json={"hashes": hashes}, headers=h)
    assert r.status_code == 200, r.text
    ids = [p["id"] for p in r.json()["people"]]
    assert ids == [mum]
    assert r.json()["people"][0]["latest"]["this_week"] == 1
    assert await db.users.count_documents({"contact_hashes": {"$exists": True}}) == 0
    assert not await db.list_collection_names() or "contacts" not in await db.list_collection_names()


async def test_ff3_limits(client, db):
    await _on(db)
    _, h = await make_user(db)
    big = [scramble(_num(i)) for i in range(3001)]
    assert (await client.post(f"{F}/match", json={"hashes": big}, headers=h)).status_code == 422
    codes = [(await client.post(f"{F}/match", json={"hashes": []}, headers=h)).status_code for _ in range(7)]
    assert codes.count(200) == 5 and codes[-1] == 429


async def test_ff4_opt_out(client, db):
    await _on(db)
    _, h = await make_user(db, phone_number=_num(10))
    friend, fh = await make_user(db, phone_number=_num(11))
    assert (await client.put(f"{F}/settings", json={"findable": False}, headers=fh)).json() == {"findable": False}
    r = await client.post(f"{F}/match", json={"hashes": [scramble(_num(11))]}, headers=h)
    assert r.json()["people"] == []


async def test_ff5_invites_points_once_and_capped(client, db):
    await _on(db)
    inviter, ih = await make_user(db, phone_number=_num(20))
    inv = (await client.get(f"{F}/invite", headers=ih)).json()
    assert inv["link"].endswith("/invite/" + inv["code"])
    assert (await client.get(f"{F}/invite", headers=ih)).json()["code"] == inv["code"]
    _, new_h = await make_user(db, phone_number=_num(21))
    assert (await client.post(f"{F}/joined", json={"code": inv["code"]}, headers=new_h)).json()["counted"] is True
    assert (await client.post(f"{F}/joined", json={"code": inv["code"]}, headers=new_h)).json()["counted"] is False
    _, old_h = await make_user(db, created_at=datetime.utcnow() - timedelta(days=30))
    assert (await client.post(f"{F}/joined", json={"code": inv["code"]}, headers=old_h)).json()["counted"] is False
    assert (await client.post(f"{F}/joined", json={"code": inv["code"]}, headers=ih)).json()["counted"] is False
    _, twin = await make_user(db, phone_number=_num(20), phone_hash=scramble(_num(20)))
    await db.users.update_one({"_id": ObjectId(inviter)}, {"$set": {"phone_hash": scramble(_num(20))}})
    assert (await client.post(f"{F}/joined", json={"code": inv["code"]}, headers=twin)).json()["counted"] is False
    w = await db.points_wallet.find_one({"_id": ObjectId(inviter)})
    assert w["balance"] == INVITE_POINTS
    for i in range(INVITES_PER_MONTH + 2):
        _, hh = await make_user(db)
        await client.post(f"{F}/joined", json={"code": inv["code"]}, headers=hh)
    w = await db.points_wallet.find_one({"_id": ObjectId(inviter)})
    assert w["balance"] == INVITE_POINTS * INVITES_PER_MONTH


async def test_ff6_invite_page_names_only_16_plus(client, db):
    await _on(db)
    _, ah = await make_user(db, display_name="Grace Adult")
    _, th = await make_user(db, display_name="Teen Name", date_of_birth=datetime.utcnow() - timedelta(days=365 * 14))
    a = (await client.get(f"{F}/invite", headers=ah)).json()["code"]
    t = (await client.get(f"{F}/invite", headers=th)).json()["code"]
    pa = await client.get(f"/invite/{a}", headers={"user-agent": "Mozilla/5.0 (Linux; Android 14)"})
    assert "Grace Adult invited you" in pa.text and "wano_invite" in pa.text
    # Dec 2026: "Open it" opens the app's home (apps had no screen for invite/... and showed "Unmatched route")
    assert "intent://app/app#Intent" in pa.text and "intent://invite/" not in pa.text
    pi = await client.get(f"/invite/{a}", headers={"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) Mobile/15E148"})
    assert 'href="wano://app/app"' in pi.text and "wano://invite" not in pi.text and "ct=share_" in pi.text
    assert '<meta property="og:image" content="https://wanoafrica.com/images/og-wano.jpg">' in pi.text
    pt = await client.get(f"/invite/{t}")
    assert "Teen Name" not in pt.text and "You&#x27;re invited" in pt.text or "You're invited" in pt.text
