"""App 2.3.82 growth (Dec 2026), each behind its own switch, all off by default:
hire (Hire a creator), starter_boost, invite_posted, feed_tune, country_hop.

Attacks: switches off; scam jobs (fees, airtime, phone numbers, links); teens
and new or phoneless accounts posting; creators with no posts applying; the
poster applying to their own job; blocked people; picking someone who never
applied; linking someone else's or an old video; confirming twice to farm
ratings; report floods; fake invite accounts with no watched post; a feed tune
that tries to pull in posts For You wouldn't show; bad country codes."""

from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
H = "/api/v1/hire"
OLD = datetime.utcnow() - timedelta(days=60)


async def _on(db, **sw):
    await db.config.insert_one({"features": {k: True for k in sw}})


async def _person(db, **kw):
    extra = {"created_at": OLD, "phone_number": f"+2567{str(ObjectId())[-8:]}", **kw}
    return await make_user(db, **extra)


async def _job(client, h, text="Film a 30 second video of my restaurant's lunch rush in Ntinda", pay=50000,
               currency="UGX", **kw):
    return await client.post(f"{H}/jobs", json={"text": text, "pay": pay, "currency": currency, **kw}, headers=h)


async def _approve_all(db):
    await db.hire_jobs.update_many({"state": "review"}, {"$set": {"state": "open", "approved": True}})


# ------------------------------------------------------------------ hire
async def test_h1_off_means_404(client, db):
    _, h = await _person(db)
    assert (await _job(client, h)).status_code == 404
    assert (await client.get(f"{H}/jobs", headers=h)).status_code == 404
    f = (await client.get("/api/v1/config/features")).json()
    for k in ("hire", "starter_boost", "invite_posted", "feed_tune", "country_hop"):
        assert f[k] is False


@pytest.mark.parametrize("text", [
    "Film my shop. Registration fee of 20,000 first",
    "Send airtime then I pay you for the video",
    "Video of my salon, call me on 0772 123 456",
    "Promo video, details at https://example.com/job",
    "Pay to apply: film my bakery opening",
    "Film my product, I pay with mobile money after",
])
async def test_h2_scam_jobs_refused(client, db, text):
    await _on(db, hire=1)
    _, h = await _person(db)
    r = await _job(client, h, text=text)
    assert r.status_code == 422, (text, r.text)


async def test_h3_who_can_post(client, db):
    await _on(db, hire=1)
    _, teen = await _person(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 16))
    assert (await _job(client, teen)).status_code == 403
    _, nob = await _person(db, date_of_birth=None)
    assert (await _job(client, nob)).status_code == 403
    _, new = await _person(db, created_at=datetime.utcnow() - timedelta(days=2))
    assert (await _job(client, new)).status_code == 403
    _, nophone = await _person(db, phone_number=None, created_at=datetime.utcnow() - timedelta(days=10))
    assert (await _job(client, nophone)).status_code == 403
    pre = (await client.get(f"{H}/jobs", headers=nophone)).json()     # told before typing anything
    assert pre["can_post"] is False and "a month after joining" in pre["why_post"]
    _, oldnophone = await _person(db, phone_number=None)          # 60 days old: fine without a phone
    assert (await _job(client, oldnophone)).status_code == 201
    _, ok = await _person(db)
    assert (await _job(client, ok, pay=0)).status_code == 422
    assert (await _job(client, ok, currency="XYZ")).status_code == 422
    r = await _job(client, ok)
    assert r.status_code == 201 and r.json()["in_review"] is True
    assert (await _job(client, ok)).status_code == 201
    assert (await _job(client, ok)).status_code == 429          # 2 a day


async def test_h4_full_job_flow_and_ratings_count_once(client, db, calls):
    await _on(db, hire=1, messages=1)
    poster, ph = await _person(db)
    creator, ch = await _person(db)
    lazy, lh = await _person(db)            # no posts yet
    await make_video(db, creator)
    r = await _job(client, ph)
    jid = r.json()["id"]
    # In review: nobody sees it.
    assert (await client.get(f"{H}/jobs", headers=ch)).json()["jobs"] == []
    await _approve_all(db)
    lst = (await client.get(f"{H}/jobs", headers=ch)).json()
    assert [j["id"] for j in lst["jobs"]] == [jid] and lst["can_apply"] is True
    assert lst["can_post"] is True and lst["country"] == "UG"
    assert (await client.get(f"{H}/jobs", headers=lh)).json()["can_apply"] is False
    assert (await client.post(f"{H}/jobs/{jid}/apply", json={}, headers=lh)).status_code == 403
    assert (await client.post(f"{H}/jobs/{jid}/apply", json={}, headers=ph)).status_code in (403, 400)
    assert (await client.post(f"{H}/jobs/{jid}/apply", json={"note": "call me 0772123456"},
                              headers=ch)).status_code == 422
    assert (await client.post(f"{H}/jobs/{jid}/apply", json={"note": "I film food every week"},
                              headers=ch)).status_code == 200
    one = (await client.get(f"{H}/jobs/{jid}", headers=ch)).json()
    assert one["applied"] is True and "applicants" not in one          # applicants only for the poster
    assert (await client.get(f"{H}/jobs/{jid}", headers=ph)).json()["applicants"][0]["id"] == creator
    mine = (await client.get(f"{H}/jobs/mine", headers=ph)).json()["jobs"][0]
    assert mine["applicants"][0]["id"] == creator and mine["applicants"][0]["note"] == "I film food every week"
    # Only someone who applied can be picked.
    assert (await client.post(f"{H}/jobs/{jid}/pick", json={"creator_id": lazy}, headers=ph)).status_code == 404
    other, other_h = await _person(db, expo_push_tokens=["ExponentPushToken[other]"])
    await make_video(db, other)
    assert (await client.post(f"{H}/jobs/{jid}/apply", json={}, headers=other_h)).status_code == 200
    r = await client.post(f"{H}/jobs/{jid}/pick", json={"creator_id": creator}, headers=ph)
    assert r.status_code == 200 and r.json()["conversation_id"]
    told = [c for c in calls["pushes"] if "ExponentPushToken[other]" in str(c)]
    assert told and "went to another creator" in str(told[-1])          # the others aren't left waiting
    conv = await db.conversations.find_one({"_id": ObjectId(r.json()["conversation_id"])})
    assert conv["state"] == "active"                             # a chat, not a request
    # Old video, someone else's video: refused.
    old = await make_video(db, creator, created_at=datetime.now(timezone.utc) - timedelta(days=3))
    other = await make_video(db, lazy)
    assert (await client.post(f"{H}/jobs/{jid}/deliver", json={"video_id": old}, headers=ch)).status_code == 422
    assert (await client.post(f"{H}/jobs/{jid}/deliver", json={"video_id": other}, headers=ch)).status_code == 404
    assert (await client.post(f"{H}/jobs/{jid}/done", json={"good": True}, headers=ph)).status_code == 409
    vid = await make_video(db, creator)
    assert (await client.post(f"{H}/jobs/{jid}/deliver", json={"video_id": vid}, headers=ch)).status_code == 200
    assert (await client.post(f"{H}/jobs/{jid}/done", json={"good": True}, headers=ph)).status_code == 200
    assert (await client.post(f"{H}/jobs/{jid}/done", json={"good": True}, headers=ph)).status_code == 409
    assert (await client.post(f"{H}/jobs/{jid}/rate", json={"good": True}, headers=ch)).status_code == 200
    assert (await client.post(f"{H}/jobs/{jid}/rate", json={"good": True}, headers=ch)).status_code == 200
    p = (await client.get(f"{H}/people/{creator}", headers=ph)).json()
    assert p["hired"] == 1 and p["up"] == 1
    b = (await client.get(f"{H}/people/{poster}", headers=ch)).json()
    assert b["posted_done"] == 1 and b["brand_up"] == 1          # rated once, however many taps


async def test_h5_blocked_other_country_and_reports(client, db):
    await _on(db, hire=1)
    poster, ph = await _person(db)
    blocked, bh = await _person(db)
    kenyan, kh = await _person(db, localization={"country": "ke"})
    for c in (blocked, kenyan):
        await make_video(db, c)
    await db.users.update_one({"_id": ObjectId(poster)}, {"$push": {"blocked_users": ObjectId(blocked)}})
    jid = (await _job(client, ph)).json()["id"]
    await _approve_all(db)
    assert (await client.get(f"{H}/jobs", headers=bh)).json()["jobs"] == []
    assert (await client.get(f"{H}/jobs", headers=kh)).json()["jobs"] == []
    assert (await client.get(f"{H}/jobs/{jid}", headers=kh)).status_code == 404     # other country
    assert (await client.post(f"{H}/jobs/{jid}/apply", json={}, headers=kh)).status_code == 404
    reporters = [await _person(db) for _ in range(3)]
    for _, rh in reporters:
        await client.post(f"{H}/jobs/{jid}/report", json={"reason": "scam"}, headers=rh)
        await client.post(f"{H}/jobs/{jid}/report", json={"reason": "scam"}, headers=rh)   # twice: counts once
    assert (await db.hire_jobs.find_one({"_id": ObjectId(jid)}))["hidden"] is True


async def test_h6_unpick_reopens_without_that_creator(client, db):
    await _on(db, hire=1, messages=1)
    _, ph = await _person(db)
    c1, h1 = await _person(db)
    await make_video(db, c1)
    jid = (await _job(client, ph)).json()["id"]
    await _approve_all(db)
    await client.post(f"{H}/jobs/{jid}/apply", json={}, headers=h1)
    await client.post(f"{H}/jobs/{jid}/pick", json={"creator_id": c1}, headers=ph)
    assert (await client.post(f"{H}/jobs/{jid}/unpick", headers=ph)).status_code == 200
    j = await db.hire_jobs.find_one({"_id": ObjectId(jid)})
    assert j["state"] == "open" and not j.get("applicants")


# ------------------------------------------------------------------ starter boost
async def test_s1_first_posts_get_a_bigger_first_audience_and_go_first(db):
    from app.services import creators
    creators.clear_cache()
    newbie, _ = await _person(db)
    veteran, _ = await _person(db)
    for i in range(8):
        await make_video(db, veteran, created_at=datetime.now(timezone.utc) - timedelta(days=30 + i), country="UG")
    v_new = await make_video(db, newbie, country="UG")
    v_vet = await make_video(db, veteran, country="UG")
    # Off: the usual order (fewest viewers first, both at 0, newest first).
    await db.config.insert_one({"features": {"starter_boost": False}})
    assert await creators.is_starter(db, ObjectId(v_new), ObjectId(newbie)) is False
    await db.config.update_many({}, {"$set": {"features.starter_boost": True}})
    creators.clear_cache()
    assert await creators.is_starter(db, ObjectId(v_new), ObjectId(newbie)) is True
    assert await creators.is_starter(db, ObjectId(v_vet), ObjectId(veteran)) is False
    # The veteran's post already has 5 viewers less than the newbie's: the newbie still goes first.
    await db.video_reach.insert_one({"_id": ObjectId(v_new), "fy_views": 20, "impressions": 30})
    docs = await creators.first_viewers(db, [], None, "UG")
    ids = [str(d["_id"]) for d in docs]
    assert ids.index(v_new) < ids.index(v_vet)
    # 30 viewers would end a normal test; a starter post keeps testing to 50.
    stage, _ = creators._stage({"fy_views": 35, "impressions": 40}, 0, False, True)
    assert stage == "test"
    assert creators._stage({"fy_views": 35, "impressions": 40, "fy_portion_sum": 0}, 0, False, False)[0] is None


async def test_s2_unknown_birthday_gets_no_starter(db):
    from app.services import creators
    creators.clear_cache()
    await db.config.insert_one({"features": {"starter_boost": True}})
    anon, _ = await _person(db, date_of_birth=None)
    v = await make_video(db, anon)
    assert await creators.is_starter(db, ObjectId(v), ObjectId(anon)) is False


# ------------------------------------------------------------------ invites
async def test_i1_points_only_once_the_friend_posts_a_watched_video(client, db):
    from app.services import find_friends
    await db.config.insert_one({"features": {"find_friends": True, "invite_posted": True}})
    inviter, ih = await _person(db)
    code = (await client.get("/api/v1/find-friends/invite", headers=ih)).json()
    assert code["points"] == 50 and code["when"] == "posted"
    friend, fh = await make_user(db)       # new account
    r = await find_friends.joined(db, friend, code["code"])
    assert r["counted"] is True and r.get("waiting") is True
    out = await find_friends.settle_invites(db)
    assert out["paid"] == 0
    w = await db.points_wallet.find_one({"_id": ObjectId(inviter)})
    assert not w or not w.get("balance")
    vid = await make_video(db, friend)
    await db.video_reach.insert_one({"_id": ObjectId(vid), "views": 9})
    assert (await find_friends.settle_invites(db))["paid"] == 0
    await db.video_reach.update_one({"_id": ObjectId(vid)}, {"$set": {"views": 10}})
    assert (await find_friends.settle_invites(db))["paid"] == 1
    assert (await find_friends.settle_invites(db))["paid"] == 0       # once
    led = await db.points_ledger.find_one({"user_id": ObjectId(inviter), "kind": "invite"})
    assert led and led.get("points", led.get("amount")) == 50


# ------------------------------------------------------------------ feed tune and countries
async def test_t1_tune_is_cleaned_and_off_is_404(client, db):
    _, h = await _person(db)
    assert (await client.get("/api/v1/feed-tune/tune", headers=h)).status_code == 404
    await _on(db, feed_tune=1)
    r = await client.put("/api/v1/feed-tune/tune", json={"more": ["comedy", "politics", "nope", "comedy"],
                                                          "less": ["comedy", "politics", "faith"],
                                                          "countries": ["ug", "ZZ", "NG"]}, headers=h)
    assert r.status_code == 200
    assert r.json()["tune"] == {"more": ["comedy"], "less": ["politics", "faith"], "countries": ["UG", "NG"]}
    g = (await client.get("/api/v1/feed-tune/tune", headers=h)).json()
    assert any(t["key"] == "politics" and t.get("less_only") for t in g["topics"])


async def test_t2_tune_drops_less_and_puts_more_first_never_adds(db):
    from app.services import feed_tune
    c, _ = await _person(db)
    a = ObjectId(await make_video(db, c, category="faith"))
    b = ObjectId(await make_video(db, c, category="comedy"))
    p = ObjectId(await make_video(db, c, category="learn_news", political=True))
    k = ObjectId(await make_video(db, c, category="music", country="KE"))
    queues = {"personal": [{"_id": a}, {"_id": p}, {"_id": k}, {"_id": b}]}
    await feed_tune.apply(db, queues, {"more": ["comedy"], "less": ["faith", "politics"], "countries": ["KE"]})
    assert [d["_id"] for d in queues["personal"]] == [k, b]


async def test_c1_countries_and_country_feed(client, db):
    from app.services import feed_tune
    feed_tune.clear_cache()
    _, h = await _person(db)
    assert (await client.get("/api/v1/feed-tune/countries")).status_code == 404
    assert (await client.get("/api/v1/feed/?country=UG", headers=h)).status_code == 404
    await _on(db, country_hop=1)
    # Uganda: 6 creators, 4 posts each -> listed.
    for _ in range(6):
        c, _ = await _person(db)
        for _ in range(4):
            await make_video(db, c, country="ug", isReadyToStream=True)
    # Ghana: one account made 30 posts -> its feed would be nearly empty, not listed.
    g, _ = await _person(db, localization={"country": "gh"})
    for _ in range(30):
        await make_video(db, g, country="GH", isReadyToStream=True)
    ke = [await make_video(db, (await _person(db, localization={"country": "ke"}))[0], country="KE", isReadyToStream=True)
          for _ in range(3)]
    got = (await client.get("/api/v1/feed-tune/countries")).json()["countries"]
    assert [x["code"] for x in got] == ["UG"] and got[0]["name"] == "Uganda" and got[0]["creators"] == 6
    assert (await client.get("/api/v1/feed/?country=XX", headers=h)).status_code == 400
    r = await client.get("/api/v1/feed/?country=KE&limit=20", headers=h)
    assert r.status_code == 200
    got_ids = {v.get("id") or v.get("_id") for v in r.json()}
    assert got_ids == set(ke), r.json()[:1]


async def test_c2_posts_stamped_ng_by_default_stay_out_of_nigeria(client, db):
    from app.services import feed_tune
    feed_tune.clear_cache()
    await _on(db, country_hop=1)
    _, h = await _person(db)
    nocountry, _ = await _person(db, localization={})
    real, _ = await _person(db, localization={"country": "ng"})
    old = await make_video(db, nocountry, country="NG")       # the old default
    mine = await make_video(db, real, country="ng")
    r = await client.get("/api/v1/feed/?country=NG&limit=20", headers=h)
    assert {v.get("id") or v.get("_id") for v in r.json()} == {mine}


async def test_t3_topics_from_words_when_there_is_no_category(db):
    from app.services import feed_tune
    assert feed_tune.topics_of({"category": "faith", "description": "funny skit"}) == {"faith"}
    assert feed_tune.topics_of({"description": "Funny skit with my brother 😂"}) == {"comedy"}
    assert feed_tune.topics_of({"hashtags": ["Amapiano"], "description": ""}) == {"music"}
    assert feed_tune.topics_of({"description": "good morning"}) == set()
    c, _ = await _person(db)
    a = ObjectId(await make_video(db, c, description="Sunday church service highlights"))
    b = ObjectId(await make_video(db, c, description="My funniest prank yet"))
    queues = {"personal": [{"_id": a}, {"_id": b}]}
    await feed_tune.apply(db, queues, {"more": [], "less": ["faith"], "countries": []})
    assert [d["_id"] for d in queues["personal"]] == [b]


async def test_s3_sixth_post_is_not_a_starter_even_if_earlier_ones_were_watched(db):
    from app.services import creators
    creators.clear_cache()
    await db.config.insert_one({"features": {"starter_boost": True}})
    c, _ = await _person(db)
    now = datetime.now(timezone.utc)
    ids = [ObjectId(await make_video(db, c, created_at=now - timedelta(hours=20 - i))) for i in range(6)]
    # The viewer already watched the first five: only the 6th is a candidate.
    docs = await creators.first_viewers(db, ids[:5], None, "UG")
    assert [d["_id"] for d in docs] == [ids[5]]
    assert await creators.starter_ids(db, docs) == set()
    assert await creators.is_starter(db, ids[4], ObjectId(c)) is True
    assert await creators.is_starter(db, ids[5], ObjectId(c)) is False
