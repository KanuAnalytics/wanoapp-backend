"""Groups after the pressure tests (groups_safety, groups_live, country groups).

Written as the five people from the pressure test, twice over (round 1: the
plain path; round 2: the same person pushing harder, looking for bugs):
A first-time user, B a Wano regular, C someone who wants to prove Wano is a bad
place, D a scammer or hacker, E everyday use; plus F the country tool.
"""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from app.services import groups as gsvc
from app.services import groups_plus as gp
from tests.pressure.conftest import make_user
from tests.pressure.test_v276 import _group, _switch

pytestmark = pytest.mark.asyncio
G = "/api/v1/groups"
ON = dict(groups=True, groups_safety=True, groups_live=True)


async def _join(db, gid, uid, role="member", hours_ago=48, **kw):
    await db.group_members.insert_one({"_id": f"{gid}:{uid}", "group_id": gid, "user_id": ObjectId(uid), "role": role,
                                       "state": "member", "joined_at": datetime.utcnow() - timedelta(hours=hours_ago),
                                       "notify": "all", "last_read": datetime.utcnow() - timedelta(hours=hours_ago), **kw})
    await db.groups.update_one({"_id": gid}, {"$inc": {"members_count": 1}})


async def _send(client, gid, h, **body):
    return await client.post(f"{G}/{gid}/messages", json=body, headers=h)


# ============================================================ A. first-time user
async def test_A1_new_member_starts_on_mentions_and_sees_rules(client, db):
    await _switch(db, **ON)
    owner, _ = await make_user(db)
    gid = await _group(db, owner, join_mode="open")
    _, h = await make_user(db)
    r = await client.post(f"{G}/{gid}/join", headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["muted"] == "mentions"
    assert d["hello_needed"] is True and len(d["rules"]) == 3
    assert (await client.post(f"{G}/{gid}/hello", headers=h)).status_code == 200
    assert (await client.get(f"{G}/{gid}", headers=h)).json()["hello_needed"] is False


async def test_A2_switch_off_means_old_behaviour(client, db):
    await _switch(db, groups=True)
    owner, _ = await make_user(db)
    gid = await _group(db, owner, join_mode="open")
    _, h = await make_user(db)
    assert (await client.post(f"{G}/{gid}/join", headers=h)).json()["muted"] == "all"
    # live features are 404 with the switch off
    mid = (await _send(client, gid, h, text="hello all")).json()["id"]
    assert (await client.put(f"{G}/{gid}/messages/{mid}/react", json={"emoji": "\U0001F525"}, headers=h)).status_code == 404
    assert (await _send(client, gid, h, text="x", reply_to=mid)).status_code == 404
    assert (await client.get(f"{G}/{gid}/today", headers=h)).status_code == 404


async def test_A3_first_day_pace(client, db):
    await _switch(db, **ON)
    owner, _ = await make_user(db)
    gid = await _group(db, owner)
    me, h = await make_user(db)
    await _join(db, gid, me, hours_ago=1)
    for i in range(gp.FIRST_DAY_PER_HOUR):
        assert (await _send(client, gid, h, text=f"hi {i}")).status_code == 201
    r = await _send(client, gid, h, text="one more")
    assert r.status_code == 429 and "first day" in r.json()["detail"]


# ============================================================ B. Wano regular
async def test_B1_reactions_replies_and_today(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db, username="mama_kampala")
    gid = await _group(db, owner)
    me, h = await make_user(db)
    await _join(db, gid, me)
    mid = (await _send(client, gid, ho, text="Who's watching the match tonight?")).json()["id"]
    r = await client.put(f"{G}/{gid}/messages/{mid}/react", json={"emoji": "\U0001F525"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["reactions"] == {"counts": [{"emoji": "\U0001F525", "n": 1}], "mine": "\U0001F525"}
    # change mind, then take it back
    r = await client.put(f"{G}/{gid}/messages/{mid}/react", json={"emoji": "\U0001F602"}, headers=h)
    assert r.json()["reactions"]["counts"] == [{"emoji": "\U0001F602", "n": 1}]
    r = await client.put(f"{G}/{gid}/messages/{mid}/react", json={}, headers=h)
    assert "reactions" not in r.json() or r.json()["reactions"] is None
    rep = await _send(client, gid, h, text="Me! From Gulu", reply_to=mid)
    assert rep.status_code == 201 and rep.json()["reply"]["text"].startswith("Who's watching")
    t = (await client.get(f"{G}/{gid}/today", headers=ho)).json()
    assert t["new"] == 1 and t["first_unread"] == rep.json()["id"]


async def test_B2_polls(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    a, ha = await make_user(db)
    await _join(db, gid, a)
    r = await _send(client, gid, ho, poll={"question": "Best jollof?", "options": ["Ghana", "Nigeria", "Senegal"], "days": 1})
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    v = await client.put(f"{G}/{gid}/messages/{mid}/vote", json={"option": 2}, headers=ha)
    assert v.json()["poll"]["options"][2]["votes"] == 1 and v.json()["poll"]["mine"] == 2
    v = await client.put(f"{G}/{gid}/messages/{mid}/vote", json={"option": 0}, headers=ha)
    assert [o["votes"] for o in v.json()["poll"]["options"]] == [1, 0, 0]
    assert (await client.put(f"{G}/{gid}/messages/{mid}/vote", json={"option": 3}, headers=ha)).status_code == 422
    await db.group_messages.update_one({"_id": ObjectId(mid)}, {"$set": {"poll.closes_at": datetime.utcnow() - timedelta(seconds=1)}})
    assert (await client.put(f"{G}/{gid}/messages/{mid}/vote", json={"option": 1}, headers=ha)).status_code == 409
    d = (await client.get(f"{G}/mine", headers=ha)).json()["groups"][0]
    assert d["last"].startswith("\U0001F4CA Best jollof")


async def test_B3_pin_shows_on_first_page_only(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    m, hm = await make_user(db)
    await _join(db, gid, m)
    mid = (await _send(client, gid, ho, text="Read the rules first")).json()["id"]
    assert (await client.put(f"{G}/{gid}/pin", json={"message_id": mid}, headers=hm)).status_code == 403
    assert (await client.put(f"{G}/{gid}/pin", json={"message_id": mid}, headers=ho)).status_code == 200
    p = (await client.get(f"{G}/{gid}/messages", headers=hm)).json()
    assert p["pinned"]["id"] == mid
    await client.delete(f"{G}/{gid}/messages/{mid}", headers=ho)
    assert (await client.get(f"{G}/{gid}/messages", headers=hm)).json()["pinned"] is None


async def test_B4_slow_mode(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    m, hm = await make_user(db)
    await _join(db, gid, m)
    assert (await client.patch(f"{G}/{gid}", json={"slow_seconds": 45}, headers=ho)).status_code == 422
    assert (await client.patch(f"{G}/{gid}", json={"slow_seconds": 300}, headers=ho)).json()["slow_seconds"] == 300
    assert (await _send(client, gid, hm, text="first")).status_code == 201
    r = await _send(client, gid, hm, text="second")
    assert r.status_code == 429 and "Slow mode" in r.json()["detail"]
    assert (await _send(client, gid, ho, text="admins aren't slowed")).status_code == 201
    assert (await _send(client, gid, ho, text="still not")).status_code == 201


async def test_B5_bulk_approve_only_people_i_follow(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    ids = []
    for _ in range(4):
        u, hu = await make_user(db)
        ids.append(u)
        assert (await client.post(f"{G}/{gid}/join", headers=hu)).json()["pending"] is True
    await db.users.update_one({"_id": ObjectId(owner)}, {"$set": {"following": [ObjectId(ids[0]), ObjectId(ids[1])]}})
    r = (await client.post(f"{G}/{gid}/approve-all", json={"only_following": True}, headers=ho)).json()
    assert r == {"approved": 2, "waiting": 0}
    r = (await client.post(f"{G}/{gid}/approve-all", json={}, headers=ho)).json()
    assert r["approved"] == 2
    assert (await db.groups.find_one({"_id": gid}))["members_count"] == 5


# ============================================================ C. wants to prove Wano is a bad place
async def test_C1_report_gets_an_answer(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    c, hc = await make_user(db)
    await _join(db, gid, c)
    mid = (await _send(client, gid, ho, text="something rude")).json()["id"]
    assert (await client.post(f"{G}/{gid}/report", json={"message_id": mid, "reason": "harassment"}, headers=hc)).status_code == 200
    mine = (await client.get(f"{G}/reports/mine", headers=hc)).json()["reports"]
    assert mine[0]["answered"] is False
    admin, ha = await make_user(db, user_type="admin")
    rid = mine[0]["id"]
    r = await client.post(f"{G}/admin/reports/{rid}", json={"outcome": "removed"}, headers=ha)
    assert r.status_code == 200, r.text
    mine = (await client.get(f"{G}/reports/mine", headers=hc)).json()["reports"]
    assert mine[0]["answered"] and "removed" in mine[0]["answer"]
    msgs = (await client.get(f"{G}/{gid}/messages", headers=hc)).json()["messages"]
    assert msgs[-1]["deleted"] is True


async def test_C2_under_18_report(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    teen, ht = await make_user(db)
    a, ha = await make_user(db)
    b, hb = await make_user(db)
    for u in (teen, a, b):
        await _join(db, gid, u)
    # one member alone doesn't pause anyone
    assert (await client.post(f"{G}/{gid}/report", json={"user_id": teen, "reason": "under_18"}, headers=ha)).status_code == 200
    assert (await client.get(f"{G}/{gid}", headers=ht)).status_code == 200
    # a second person does
    await client.post(f"{G}/{gid}/report", json={"user_id": teen, "reason": "under_18"}, headers=hb)
    r = await client.get(f"{G}/{gid}", headers=ht)
    assert r.status_code == 403 and "checking" in r.json()["detail"]
    # staff look and keep them: back in
    admin, hadm = await make_user(db, user_type="admin")
    rep = await db.group_reports.find_one({"reason": "under_18", "user_id": ObjectId(a)})
    await client.post(f"{G}/admin/reports/{rep['_id']}", json={"outcome": "kept"}, headers=hadm)
    assert (await client.get(f"{G}/{gid}", headers=ht)).status_code == 200
    # both reporters got the answer
    assert all(r["answered"] for r in (await client.get(f"{G}/reports/mine", headers=hb)).json()["reports"])


# ============================================================ D. scammer / hacker
async def test_D1_strikes_follow_the_scammer_across_groups(client, db):
    await _switch(db, **ON)
    o1, _ = await make_user(db)
    o2, _ = await make_user(db)
    g1 = await _group(db, o1, name="Group one")
    g2 = await _group(db, o2, name="Group two")
    s, hs = await make_user(db)
    await _join(db, g1, s)
    await _join(db, g2, s)
    assert (await _send(client, g1, hs, text="send money to win big")).status_code == 201
    assert (await _send(client, g1, hs, text="mobile money investment plan")).status_code == 201
    assert (await _send(client, g2, hs, text="you have won, claim your prize")).status_code == 201
    r = await _send(client, g2, hs, text="hello again")
    assert r.status_code == 403
    r = await _send(client, g1, hs, text="hello again")
    assert r.status_code == 403
    assert await db.group_reports.find_one({"reason": "scam_shield_all"})


async def test_D2_hacker_cant_use_others_features(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    other = await _group(db, owner, name="Private one")
    x, hx = await make_user(db)
    await _join(db, gid, x)
    secret = (await _send(client, other, ho, text="admins only talk")).json()["id"]
    # react / vote / reply on a message from another group
    assert (await client.put(f"{G}/{gid}/messages/{secret}/react", json={"emoji": "\U0001F525"}, headers=hx)).status_code == 404
    assert (await _send(client, gid, hx, text="leak?", reply_to=secret)).status_code == 404
    assert (await client.put(f"{G}/{gid}/messages/{secret}/vote", json={"option": 0}, headers=hx)).status_code == 404
    # odd emoji, injection-shaped ids, pinning, approve-all, admin routes
    mid = (await _send(client, gid, ho, text="hi")).json()["id"]
    assert (await client.put(f"{G}/{gid}/messages/{mid}/react", json={"emoji": "<script>"}, headers=hx)).status_code == 422
    assert (await client.put(f"{G}/{gid}/messages/{{'$ne':1}}/react", json={"emoji": "\U0001F525"}, headers=hx)).status_code == 404
    assert (await client.put(f"{G}/{gid}/pin", json={"message_id": mid}, headers=hx)).status_code == 403
    assert (await client.post(f"{G}/{gid}/approve-all", json={}, headers=hx)).status_code == 403
    assert (await client.get(f"{G}/admin/countries", headers=hx)).status_code == 403
    assert (await client.post(f"{G}/admin/reports/{ObjectId()}", json={"outcome": "kept"}, headers=hx)).status_code == 403
    # a poll can't carry a scam or a link
    bad = await _send(client, gid, ho, poll={"question": "Send money for prize?", "options": ["yes", "no"]})
    assert bad.status_code == 422
    bad = await _send(client, gid, ho, poll={"question": "Which?", "options": ["http://x.co", "no"]})
    assert bad.status_code == 422
    bad = await _send(client, gid, ho, poll={"question": "Which?", "options": ["same", "Same"]})
    assert bad.status_code == 422


async def test_D3_cant_report_someone_into_a_pause_alone(client, db):
    """One troll making many reports, or reporting themselves, pauses nobody."""
    await _switch(db, **ON)
    owner, _ = await make_user(db)
    gid = await _group(db, owner)
    victim, hv = await make_user(db)
    troll, ht = await make_user(db)
    await _join(db, gid, victim)
    await _join(db, gid, troll)
    for _ in range(5):
        await client.post(f"{G}/{gid}/report", json={"user_id": victim, "reason": "under_18"}, headers=ht)
    assert (await client.get(f"{G}/{gid}", headers=hv)).status_code == 200
    assert (await client.post(f"{G}/{gid}/report", json={"user_id": troll, "reason": "under_18"}, headers=ht)).status_code == 422
    # a non-member can't report people in a group
    out, hout = await make_user(db)
    assert (await client.post(f"{G}/{gid}/report", json={"user_id": victim, "reason": "under_18"}, headers=hout)).status_code == 403


# ============================================================ E. everyday use
async def test_E1_mentions_and_replies_push(db, monkeypatch):
    await _switch(db, **ON)
    sent = []
    from app.services import growth_notifications as gn

    async def fake_send(token, body, data, title):
        sent.append((token, body))
    monkeypatch.setattr(gn, "_send_one", fake_send)
    monkeypatch.setattr(gn, "_tokens", lambda u: u.get("expo_push_tokens") or [])
    owner, _ = await make_user(db, username="owner1")
    gid = await _group(db, owner)
    a, _ = await make_user(db, username="amina", expo_push_tokens=["tokA"])
    b, _ = await make_user(db, username="bosco", expo_push_tokens=["tokB"])
    await _join(db, gid, a, notify="mentions")
    await _join(db, gid, b, notify="mentions")
    g = await db.groups.find_one({"_id": gid})
    mine = {"_id": ObjectId(), "group_id": gid, "sender_id": ObjectId(a), "text": "my post", "created_at": datetime.utcnow()}
    await db.group_messages.insert_one(mine)
    sender = await db.users.find_one({"_id": ObjectId(owner)})
    await gsvc._push(db, g, sender, {"text": "nice one", "reply_to_sender": ObjectId(a)})
    assert [t for t, _ in sent] == ["tokA"]
    sent.clear()
    await db.group_members.update_many({}, {"$unset": {"last_push": ""}})
    await gsvc._push(db, g, sender, {"text": "hey @bosco"})
    assert [t for t, _ in sent] == ["tokB"]


async def test_E2_deleted_account_leaves_no_words_behind(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    adm, ha = await make_user(db)
    await _join(db, gid, adm, role="admin")
    mid = (await _send(client, gid, ho, text="my phone is in my bio")).json()["id"]
    p = (await _send(client, gid, ho, poll={"question": "Tea or coffee?", "options": ["tea", "coffee"]})).json()["id"]
    await client.put(f"{G}/{gid}/messages/{mid}/react", json={"emoji": "\U0001F525"}, headers=ha)
    await client.put(f"{G}/{gid}/messages/{p}/vote", json={"option": 0}, headers=ho)
    out = await gp.forget_user(db, ObjectId(owner))
    assert out == {"messages": 2, "groups": 1}
    m = await db.group_messages.find_one({"_id": ObjectId(mid)})
    assert m["deleted"] and "text" not in m
    g = await db.groups.find_one({"_id": gid})
    assert g["owner_id"] == ObjectId(adm) and g["members_count"] == 1
    assert not await db.group_members.find_one({"user_id": ObjectId(owner)})
    # the admin's own reaction stays; the deleted person's vote went with the poll
    assert (await db.group_messages.find_one({"_id": ObjectId(mid)}))["reactions"] == {adm: "\U0001F525"}


async def test_E3_reply_to_a_deleted_message_shows_nothing_of_it(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    m, hm = await make_user(db)
    await _join(db, gid, m)
    mid = (await _send(client, gid, hm, text="secret thing")).json()["id"]
    await _send(client, gid, ho, text="replying", reply_to=mid)
    await client.delete(f"{G}/{gid}/messages/{mid}", headers=hm)
    msgs = (await client.get(f"{G}/{gid}/messages", headers=ho)).json()["messages"]
    assert msgs[-1]["reply"] == {**msgs[-1]["reply"], "deleted": True, "text": None}
    assert "secret" not in str(msgs)


# ============================================================ F. countries without a build
async def _official(db):
    uid, h = await make_user(db, username="WanoTeam", official=True)
    return uid


async def test_F1_admin_makes_a_country_group(client, db):
    await _switch(db, groups=True)
    await _official(db)
    for _ in range(3):
        await make_user(db, localization={"country": "zm"})
    admin, ha = await make_user(db, user_type="admin")
    d = (await client.get(f"{G}/admin/countries?minimum=3", headers=ha)).json()
    zm = [r for r in d["countries"] if r["cc"] == "ZM"][0]
    assert zm["people"] == 3 and zm["group"] is None and "fr" in d["templates"]
    t = gp.TEMPLATES["en"]
    body = {"cc": "zm", "name": t["name"].format(country="Zambia"), "about": t["about"].format(country="Zambia"),
            "welcome": t["welcome"].format(country="Zambia")}
    r = await client.post(f"{G}/admin/countries", json=body, headers=ha)
    assert r.status_code == 201, r.text
    assert r.json()["countries"] == ["ZM"]
    # twice is refused
    assert (await client.post(f"{G}/admin/countries", json=body, headers=ha)).status_code == 409
    # a Zambian sees it first under Near you, with the welcome pinned
    z, hz = await make_user(db, localization={"country": "ZM"})
    n = (await client.get(f"{G}/near", headers=hz)).json()["groups"]
    assert n[0]["name"] == "Zambia on Wano"
    await client.post(f"{G}/{n[0]['id']}/join", headers=hz)
    page = (await client.get(f"{G}/{n[0]['id']}/messages", headers=hz)).json()
    assert page["messages"][0]["text"].startswith("Welcome to Zambia")


async def test_F2_templates_pass_the_scam_shield(db):
    """Every language's welcome must not be flagged by Wano's own scam shield."""
    for lang, t in gp.TEMPLATES.items():
        for part in ("name", "about", "welcome"):
            assert gp.g_.scam_reason(t[part].format(country="Haïti")) is None, (lang, part)


async def test_F3_moving_a_country_and_old_starters(client, db):
    await _switch(db, groups=True)
    await _official(db)
    admin, ha = await make_user(db, user_type="admin")
    await client.post(f"{G}/admin/starters", headers=ha)
    serves = await gp.serving(db)
    assert serves["UG"]["name"] == "Uganda on Wano" and serves["AE"]["name"] == "Africans in the Gulf"
    gulf = serves["AE"]
    # SA moves from the Gulf group to nothing; the Gulf group keeps the rest
    left = [c for c in gulf["countries"] if c != "SA"]
    r = await client.put(f"{G}/admin/countries/{gulf['_id']}", json={"countries": left}, headers=ha)
    assert r.status_code == 200
    assert "SA" not in await gp.serving(db)
    # a country can't be served by two groups
    ug = serves["UG"]
    assert (await client.put(f"{G}/admin/countries/{ug['_id']}", json={"countries": ["UG", "AE"]}, headers=ha)).status_code == 409
    assert (await client.put(f"{G}/admin/countries/{ug['_id']}", json={"countries": ["Uganda"]}, headers=ha)).status_code == 422


async def test_F4_old_starters_without_countries_still_work(client, db):
    """Groups made before countries existed (the live 12) keep serving by name."""
    await _switch(db, groups=True)
    await _official(db)
    admin, ha = await make_user(db, user_type="admin")
    await client.post(f"{G}/admin/starters", headers=ha)
    await db.groups.update_many({}, {"$unset": {"countries": ""}})
    assert (await gp.serving(db))["KE"]["name"] == "Kenya on Wano"
    k, hk = await make_user(db, localization={"country": "ke"})
    assert (await client.get(f"{G}/near", headers=hk)).json()["groups"][0]["name"] == "Kenya on Wano"


# ============================================================ round 2: the same people, pushing harder
async def test_R2A_rules_can_warn_about_money(client, db):
    """First-timer's admin writes the obvious rule. It must not be refused."""
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    r = await client.patch(f"{G}/{gid}", json={"rules": ["Never send money to anyone here", "Be kind"]}, headers=ho)
    assert r.status_code == 200, r.text
    assert r.json()["rules"] == ["Never send money to anyone here", "Be kind"]
    # but a rule can't carry a number or a link
    assert (await client.patch(f"{G}/{gid}", json={"rules": ["Call 0772 123 456 to join"]}, headers=ho)).status_code == 422
    assert (await client.patch(f"{G}/{gid}", json={"rules": ["see wano.example.com/x"]}, headers=ho)).status_code == 422
    assert (await client.patch(f"{G}/{gid}", json={"rules": ["a", "b", "c", "d"]}, headers=ho)).status_code == 422


async def test_R2B_old_app_sees_a_poll_as_text(client, db):
    """A regular still on 2.3.76 in a group where someone posts a poll."""
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    r = await _send(client, gid, ho, poll={"question": "Best jollof?", "options": ["Ghana", "Nigeria"]})
    assert r.json()["text"].startswith("\U0001F4CA Best jollof?")


async def test_R2C_a_group_owner_cant_pause_people_alone(client, db):
    """Someone who wants to prove Wano is unfair: they make a group, add people,
    and report them all as under 18 to lock them out of every group."""
    await _switch(db, **ON)
    bad, hb = await make_user(db)
    gid = await _group(db, bad)
    v, hv = await make_user(db)
    await _join(db, gid, v)
    await client.post(f"{G}/{gid}/report", json={"user_id": v, "reason": "under_18"}, headers=hb)
    assert (await client.get(f"{G}/{gid}", headers=hv)).status_code == 200


async def test_R2C2_every_reporter_hears_back(client, db, monkeypatch):
    await _switch(db, **ON)
    told = []

    async def fake_tell(db_, uids, text):
        told.extend(uids)
    monkeypatch.setattr(gp, "_tell", fake_tell)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    rs = []
    for _ in range(2):
        u, hu = await make_user(db)
        await _join(db, gid, u)
        rs.append((u, hu))
    mid = (await _send(client, gid, ho, text="rude")).json()["id"]
    for u, hu in rs:
        await client.post(f"{G}/{gid}/report", json={"message_id": mid, "reason": "harassment"}, headers=hu)
    admin, ha = await make_user(db, user_type="admin")
    rid = (await db.group_reports.find_one({}))["_id"]
    await client.post(f"{G}/admin/reports/{rid}", json={"outcome": "kept"}, headers=ha)
    assert sorted(map(str, told)) == sorted(u for u, _ in rs)


async def test_R2C3_kept_means_shown_again(client, db):
    """Three people gang-report a harmless message (it hides); Wano keeps it: it comes back."""
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    mid = (await _send(client, gid, ho, text="Arsenal will win the league")).json()["id"]
    for _ in range(gsvc.REPORTS_TO_HIDE):
        u, hu = await make_user(db)
        await _join(db, gid, u)
        await client.post(f"{G}/{gid}/report", json={"message_id": mid, "reason": "hate"}, headers=hu)
    assert (await db.group_messages.find_one({"_id": ObjectId(mid)}))["hidden"] is True
    admin, ha = await make_user(db, user_type="admin")
    rid = (await db.group_reports.find_one({}))["_id"]
    await client.post(f"{G}/admin/reports/{rid}", json={"outcome": "kept"}, headers=ha)
    assert not (await db.group_messages.find_one({"_id": ObjectId(mid)})).get("hidden")


async def test_R2D_muted_scammer_cant_slip_in_through_a_new_group(client, db):
    await _switch(db, **ON)
    o, _ = await make_user(db)
    g1 = await _group(db, o, name="One")
    g2 = await _group(db, o, name="Two", join_mode="open")
    s, hs = await make_user(db)
    await _join(db, g1, s)
    for t in ("send money now", "mobile money investment plan", "you have won a prize"):
        await _send(client, g1, hs, text=t)
    await client.post(f"{G}/{g2}/join", headers=hs)
    assert (await _send(client, g2, hs, text="hello")).status_code == 403
    # a poll from a muted scammer is refused too, and reactions can't be used to spam
    assert (await _send(client, g1, hs, poll={"question": "Hi?", "options": ["a", "b"]})).status_code == 403


async def test_R2D2_reaction_spam_is_one_per_person(client, db):
    await _switch(db, **ON)
    o, ho = await make_user(db)
    gid = await _group(db, o)
    x, hx = await make_user(db)
    await _join(db, gid, x)
    mid = (await _send(client, gid, ho, text="hi")).json()["id"]
    for e in gp.EMOJI * 3:
        await client.put(f"{G}/{gid}/messages/{mid}/react", json={"emoji": e}, headers=hx)
    r = (await client.get(f"{G}/{gid}/messages", headers=ho)).json()["messages"][-1]
    assert sum(c["n"] for c in r["reactions"]["counts"]) == 1


async def test_R2E_today_ignores_blocked_and_scam(client, db):
    await _switch(db, **ON)
    o, ho = await make_user(db)
    gid = await _group(db, o)
    me, hme = await make_user(db)
    b, hb = await make_user(db)
    await _join(db, gid, me, hours_ago=2)
    await _join(db, gid, b)
    await db.users.update_one({"_id": ObjectId(me)}, {"$set": {"blocked_users": [ObjectId(b)]}})
    bid = (await _send(client, gid, hb, text="blocked person's post")).json()["id"]
    await client.put(f"{G}/{gid}/messages/{bid}/react", json={"emoji": "\U0001F525"}, headers=ho)
    t = (await client.get(f"{G}/{gid}/today", headers=hme)).json()
    assert all(x["id"] != bid for x in t["top"])


async def test_R2F_country_welcome_isnt_flagged_for_readers(client, db):
    """The welcome Wano posts in a new country group must not show the red scam warning."""
    await _switch(db, groups=True)
    await _official(db)
    admin, ha = await make_user(db, user_type="admin")
    t = gp.TEMPLATES["fr"]
    r = await client.post(f"{G}/admin/countries", json={"cc": "BJ", "name": t["name"].format(country="Bénin"),
                          "about": t["about"].format(country="Bénin"), "welcome": t["welcome"].format(country="Bénin")},
                          headers=ha)
    assert r.status_code == 201, r.text
    u, hu = await make_user(db, localization={"country": "BJ"})
    await client.post(f"{G}/{r.json()['id']}/join", headers=hu)
    m = (await client.get(f"{G}/{r.json()['id']}/messages", headers=hu)).json()["messages"][0]
    assert m["scam"] is None and m["sender"]["username"] == "WanoTeam"


async def test_R2F2_hidden_country_group_isnt_offered(client, db):
    await _switch(db, groups=True)
    await _official(db)
    admin, ha = await make_user(db, user_type="admin")
    await client.post(f"{G}/admin/starters", headers=ha)
    ug = (await gp.serving(db))["UG"]
    await client.post(f"{G}/admin/{ug['_id']}", json={"action": "hide"}, headers=ha)
    u, hu = await make_user(db, localization={"country": "UG"})
    names = [g["name"] for g in (await client.get(f"{G}/near", headers=hu)).json()["groups"]]
    assert "Uganda on Wano" not in names


# ============================================================ round 3: all five again, end to end
async def test_R3A_first_timer_whole_path(client, db):
    """Joins Zambia's group from Near you, reads the Hello card, says hi, reacts, votes, leaves."""
    await _switch(db, **ON)
    await _official(db)
    admin, ha = await make_user(db, user_type="admin")
    t = gp.TEMPLATES["en"]
    gid = (await client.post(f"{G}/admin/countries", json={"cc": "ZM", "name": "Zambia on Wano",
           "about": t["about"].format(country="Zambia"), "welcome": t["welcome"].format(country="Zambia")}, headers=ha)).json()["id"]
    me, h = await make_user(db, localization={"country": "zm"})
    near = (await client.get(f"{G}/near", headers=h)).json()["groups"]
    assert near[0]["id"] == gid and near[0]["photo"] is None
    j = (await client.post(f"{G}/{gid}/join", headers=h)).json()
    assert j["role"] == "member" and j["muted"] == "mentions" and j["hello_needed"]
    page = (await client.get(f"{G}/{gid}/messages", headers=h)).json()
    assert page["pinned"]["text"].startswith("Welcome to Zambia")
    await client.post(f"{G}/{gid}/hello", headers=h)
    assert (await _send(client, gid, h, text="Hello from Lusaka!")).status_code == 201
    pin = page["pinned"]["id"]
    assert (await client.put(f"{G}/{gid}/messages/{pin}/react", json={"emoji": "\U0001F64F"}, headers=h)).status_code == 200
    assert (await client.post(f"{G}/{gid}/leave", headers=h)).status_code == 200
    # gone means gone: no reacting, voting or reading after leaving
    assert (await client.put(f"{G}/{gid}/messages/{pin}/react", json={"emoji": "\U0001F525"}, headers=h)).status_code == 403
    assert (await client.get(f"{G}/{gid}/today", headers=h)).status_code == 403
    assert (await client.get(f"{G}/{gid}/messages", headers=h)).status_code == 403


async def test_R3B_regular_owner_leaves_pin_and_slow_mode_stay(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner, slow_seconds=30)
    adm, ha = await make_user(db)
    await _join(db, gid, adm, role="admin")
    mid = (await _send(client, gid, ho, text="pinned rules")).json()["id"]
    await client.put(f"{G}/{gid}/pin", json={"message_id": mid}, headers=ho)
    await client.post(f"{G}/{gid}/leave", headers=ho)
    g = await db.groups.find_one({"_id": gid})
    assert g["owner_id"] == ObjectId(adm) and g["slow_seconds"] == 30
    assert (await client.get(f"{G}/{gid}/messages", headers=ha)).json()["pinned"]["id"] == mid
    # the new owner can unpin
    assert (await client.put(f"{G}/{gid}/pin", json={}, headers=ha)).status_code == 200


async def test_R3B2_approve_all_stops_at_full(client, db, monkeypatch):
    await _switch(db, **ON)
    monkeypatch.setattr(gsvc, "MAX_MEMBERS", 3)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    for _ in range(4):
        _, hu = await make_user(db)
        await client.post(f"{G}/{gid}/join", headers=hu)
    r = (await client.post(f"{G}/{gid}/approve-all", json={}, headers=ho)).json()
    assert r == {"approved": 2, "waiting": 2}
    assert (await db.groups.find_one({"_id": gid}))["members_count"] == 3


async def test_R3C_complainer_banned_member_cant_report_or_react(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    x, hx = await make_user(db)
    await _join(db, gid, x)
    mid = (await _send(client, gid, ho, text="hi")).json()["id"]
    await client.post(f"{G}/{gid}/members/{x}", json={"action": "ban"}, headers=ho)
    assert (await client.put(f"{G}/{gid}/messages/{mid}/react", json={"emoji": "\U0001F525"}, headers=hx)).status_code == 403
    assert (await client.post(f"{G}/{gid}/report", json={"user_id": owner, "reason": "under_18"}, headers=hx)).status_code == 403
    # answering an unknown or bad report id is clean
    admin, ha = await make_user(db, user_type="admin")
    assert (await client.post(f"{G}/admin/reports/{ObjectId()}", json={"outcome": "kept"}, headers=ha)).status_code == 404
    assert (await client.post(f"{G}/admin/reports/nope", json={"outcome": "kept"}, headers=ha)).status_code == 404
    assert (await client.post(f"{G}/admin/reports/{ObjectId()}", json={"outcome": "maybe"}, headers=ha)).status_code == 422


async def test_R3D_hacker_payloads(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    # operator injection in the body, oversized polls, unknown fields
    assert (await _send(client, gid, ho, text="x", reply_to={"$ne": None})).status_code == 422
    assert (await _send(client, gid, ho, poll={"question": "q?", "options": ["a"] * 9})).status_code == 422
    assert (await _send(client, gid, ho, poll={"question": "q?", "options": ["a", "b"], "days": 30})).status_code == 422
    assert (await _send(client, gid, ho, poll={"question": "q?", "options": ["a", "b"], "votes": {"x": 0}})).status_code == 422
    assert (await client.patch(f"{G}/{gid}", json={"slow_seconds": -1}, headers=ho)).status_code == 422
    assert (await client.patch(f"{G}/{gid}", json={"rules": "be kind"}, headers=ho)).status_code == 422
    # admin-only country endpoints refuse members, and bad country codes are refused
    admin, ha = await make_user(db, user_type="admin")
    await _official(db)
    for cc in ("Z", "ZMB", "1!"):
        r = await client.post(f"{G}/admin/countries", json={"cc": cc, "name": "Test group", "about": "about this group",
                                                             "welcome": "welcome everyone here"}, headers=ha)
        assert r.status_code == 422, cc
    r = await client.post(f"{G}/admin/countries", json={"cc": "ZM", "name": "Zambia on Wano", "about": "about this group",
                                                         "welcome": "welcome everyone here", "photo": "https://evil.example/x.jpg"}, headers=ha)
    assert r.status_code == 422
    r = await client.post(f"{G}/admin/countries", json={"cc": "ZM", "name": "Zambia on Wano", "about": "about this group",
                                                         "welcome": "send money to 0772123456 to join"}, headers=ha)
    assert r.status_code == 422


async def test_R3D2_paused_teen_report_from_staff_pauses_at_once(client, db):
    await _switch(db, **ON)
    owner, _ = await make_user(db)
    gid = await _group(db, owner)
    t, ht = await make_user(db)
    s, hs = await make_user(db, user_type="admin", staff_role="moderator")
    await _join(db, gid, t)
    await _join(db, gid, s)
    await client.post(f"{G}/{gid}/report", json={"user_id": t, "reason": "under_18"}, headers=hs)
    assert (await client.get(f"{G}/mine", headers=ht)).status_code == 403


async def test_R3E_everyday_counts_stay_right_after_churn(client, db):
    """Joins, leaves, bans and an account deletion: members_count must match the real list."""
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner, join_mode="open")
    people = []
    for _ in range(6):
        u, hu = await make_user(db)
        await client.post(f"{G}/{gid}/join", headers=hu)
        people.append((u, hu))
    await client.post(f"{G}/{gid}/leave", headers=people[0][1])
    await client.post(f"{G}/{gid}/members/{people[1][0]}", json={"action": "ban"}, headers=ho)
    await client.post(f"{G}/{gid}/members/{people[2][0]}", json={"action": "remove"}, headers=ho)
    await gp.forget_user(db, ObjectId(people[3][0]))
    await gp.forget_user(db, ObjectId(people[3][0]))  # twice is harmless
    real = await db.group_members.count_documents({"group_id": gid, "state": "member"})
    assert (await db.groups.find_one({"_id": gid}))["members_count"] == real == 3


async def test_R3E2_today_with_nothing_new_shows_the_last_day(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner)
    m, hm = await make_user(db)
    await _join(db, gid, m)
    mid = (await _send(client, gid, ho, text="good morning")).json()["id"]
    await client.put(f"{G}/{gid}/messages/{mid}/react", json={"emoji": "\U0001F525"}, headers=hm)
    await client.get(f"{G}/{gid}/messages", headers=hm)  # caught up
    t = (await client.get(f"{G}/{gid}/today", headers=hm)).json()
    assert t["new"] == 0 and t["first_unread"] is None and t["top"][0]["id"] == mid
