"""Community groups (app/services/groups.py). Attacks written first: switch off,
minors and no-birthday accounts everywhere, the 256 cap under a join race,
scam shield (money asks, numbers, new members' links), strike mute, admin
powers (members can't, admins can't touch the owner), bans that stick, invite
links that stop, blocked people, reports that hide, the WhatsApp page leaking
messages or members, posts from minors or hidden posts shared in."""

import asyncio
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
G = "/api/v1/groups"
KUMI = "o4534154091"


async def _on(db):
    await db.config.insert_one({"features": {"groups": True}})


async def _make(client, h, **kw):
    kw.setdefault("join_mode", "open")   # most tests here are about other things; approval is tested in g12-g15
    r = await client.post(G, json={"name": "Teso people everywhere", "about": "Atunyo! Home and abroad.",
                                   "topic": "home_abroad", "place_id": KUMI, **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def _join(client, h, gid):
    return await client.post(f"{G}/{gid}/join", headers=h)


async def _old_member(db, gid, uid):
    await db.group_members.update_one({"_id": f"{gid}:{uid}"},
                                      {"$set": {"joined_at": datetime.utcnow() - timedelta(days=3)}})


async def _say(client, h, gid, text, **kw):
    return await client.post(f"{G}/{gid}/messages", json={"text": text, **kw}, headers=h)


async def test_g1_off_404(client, db):
    _, h = await make_user(db)
    assert (await client.post(G, json={"name": "abc"}, headers=h)).status_code == 404
    assert (await client.get(f"/g/abcdefghjk")).status_code in (200, 404, 410)
    assert (await client.get("/api/v1/config/features")).json()["groups"] is False


async def test_g2_adults_only_everywhere(client, db):
    await _on(db)
    _, oh = await make_user(db)
    g = await _make(client, oh)
    _, teen = await make_user(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 17))
    _, nob = await make_user(db, date_of_birth=None)
    for h in (teen, nob):
        assert (await client.post(G, json={"name": "My group"}, headers=h)).status_code == 403
        assert (await _join(client, h, g["id"])).status_code == 403
        assert (await client.get(G, headers=h)).status_code == 403
        assert (await client.get(f"{G}/{g['id']}/messages", headers=h)).status_code == 403
        assert (await client.post(f"{G}/join", json={"code": g["invite_link"].split("/")[-1]}, headers=h)).status_code == 403


async def test_g3_cap_256_under_race(client, db, monkeypatch):
    await _on(db)
    from app.services import groups
    monkeypatch.setattr(groups, "MAX_MEMBERS", 5)
    _, oh = await make_user(db)
    g = await _make(client, oh)
    hs = [(await make_user(db))[1] for _ in range(10)]
    codes = await asyncio.gather(*[_join(client, h, g["id"]) for h in hs])
    assert sum(1 for r in codes if r.status_code == 200) == 4
    assert all(r.status_code in (200, 409) for r in codes)
    doc = await db.groups.find_one({"_id": ObjectId(g["id"])})
    assert doc["members_count"] == 5 == await db.group_members.count_documents({"group_id": doc["_id"], "state": "member"})


async def test_g4_scam_shield(client, db):
    await _on(db)
    owner, oh = await make_user(db)
    g = await _make(client, oh)
    m, mh = await make_user(db)
    await _join(client, mh, g["id"])
    # brand-new members: no links or numbers at all
    assert (await _say(client, mh, g["id"], "join www.quickcash.biz now")).status_code == 403
    assert (await _say(client, mh, g["id"], "call me 0772 123 456")).status_code == 403
    await _old_member(db, g["id"], m)
    r = await _say(client, mh, g["id"], "Send me money on mobile money and I'll double your money")
    assert r.status_code == 201 and r.json()["scam"] is None          # the sender doesn't see their own warning
    seen = (await client.get(f"{G}/{g['id']}/messages", headers=oh)).json()["messages"]
    assert seen[-1]["scam"]["reason"] == "money"
    for t in ("You have won a prize, claim your prize", "Quick loan approved, pay a processing fee"):
        await _say(client, mh, g["id"], t)
    assert (await _say(client, mh, g["id"], "hello")).status_code == 403                   # muted after 3 strikes
    assert await db.group_reports.count_documents({"auto": True, "reason": "scam_shield"}) == 1
    ok = await _say(client, oh, g["id"], "Meet-up in Soroti on Saturday at 4pm")
    assert ok.status_code == 201 and ok.json()["scam"] is None


async def test_g5_admin_powers(client, db):
    await _on(db)
    owner, oh = await make_user(db)
    g = await _make(client, oh)
    a, ah = await make_user(db)
    b, bh = await make_user(db)
    for h in (ah, bh):
        await _join(client, h, g["id"])
    assert (await client.post(f"{G}/{g['id']}/members/{a}", json={"action": "remove"}, headers=bh)).status_code == 403
    assert (await client.post(f"{G}/{g['id']}/members/{a}", json={"action": "admin"}, headers=oh)).status_code == 200
    assert (await client.post(f"{G}/{g['id']}/members/{owner}", json={"action": "ban"}, headers=ah)).status_code == 403
    assert (await client.post(f"{G}/{g['id']}/members/{b}", json={"action": "ban"}, headers=ah)).status_code == 200
    assert (await _join(client, bh, g["id"])).status_code == 404                       # bans stick
    assert (await client.post(f"{G}/join", json={"code": g["invite_link"].split("/")[-1]}, headers=bh)).status_code == 404
    await client.patch(f"{G}/{g['id']}", json={"admins_only_post": True}, headers=ah)
    c, ch = await make_user(db)
    await _join(client, ch, g["id"])
    assert (await _say(client, ch, g["id"], "hi")).status_code == 403
    assert (await _say(client, ah, g["id"], "Announcement")).status_code == 201
    assert (await client.patch(f"{G}/{g['id']}", json={"name": "Hijacked"}, headers=ch)).status_code == 403


async def test_g6_invite_link_stops_and_approve_mode(client, db):
    await _on(db)
    _, oh = await make_user(db)
    g = await _make(client, oh, join_mode="approve")
    code = g["invite_link"].split("/")[-1]
    u, uh = await make_user(db)
    r = (await _join(client, uh, g["id"])).json()
    assert r["pending"] is True and r["role"] is None
    assert (await client.get(f"{G}/{g['id']}/messages", headers=uh)).status_code == 403
    pend = (await client.get(f"{G}/{g['id']}/members", params={"state": "pending"}, headers=oh)).json()["members"]
    assert [p["id"] for p in pend] == [u]
    await client.post(f"{G}/{g['id']}/members/{u}", json={"action": "approve"}, headers=oh)
    assert (await client.get(f"{G}/{g['id']}/messages", headers=uh)).status_code == 200
    new = (await client.patch(f"{G}/{g['id']}", json={"new_invite": True}, headers=oh)).json()["invite_link"]
    _, vh = await make_user(db)
    assert (await client.post(f"{G}/join", json={"code": code}, headers=vh)).status_code == 404
    assert (await client.post(f"{G}/join", json={"code": new.split('/')[-1]}, headers=vh)).status_code == 200
    await client.patch(f"{G}/{g['id']}", json={"invite_on": False}, headers=oh)
    assert (await client.get(f"/g/{new.split('/')[-1]}")).status_code in (404, 410, 200)
    assert "Teso" not in (await client.get(f"/g/{new.split('/')[-1]}")).text


async def test_g7_reports_hide_and_blocks(client, db):
    await _on(db)
    owner, oh = await make_user(db)
    g = await _make(client, oh)
    bad, badh = await make_user(db)
    await _join(client, badh, g["id"])
    mid = (await _say(client, badh, g["id"], "you are all stupid")).json()["id"]
    hs = []
    for _ in range(3):
        uid, h = await make_user(db)
        await _join(client, h, g["id"])
        hs.append((uid, h))
    for _, h in hs:
        await client.post(f"{G}/{g['id']}/report", json={"message_id": mid, "reason": "harassment"}, headers=h)
    await client.post(f"{G}/{g['id']}/report", json={"message_id": mid, "reason": "harassment"}, headers=hs[0][1])
    msgs = (await client.get(f"{G}/{g['id']}/messages", headers=oh)).json()["messages"]
    assert msgs[-1]["deleted"] is True and msgs[-1]["text"] is None
    assert await db.group_reports.count_documents({"message_id": ObjectId(mid)}) == 3
    # someone who blocked the sender doesn't see their messages
    me, meh = hs[1]
    await db.users.update_one({"_id": ObjectId(me)}, {"$addToSet": {"blocked_users": ObjectId(bad)}})
    await _say(client, badh, g["id"], "another one")
    texts = [m["text"] for m in (await client.get(f"{G}/{g['id']}/messages", headers=meh)).json()["messages"]]
    assert "another one" not in texts


async def test_g8_whatsapp_page_shows_no_messages_or_members(client, db):
    await _on(db)
    _, oh = await make_user(db, display_name="Grace Admin")
    g = await _make(client, oh)
    m, mh = await make_user(db, display_name="Secret Member")
    await _join(client, mh, g["id"])
    await _old_member(db, g["id"], m)
    await _say(client, mh, g["id"], "private chat text here")
    adult_post = await make_video(db, m, urls={"thumbnail": "https://cdn.example.com/t.jpg"}, title="Kumi market at dawn")
    teen, _ = await make_user(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 15))
    teen_post = await make_video(db, teen, title="Teen post")
    await client.post(f"{G}/{g['id']}/messages", json={"post_id": adult_post}, headers=mh)
    assert (await client.post(f"{G}/{g['id']}/messages", json={"post_id": teen_post}, headers=mh)).status_code == 404
    hidden = await make_video(db, m, moderation={"state": "held"})
    assert (await client.post(f"{G}/{g['id']}/messages", json={"post_id": hidden}, headers=mh)).status_code == 404
    page = await client.get("/g/" + g["invite_link"].split("/")[-1], headers={"user-agent": "Mozilla/5.0 (Linux; Android 14)"})
    assert page.status_code == 200
    t = page.text
    assert "Teso people everywhere" in t and "Grace Admin" in t and "Kumi market at dawn" in t
    assert "private chat text" not in t and "Secret Member" not in t and "Teen post" not in t and "<script" not in t
    d = (await client.get(G, params={"q": "teso"}, headers=oh)).json()["groups"]
    assert d[0]["posts_today"] == 1 and d[0]["cover"]["video_id"] == adult_post


async def test_g9_owner_leaves_hands_over(client, db):
    await _on(db)
    owner, oh = await make_user(db)
    g = await _make(client, oh)
    a, ah = await make_user(db)
    await _join(client, ah, g["id"])
    await client.post(f"{G}/{g['id']}/leave", headers=oh)
    doc = await db.groups.find_one({"_id": ObjectId(g["id"])})
    assert doc["owner_id"] == ObjectId(a) and doc["members_count"] == 1
    assert (await client.get(f"{G}/{g['id']}", headers=ah)).json()["role"] == "owner"


async def test_g10_names_checked_limits_and_staff_verify(client, db):
    await _on(db)
    _, h = await make_user(db)
    for bad in ("ab", "Send me money group", "www.scam.com group", "Nudes club"):
        r = await client.post(G, json={"name": bad}, headers=h)
        assert r.status_code == 422, bad
    for i in range(3):
        await _make(client, h, place_id=None)
    assert (await client.post(G, json={"name": "Fourth one"}, headers=h)).status_code == 429
    _, adm = await make_user(db, user_type="admin")
    gid = (await client.get(f"{G}/mine", headers=h)).json()["groups"][0]["id"]
    assert (await client.post(f"{G}/admin/{gid}", json={"action": "verify"}, headers=h)).status_code == 403
    assert (await client.post(f"{G}/admin/{gid}", json={"action": "verify"}, headers=adm)).status_code == 200
    assert (await client.get(f"{G}/{gid}", headers=h)).json()["verified"] is True


async def test_g11_unread_and_push_gap(client, db, monkeypatch):
    await _on(db)
    sent = []

    async def fake(token, body, data, title):
        sent.append(body)
    from app.services import growth_notifications as gn
    monkeypatch.setattr(gn, "_send_one", fake)
    _, oh = await make_user(db)
    g = await _make(client, oh)
    _, mh = await make_user(db, expo_push_tokens=["ExponentPushToken[m]"])
    await _join(client, mh, g["id"])
    for i in range(3):
        await _say(client, oh, g["id"], f"news {i}")
    await asyncio.sleep(0.2)
    assert len(sent) == 1                                   # one push per 5 minutes per person
    mine = (await client.get(f"{G}/mine", headers=mh)).json()["groups"][0]
    assert mine["unread"] == 3
    await client.get(f"{G}/{g['id']}/messages", headers=mh)
    assert (await client.get(f"{G}/mine", headers=mh)).json()["groups"][0]["unread"] == 0
    await client.put(f"{G}/{g['id']}/notify", json={"level": "none"}, headers=mh)


async def test_g12_approval_is_the_default_and_covers_the_link(client, db):
    await _on(db)
    _, oh = await make_user(db)
    r = await client.post(G, json={"name": "Lango in London", "topic": "home_abroad"}, headers=oh)
    g = r.json()
    assert g["join_mode"] == "approve" and g["link_direct"] is False
    code = g["invite_link"].split("/")[-1]
    u, uh = await make_user(db)
    r = await client.post(f"{G}/join", json={"code": code}, headers=uh)
    assert r.status_code == 200 and r.json()["pending"] is True and r.json()["role"] is None
    assert (await client.get(f"{G}/{g['id']}/messages", headers=uh)).status_code == 403
    pend = (await client.get(f"{G}/{g['id']}/members", params={"state": "pending"}, headers=oh)).json()["members"]
    assert pend[0]["id"] == u and pend[0]["posts"] == 0 and pend[0]["on_wano_since"]
    # the group's admins can let the link join directly
    await client.patch(f"{G}/{g['id']}", json={"link_direct": True}, headers=oh)
    _, vh = await make_user(db)
    assert (await client.post(f"{G}/join", json={"code": code}, headers=vh)).json()["role"] == "member"
    # ...but searching the directory and tapping Join still asks
    _, wh = await make_user(db)
    assert (await _join(client, wh, g["id"])).json()["pending"] is True


async def test_g13_requests_expire_after_7_days(client, db):
    await _on(db)
    _, oh = await make_user(db)
    g = await _make(client, oh, join_mode="approve")
    u, uh = await make_user(db)
    await _join(client, uh, g["id"])
    await db.group_members.update_one({"_id": f"{g['id']}:{u}"},
                                      {"$set": {"asked_at": datetime.utcnow() - timedelta(days=8)}})
    pend = (await client.get(f"{G}/{g['id']}/members", params={"state": "pending"}, headers=oh)).json()["members"]
    assert pend == []
    assert (await client.post(f"{G}/{g['id']}/members/{u}", json={"action": "approve"}, headers=oh)).status_code == 410
    assert (await _join(client, uh, g["id"])).json()["pending"] is True          # they can ask again


async def test_g14_adding_people_directly_only_if_they_allow_it(client, db):
    await _on(db)
    owner, oh = await make_user(db)
    g = await _make(client, oh)
    fan, fh = await make_user(db, following=[ObjectId(owner)])
    stranger, sh = await make_user(db)
    teen, _ = await make_user(db, following=[ObjectId(owner)], date_of_birth=datetime.utcnow() - timedelta(days=365 * 15))
    member, mh = await make_user(db)
    await _join(client, mh, g["id"])
    add = lambda h, uid: client.post(f"{G}/{g['id']}/add", json={"user_id": uid}, headers=h)
    assert (await add(oh, stranger)).status_code == 403                 # doesn't follow the admin
    assert (await add(oh, teen)).status_code == 404                     # never a teen
    assert (await add(mh, fan)).status_code == 403                      # members can't add
    assert (await add(oh, fan)).status_code == 200
    r = await client.get(f"{G}/{g['id']}/messages", headers=fh)
    assert r.status_code == 200
    # "nobody" means nobody; "anyone" lets an admin add them without following
    assert (await client.put(f"{G}/settings", json={"who_can_add": "anyone"}, headers=sh)).json()["who_can_add"] == "anyone"
    assert (await add(oh, stranger)).status_code == 200
    _, nh = await make_user(db, following=[ObjectId(owner)])
    nid = (await client.get(f"{G}/settings", headers=nh)).json()
    assert nid["who_can_add"] == "following"
    nobody, nobh = await make_user(db, following=[ObjectId(owner)], groups_add="nobody")
    assert (await add(oh, nobody)).status_code == 403
    assert (await client.put(f"{G}/settings", json={"who_can_add": "everyone"}, headers=nobh)).status_code == 422


async def test_g15_teen_wording_never_says_18(client, db):
    await _on(db)
    _, teen = await make_user(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 15))
    _, nob = await make_user(db, date_of_birth=None)
    t = (await client.post(G, json={"name": "My group"}, headers=teen)).json()["detail"]
    n = (await client.post(G, json={"name": "My group"}, headers=nob)).json()["detail"]
    assert t == "To keep teens safe, Groups isn't available on teen accounts."
    assert n == "Add your birthday in Settings to use Groups."
    for d in (t, n):
        assert "18" not in d and "adult" not in d.lower()


async def test_g16_starter_groups_admin_only_while_switch_off_and_once(client, db):
    team, th = await make_user(db, user_type="admin", official=True)
    _, uh = await make_user(db)
    assert (await client.post(f"{G}/admin/starters", headers=uh)).status_code == 403
    r = await client.post(f"{G}/admin/starters", headers=th)          # groups switch is OFF
    assert r.status_code == 200, r.text
    assert len(r.json()["made"]) == 12 and r.json()["already"] == []
    again = (await client.post(f"{G}/admin/starters", headers=th)).json()
    assert again["made"] == [] and len(again["already"]) == 12
    rows = (await client.get(f"{G}/admin/list", headers=th)).json()["groups"]
    assert len(rows) == 12 and all(g["starter"] and g["verified"] and g["listed"] for g in rows)
    assert (await client.get(f"{G}/admin/list", headers=uh)).status_code == 403
    # owned by the official account, and nobody can reach them while the switch is off
    g = await db.groups.find_one({"name": "Uganda on Wano"})
    assert g["owner_id"] == ObjectId(team)
    assert (await client.get(G, headers=uh)).status_code == 404
    # with the switch on, an adult can join a starter group straight away
    await _on(db)
    r = await _join(client, uh, str(g["_id"]))
    assert r.status_code == 200 and r.json()["role"] == "member"


async def test_g17_no_official_account_no_starters(client, db):
    _, ah = await make_user(db, user_type="admin")
    assert (await client.post(f"{G}/admin/starters", headers=ah)).status_code == 409
