"""2.3.76 server parts, each behind a switch that starts off:
groups_staff (staff try groups while groups is off), groups near you and the
group a video came from (groups_v2 screens), why_labels, follow_nudge, and
What's new "Try it" buttons for 2.3.76 apps only. Attacks first."""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from app.services import feed_extras
from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
G = "/api/v1/groups"
KUMI, ATUTUR, KAMPALA = "o4534154091", "o1655767165", "o773119937"


async def _switch(db, **on):
    await db.config.delete_many({"features": {"$exists": True}})
    await db.config.insert_one({"features": on})
    from app.services import creator_push
    for f in ("clear_cache", "forget"):
        if hasattr(creator_push, f):
            getattr(creator_push, f)()


async def _group(db, owner, name="Teso people everywhere", place=KUMI, listed=True, **kw):
    gid = ObjectId()
    await db.groups.insert_one({"_id": gid, "name": name, "name_lower": name.lower(), "about": "", "topic": "town",
                                "place_id": place, "join_mode": "approve", "listed": listed, "owner_id": ObjectId(owner),
                                "members_count": 1, "state": "active", "verified": False, "created_at": datetime.utcnow(),
                                "invite_code": "abcdefghjk", "invite_on": True, **kw})
    await db.group_members.insert_one({"_id": f"{gid}:{owner}", "group_id": gid, "user_id": ObjectId(owner),
                                       "role": "owner", "state": "member", "joined_at": datetime.utcnow(),
                                       "notify": "all", "last_read": datetime.utcnow()})
    return gid


async def _post_in(db, gid, sender, vid, days_ago=0):
    await db.group_messages.insert_one({"group_id": gid, "sender_id": ObjectId(sender), "kind": "post",
                                        "post_id": ObjectId(vid), "created_at": datetime.utcnow() - timedelta(days=days_ago)})


# ------------------------------------------------------------------ groups_staff
async def test_V1_groups_off_staff_preview_off_everyone_404(client, db):
    await _switch(db)
    _, staff = await make_user(db, user_type="admin")
    _, h = await make_user(db)
    for hh in (staff, h):
        assert (await client.get(f"{G}/mine", headers=hh)).status_code == 404


async def test_V2_staff_preview_on_only_staff_get_in(client, db):
    await _switch(db, groups_staff=True)
    _, admin = await make_user(db, user_type="admin")
    _, mod = await make_user(db, staff_role="moderator")
    _, h = await make_user(db)
    _, fake = await make_user(db, staff_role="owner")            # owner role without an admin account = moderator
    for hh in (admin, mod, fake):
        assert (await client.get(f"{G}/mine", headers=hh)).status_code == 200
    assert (await client.get(f"{G}/mine", headers=h)).status_code == 404
    assert (await client.get(f"{G}/near", headers=h)).status_code == 404
    # the app's switch list still says groups is off
    assert (await client.get("/api/v1/config/features")).json()["groups"] is False


async def test_V3_staff_preview_still_adults_only(client, db):
    await _switch(db, groups_staff=True)
    _, teen_mod = await make_user(db, staff_role="moderator", date_of_birth=datetime.utcnow() - timedelta(days=365 * 17))
    r = await client.get(f"{G}/mine", headers=teen_mod)
    assert r.status_code == 403 and "18" not in r.json()["detail"]


async def test_V4_switched_off_staff_account_doesnt_get_in(client, db):
    await _switch(db, groups_staff=True)
    _, h = await make_user(db, user_type="admin", is_active=False)
    assert (await client.get(f"{G}/mine", headers=h)).status_code in (401, 403, 404)


# ------------------------------------------------------------------ near you
async def test_V5_near_area_then_country_starter_then_everyone(client, db):
    await _switch(db, groups=True)
    owner, _ = await make_user(db)
    me, h = await make_user(db, area={"id": KUMI})
    near = await _group(db, owner, "Atutur youth", place=ATUTUR)
    far = await _group(db, owner, "Kampala boda riders", place=KAMPALA)
    hidden = await _group(db, owner, "Secret Kumi", place=KUMI, listed=False)
    gone = await _group(db, owner, "Old Kumi", place=KUMI, state="hidden")
    ug = await _group(db, owner, "Uganda on Wano", place=None, starter=True)
    ng = await _group(db, owner, "Naija on Wano", place=None, starter=True)
    food = await _group(db, owner, "Food from home", place=None, starter=True)
    r = await client.get(f"{G}/near", headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    ids = [g["id"] for g in d["groups"]]
    assert d["place"]["name"] == "Kumi"
    assert ids == [str(near), str(ug), str(food)]
    assert str(far) not in ids and str(hidden) not in ids and str(gone) not in ids and str(ng) not in ids


async def test_V6_near_without_area_gives_country_and_everyone(client, db):
    await _switch(db, groups=True)
    owner, _ = await make_user(db)
    _, h = await make_user(db, localization={"country": "gb"})
    uk = await _group(db, owner, "Africans in the UK", place=None, starter=True)
    ug = await _group(db, owner, "Uganda on Wano", place=None, starter=True)
    d = (await client.get(f"{G}/near", headers=h)).json()
    assert d["place"] is None and [g["id"] for g in d["groups"]] == [str(uk)]


async def test_V7_near_shows_recent_public_videos_only(client, db):
    await _switch(db, groups=True)
    owner, _ = await make_user(db)
    _, h = await make_user(db, area={"id": KUMI})
    gid = await _group(db, owner, place=KUMI)
    teen, _ = await make_user(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 14))
    ok = await make_video(db, owner, isReadyToStream=True)
    young = await make_video(db, teen, isReadyToStream=True)
    private = await make_video(db, owner, privacy="private")
    for v in (ok, young, private):
        await _post_in(db, gid, owner, v)
    g = (await client.get(f"{G}/near", headers=h)).json()["groups"][0]
    assert [c["video_id"] for c in g["clips"]] == [ok]
    assert g["posts_today"] == 3 and g["last_post_at"]
    assert "members_list" not in g and "owner_id" not in g


async def test_V8_near_teen_and_no_birthday_refused_kindly(client, db):
    await _switch(db, groups=True)
    _, teen = await make_user(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 16))
    _, nob = await make_user(db, date_of_birth=None)
    for hh in (teen, nob):
        r = await client.get(f"{G}/near", headers=hh)
        assert r.status_code == 403
        assert "18" not in r.json()["detail"] and "adult" not in r.json()["detail"].lower()


# ------------------------------------------------------------------ the group a video came from
async def test_V9_video_group_only_when_its_creator_shared_it_in_a_listed_group(client, db):
    await _switch(db, groups=True)
    creator, _ = await make_user(db)
    other, _ = await make_user(db)
    friend, _ = await make_user(db)
    me, h = await make_user(db, following=[ObjectId(friend), ObjectId(creator)])
    gid = await _group(db, creator)
    await db.group_members.insert_one({"_id": f"{gid}:{friend}", "group_id": gid, "user_id": ObjectId(friend),
                                       "role": "member", "state": "member", "joined_at": datetime.utcnow()})
    v = await make_video(db, creator, isReadyToStream=True)
    by_other = await make_video(db, creator, isReadyToStream=True)
    await _post_in(db, gid, creator, v)
    await _post_in(db, gid, other, by_other)        # someone else shared it: not "the creator's group"
    d = (await client.get(f"{G}/for-video/{v}", headers=h)).json()
    assert d["group"]["id"] == str(gid) and d["group"]["people_you_follow"] == 2
    assert d["group"]["role"] is None
    assert (await client.get(f"{G}/for-video/{by_other}", headers=h)).json() == {"group": None}


async def test_V10_video_group_never_from_unlisted_old_or_teen_posts(client, db):
    await _switch(db, groups=True)
    creator, _ = await make_user(db)
    _, h = await make_user(db)
    secret = await _group(db, creator, "Family", listed=False)
    v1 = await make_video(db, creator, isReadyToStream=True)
    await _post_in(db, secret, creator, v1)
    assert (await client.get(f"{G}/for-video/{v1}", headers=h)).json() == {"group": None}
    pub = await _group(db, creator, "Open one")
    v2 = await make_video(db, creator, isReadyToStream=True)
    await _post_in(db, pub, creator, v2, days_ago=40)
    assert (await client.get(f"{G}/for-video/{v2}", headers=h)).json() == {"group": None}
    teen, _ = await make_user(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 14))
    tg = await _group(db, creator, "Mixed")
    v3 = await make_video(db, teen, isReadyToStream=True)
    await _post_in(db, tg, teen, v3)
    assert (await client.get(f"{G}/for-video/{v3}", headers=h)).json() == {"group": None}
    assert (await client.get(f"{G}/for-video/not-an-id", headers=h)).status_code == 404


# ------------------------------------------------------------------ why_labels and follow_nudge
async def test_V11_why_labels_say_only_what_we_know():
    w = feed_extras.why
    assert w("following", None, None) == "From someone you follow"
    assert w("trending", "UG", "ug") == "Popular in Uganda"
    assert w("trending", "NG", "ug") == "Popular on Wano"
    assert w("trending", None, "ug") == "Popular on Wano"
    assert w("local", "UG", "UG") == "Popular near you"
    assert w("fresh", None, None) == "New on Wano"
    assert w("personal", None, None) == "Suggested for you"
    assert w("boost", None, None) == "Boosted post"
    assert w("featured", None, None) is None and w(None, None, None) is None and w("weird", None, None) is None


async def test_V12_follow_nudge_never_for_teens_or_unknown_age():
    adult = {"date_of_birth": datetime(1995, 1, 1), "is_active": True}
    teen = {"date_of_birth": datetime.utcnow() - timedelta(days=365 * 17), "is_active": True}
    nob = {"date_of_birth": None, "is_active": True}
    banned = {**adult, "is_banned": True}
    ok = feed_extras.nudge_ok
    assert ok(adult, "c1", "me", set()) is True
    assert ok(teen, "c1", "me", set()) is False
    assert ok(nob, "c1", "me", set()) is False
    assert ok(banned, "c1", "me", set()) is False
    assert ok(adult, "c1", "me", {"c1"}) is False          # already following
    assert ok(adult, "me", "me", set()) is False           # own post
    assert ok(adult, "c1", None, set()) is False           # signed out
    assert ok(None, "c1", "me", set()) is False


async def _for_you(client, db, monkeypatch, h, ids, guest=False):
    from app.services import for_you

    async def fake_personal(*a, **k):
        return list(ids), "r1"

    monkeypatch.setattr(for_you, "_personal", fake_personal)
    monkeypatch.setattr(for_you, "variant_for", lambda v: "control")
    params = {"scenario": "for-you", "limit": 5, **({"authenticated": "false"} if guest else {})}
    r = await client.get("/api/v1/feed/v2", params=params, headers=h)
    assert r.status_code == 200, r.text
    return {v["creator_id"]: v for v in r.json()}


async def test_V13_feed_off_sends_nothing_new(client, db, monkeypatch):
    await _switch(db)
    c, _ = await make_user(db)
    _, h = await make_user(db)
    v = await make_video(db, c, isReadyToStream=True, created_at=datetime.utcnow() - timedelta(days=10))
    got = await _for_you(client, db, monkeypatch, h, [v])
    assert got[c]["why"] is None and got[c]["nudge_ok"] is False
    assert "_creator_check" not in got[c] and "date_of_birth" not in str(got[c])


async def test_V14_feed_on_labels_and_nudges_adults_only(client, db, monkeypatch):
    await _switch(db, why_labels=True, follow_nudge=True)
    adult, _ = await make_user(db)
    teen, _ = await make_user(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 16))
    followed, _ = await make_user(db)
    me, h = await make_user(db, following=[])
    await db.users.update_one({"_id": ObjectId(me)}, {"$set": {"following": [ObjectId(followed)]}})
    old = datetime.utcnow() - timedelta(days=10)
    vs = [await make_video(db, x, isReadyToStream=True, created_at=old) for x in (adult, teen, followed)]
    got = await _for_you(client, db, monkeypatch, h, vs)
    assert got[adult]["nudge_ok"] is True and got[adult]["why"] == "Suggested for you"
    assert got[teen]["nudge_ok"] is False
    assert got[followed]["nudge_ok"] is False
    assert "_creator_check" not in got[adult] and "date_of_birth" not in str(got)


async def test_V15_guests_get_no_nudges(client, db, monkeypatch):
    await _switch(db, why_labels=True, follow_nudge=True)
    adult, _ = await make_user(db)
    v = await make_video(db, adult, isReadyToStream=True, created_at=datetime.utcnow() - timedelta(days=10))
    got = await _for_you(client, db, monkeypatch, {"X-Device-Id": "dev-1"}, [v], guest=True)
    assert got
    assert all(x["nudge_ok"] is False for x in got.values())


# ------------------------------------------------------------------ What's new "Try it"
async def test_V16_try_buttons_only_for_2_3_76():
    from app.services import whats_new
    a = {"_id": ObjectId(), "title": "Find your friends", "body": "x", "button": "Try it", "action": "find_friends"}
    assert whats_new.public(a, "2.3.75")["action"] == "none" and whats_new.public(a, "2.3.75")["button"] == ""
    assert whats_new.public(a, None)["action"] == "none"
    assert whats_new.public(a, "2.3.76")["action"] == "find_friends"
    assert whats_new.public(a, "2.3.80")["button"] == "Try it"
    old = {**a, "action": "wano_tv"}
    assert whats_new.public(old, "2.3.75")["action"] == "wano_tv"
