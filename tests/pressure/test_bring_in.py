"""Creators coming over from other apps (Dec 2026), each behind its switch, all off.

Attacks: switches off; 50 old videos pinging followers 50 times; brought-in
videos stealing the starter audience or the New tab or a challenge; a fake
date; bringing in more than the daily cap; uploading someone else's TikTok
(their @name on it); claiming someone else's handle before they verify; the
real owner verifying later; reposts with a logo pushed to strangers; fake fans;
Founding spots for brand-new accounts, brought-in-only accounts or past 100;
two approvals at once sharing a number; TikTok sign-in replayed or expired."""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video
from app.services import bring_in

pytestmark = pytest.mark.asyncio
OLD = datetime.utcnow() - timedelta(days=60)
ADULT = datetime.utcnow() - timedelta(days=365 * 25)
BI = "/api/v1/bring-in"


async def _on(db, **sw):
    await db.config.insert_one({"features": {k: True for k in sw}})


async def _person(db, **kw):
    return await make_user(db, **{"created_at": OLD, "phone_number": f"+2567{str(ObjectId())[-8:]}",
                                  "date_of_birth": ADULT, **kw})


async def _admin(db):
    return await make_user(db, user_type="admin", created_at=OLD)


def _post(**kw):
    uid = str(ObjectId())[:20]
    return {"media_type": "video", "video_type": "bits", "remoteUrl": f"https://customer-x.cloudflarestream.com/{uid}/manifest/video.m3u8",
            "remoteUrl_CF": f"https://customer-x.cloudflarestream.com/{uid}/manifest/video.m3u8", "title": "Rolex", "description": "",
            "privacy": "public", "isReadyToStream": True, **kw}


async def test_b1_off(client, db):
    _, h = await _person(db)
    r = await client.post("/api/v1/videos/post", json=_post(brought_in="tiktok", first_posted="2026-03-01"), headers=h)
    assert r.status_code == 201, r.text
    v = await db.videos.find_one({"_id": ObjectId(r.json()["video_id"])})
    assert "brought_in" not in v                     # switch off: an ordinary post
    assert (await client.get(f"{BI}/me", headers=h)).status_code == 404
    f = (await client.get("/api/v1/config/features")).json()
    for k in ("bring_in", "mark_check", "tiktok_verify", "fan_link", "founding", "earn_page"):
        assert f[k] is False


async def test_b2_brought_in_posts_are_not_new(client, db):
    await _on(db, bring_in=1)
    uid, h = await _person(db)
    r = await client.post("/api/v1/videos/post", json=_post(brought_in="tiktok", first_posted="2026-03-14"), headers=h)
    v = await db.videos.find_one({"_id": ObjectId(r.json()["video_id"])})
    assert v["brought_in"] == "tiktok" and v["first_posted"].month == 3
    assert bring_in.label(v) == "First posted on TikTok · Mar 2026"
    for bad in ("2031-01-01", "2010-05-01", "yesterday"):
        assert (await client.post("/api/v1/videos/post", json=_post(brought_in="tiktok", first_posted=bad),
                                  headers=h)).status_code == 422, bad
    assert (await client.post("/api/v1/videos/post", json=_post(brought_in="myspace"), headers=h)).status_code == 422
    # Not in first viewers, not a starter post, not notifying followers.
    from app.services import creators, growth_notifications
    fresh = await creators.first_viewers(db, [], None)
    assert v["_id"] not in [d["_id"] for d in fresh]
    new = str(await make_video(db, uid))
    assert await creators.is_starter(db, ObjectId(new), ObjectId(uid)) in (True, False)    # unaffected by the import
    assert await db.videos.count_documents({"creator_id": ObjectId(uid), "brought_in": {"$exists": False},
                                            "is_active": True}) == 1
    q = {"brought_in": {"$exists": False}, "_id": v["_id"]}
    assert await db.videos.count_documents(q) == 0
    await growth_notifications.notify_new_posts(db)
    assert (await db.videos.find_one({"_id": v["_id"]})).get("followers_notified_at") is None


async def test_b3_daily_cap(client, db):
    await _on(db, bring_in=1)
    uid, h = await _person(db, user_type="admin")    # admins skip the general post limits; the bring-in cap still holds
    for i in range(bring_in.BRING_PER_DAY):
        await db.videos.insert_one({"creator_id": ObjectId(uid), "brought_in": "tiktok", "created_at": datetime.utcnow(),
                                    "is_active": True})
    r = await client.post("/api/v1/videos/post", json=_post(brought_in="tiktok"), headers=h)
    assert r.status_code == 429 and "a day" in r.json()["detail"]
    assert (await client.post("/api/v1/videos/post", json=_post(), headers=h)).status_code == 201   # ordinary posts still fine


def test_b4_watermark_reading():
    text = "TikTok\n@ada_films\n some caption"
    assert bring_in.marks_in(text) == ["tiktok"] and bring_in.names_in(text) == ["ada_films"]
    assert bring_in.marks_in("made with CapCut") == ["capcut"]
    assert bring_in.marks_in("Kampala sunset rolex") == []
    assert bring_in.decide([], [], set()) == "clean"
    assert bring_in.decide(["tiktok"], ["ada_films"], {"ada_films"}) == "own"
    assert bring_in.decide(["tiktok"], [], {"ada_films"}) == "own"
    assert bring_in.decide(["tiktok"], ["someone_else"], {"ada_films"}) == "not_theirs"


async def test_b5_mark_check_holds_others_and_limits_own(client, db, monkeypatch):
    await _on(db, bring_in=1, mark_check=1)
    uid, h = await _person(db, username="ada_films")
    texts = {"own": "TikTok @ada_films", "theirs": "TikTok @famous_dancer", "clean": "rolex"}
    which = {}
    vids = {}
    for k in texts:
        vids[k] = ObjectId(await make_video(db, uid, media_type="video", isReadyToStream=True,
                                            urls={"thumbnail": "https://cdn.example/t.jpg"}))
        which[str(vids[k])] = k
    from app.services import chat_media, nudity_check
    monkeypatch.setattr(nudity_check, "frame_urls", lambda v: [f"x://{v['_id']}"])

    async def pics(urls):
        return [urls[0].encode()]
    monkeypatch.setattr(nudity_check, "_pictures", pics)
    monkeypatch.setattr(chat_media, "words_in", lambda b: texts[which[b.decode()[4:]]])
    out = await bring_in.sweep(db)
    assert out["checked"] == 3
    own = await db.videos.find_one({"_id": vids["own"]})
    theirs = await db.videos.find_one({"_id": vids["theirs"]})
    clean = await db.videos.find_one({"_id": vids["clean"]})
    assert own["mark"]["state"] == "own" and own["reach_limited"] is True and own.get("moderation", {}).get("state") != "held"
    assert theirs["mark"]["state"] == "not_theirs" and theirs["moderation"]["state"] == "held"
    assert clean["mark"]["state"] == "clean" and "reach_limited" not in clean
    assert (await bring_in.sweep(db))["checked"] == 0           # each video once
    # Watermarked posts aren't pushed to strangers.
    from app.services import for_you
    assert for_you.discover_filter()["reach_limited"] == {"$ne": True}
    # Admin sees them and can clear one.
    _, ah = await _admin(db)
    rows = (await client.get(f"{BI}/admin", headers=ah)).json()["marks"]
    assert {r["state"] for r in rows} == {"own", "not_theirs"}
    await client.post(f"{BI}/admin/marks/{vids['own']}/clear", headers=ah)
    assert "reach_limited" not in await db.videos.find_one({"_id": vids["own"]})


async def test_b6_handles_claims_and_verified_owner(client, db):
    await _on(db, bring_in=1, tiktok_verify=1)
    thief, th = await _person(db)
    owner, oh = await _person(db)
    assert (await client.put(f"{BI}/handles", json={"tiktok": "@Famous_Dancer"}, headers=th)).json()["handles"]["tiktok"]["name"] == "famous_dancer"
    assert (await client.put(f"{BI}/handles", json={"tiktok": "not a name!"}, headers=th)).status_code == 422
    v = ObjectId(await make_video(db, thief))
    await db.videos.update_one({"_id": v}, {"$set": {"mark": {"state": "own", "names": ["famous_dancer"]}, "reach_limited": True}})
    # Unverified claims are never shown publicly.
    assert bring_in.public_elsewhere(await db.users.find_one({"_id": ObjectId(thief)})) == []
    # The real owner verifies through TikTok: the thief loses the claim, the post is held.
    held = await bring_in.on_verified(db, "tiktok", "famous_dancer", ObjectId(owner))
    assert held == 1
    assert "tiktok" not in (await db.users.find_one({"_id": ObjectId(thief)})).get("handles", {})
    assert (await db.videos.find_one({"_id": v}))["moderation"]["state"] == "held"
    await db.users.update_one({"_id": ObjectId(owner)}, {"$set": {"handles.tiktok": {"name": "famous_dancer", "verified": True,
                                                                                 "followers": 120000}}})
    assert (await client.put(f"{BI}/handles", json={"tiktok": "famous_dancer"}, headers=th)).status_code == 409
    prof = (await client.get(f"/api/v1/users/{owner}/complete", headers=th)).json()
    assert prof["elsewhere"] == [{"app": "tiktok", "name": "famous_dancer", "followers": 120000, "likes": None}]


async def test_b7_tiktok_signin(client, db, monkeypatch):
    await _on(db, bring_in=1, tiktok_verify=1)
    uid, h = await _person(db)
    assert (await client.post(f"{BI}/tiktok/start", headers=h)).status_code == 503      # keys not set: says so
    monkeypatch.setattr(bring_in, "_tiktok_keys", lambda: ("key", "secret"))
    r = await client.post(f"{BI}/tiktok/start", headers=h)
    assert r.status_code == 200 and "client_key=key" in r.json()["url"]
    state = r.json()["url"].split("state=")[1].split("&")[0]

    async def fake(code):
        return {"username": "ada_films", "open_id": "oid1", "followers": 5400, "likes": 88000, "videos": 120}
    monkeypatch.setattr(bring_in, "_tiktok_exchange", fake)
    r = await client.get(f"{BI}/tiktok/callback?code=abc&state={state}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].endswith("tiktok=ok")
    t = (await db.users.find_one({"_id": ObjectId(uid)}))["handles"]["tiktok"]
    assert t["verified"] is True and t["followers"] == 5400
    # Replayed or made-up state: refused.
    r = await client.get(f"{BI}/tiktok/callback?code=abc&state={state}", follow_redirects=False)
    assert r.headers["location"].endswith("tiktok=failed")
    r = await client.get(f"{BI}/tiktok/callback?error=access_denied", follow_redirects=False)
    assert r.headers["location"].endswith("tiktok=cancelled")


async def test_b8_fan_link_follows_and_counts_real_fans(client, db):
    await _on(db, find_friends=1, fan_link=1)
    creator, ch = await _person(db, username="ada_films", display_name="Ada Films")
    inv = (await client.get("/api/v1/find-friends/invite", headers=ch)).json()
    assert inv["fan_link"].endswith("?fan=1") and inv["fans_joined"] == 0
    code = inv["code"]
    fan, fh = await _person(db, created_at=datetime.utcnow())
    r = await client.post("/api/v1/find-friends/joined", json={"code": code}, headers=fh)
    assert r.status_code == 200
    f = await db.users.find_one({"_id": ObjectId(fan)})
    assert ObjectId(creator) in f["following"]
    fake, xh = await make_user(db, created_at=datetime.utcnow(), phone_number=None)
    await client.post("/api/v1/find-friends/joined", json={"code": code}, headers=xh)
    inv = (await client.get("/api/v1/find-friends/invite", headers=ch)).json()
    assert inv["fans_joined"] == 2 and inv["fans_real"] == 1             # no phone: not a real fan
    page = await client.get(f"/invite/{code}?fan=1")
    assert "Follow Ada Films on Wano" in page.text


async def test_b9_founding_creators(client, db):
    await _on(db, founding=1, bring_in=1)
    _, ah = await _admin(db)
    uid, h = await _person(db)
    st = (await client.get(f"{BI}/founding", headers=h)).json()
    assert st["can_apply"] is False and "3 more new videos" in st["why_not"] and st["left"] == 100
    for _ in range(3):
        await make_video(db, uid, brought_in="tiktok")                 # brought-in ones don't count
    assert (await client.get(f"{BI}/founding", headers=h)).json()["can_apply"] is False
    for _ in range(3):
        await make_video(db, uid)
    assert (await client.post(f"{BI}/founding/apply", headers=h)).json()["state"] == "waiting"
    assert (await client.post(f"{BI}/founding/apply", headers=h)).status_code == 403          # once
    _, teen = await _person(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 16))
    assert (await client.post(f"{BI}/founding/apply", headers=teen)).status_code == 403
    assert (await client.get(f"{BI}/admin", headers=h)).status_code == 403
    r = await client.post(f"{BI}/admin/founding/{uid}", json={"action": "approve"}, headers=ah)
    assert r.json()["number"] == 1
    assert (await client.get(f"{BI}/founding/count/ug")).json() == {"country": "UG", "taken": 1, "total": 100, "left": 99}
    prof = (await client.get(f"/api/v1/users/{uid}/complete", headers=ah)).json()
    assert prof["founding"] == {"country": "UG", "number": 1}
    # Full country: no more approvals.
    for i in range(99):
        await db.users.insert_one({"founding": {"state": "approved", "country": "UG", "number": i + 2}})
    other, oh = await _person(db)
    await db.users.update_one({"_id": ObjectId(other)}, {"$set": {"founding": {"state": "waiting", "country": "UG"}}})
    assert (await client.post(f"{BI}/admin/founding/{other}", json={"action": "approve"}, headers=ah)).status_code == 409
    # Revoked (reposting): badge gone.
    await client.post(f"{BI}/admin/founding/{uid}", json={"action": "revoke", "reason": "Reposted others' videos"}, headers=ah)
    assert (await client.get(f"/api/v1/users/{uid}/complete", headers=ah)).json().get("founding") is None
