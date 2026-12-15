"""Show me (app/services/show_me.py): ask a place or a creator, vote, claim,
answer, and every asker and voter told. Attacks: switch off, minors asked or
filming, unknown birthdays, blocked people, creep requests (homes, bodies,
private details), links and porn words, fake votes from new accounts, double
votes, WhatsApp vote floods, answering with someone else's or a hidden post,
claims that lapse, requests to creators who turned them off."""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
S = "/api/v1/show-me"
KUMI, NGORA, SOROTI, KAMPALA, NAIROBI = "o4534154091", "g227843", "g226234", "o773119937", "g184745"
OLD = datetime.utcnow() - timedelta(days=60)


async def _on(db, on=True):
    await db.config.insert_one({"features": {"show_me": on}})


async def _person(db, area=None, **kw):
    extra = {"created_at": OLD, "phone_number": f"+2567{ObjectId().__str__()[-8:]}", **kw}
    if area:
        extra["area"] = {"id": area, "at": OLD}
    return await make_user(db, **extra)


async def _ask(client, h, text="Show us a wedding dance rehearsal", **kw):
    return await client.post(f"{S}/requests", json={"text": text, **kw}, headers=h)


async def _age(db, rid, days):
    await db.show_me.update_one({"_id": ObjectId(rid)}, {"$set": {"created_at": datetime.utcnow() - timedelta(days=days)}})


async def test_sm1_off_means_404(client, db):
    _, h = await _person(db)
    assert (await _ask(client, h, place_id=KUMI)).status_code == 404
    assert (await client.get(f"{S}/inbox", headers=h)).status_code == 404
    assert (await client.get(f"{S}/public/{ObjectId()}")).status_code == 404
    f = (await client.get("/api/v1/config/features")).json()
    assert f["show_me"] is False


async def test_sm2_place_request_reaches_local_then_widens(client, db):
    await _on(db)
    _, asker = await _person(db, area=KAMPALA)
    _, local = await _person(db, area=NGORA)       # ~18 km from Kumi
    _, region = await _person(db, area=SOROTI)     # ~45 km
    _, country = await _person(db, area=KAMPALA)   # ~170 km
    _, abroad = await _person(db, area=NAIROBI)
    r = await _ask(client, asker, place_id=KUMI)
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert r.json()["to"] == "Kumi" and r.json()["waiting"] == 1

    async def sees(h):
        return rid in [x["id"] for x in (await client.get(f"{S}/inbox", headers=h)).json()["requests"]]

    assert await sees(local) and not await sees(region) and not await sees(country) and not await sees(abroad)
    await _age(db, rid, 3.1)
    assert await sees(region) and not await sees(country)
    await _age(db, rid, 6.1)
    assert await sees(country) and not await sees(abroad)
    await _age(db, rid, 9.1)
    assert await sees(abroad)
    await _age(db, rid, 14.1)
    await db.show_me.update_one({"_id": ObjectId(rid)}, {"$set": {"expires_at": datetime.utcnow() - timedelta(minutes=1)}})
    assert not await sees(local)


async def test_sm3_minors_and_unknown_birthdays_never_asked_or_filming(client, db):
    await _on(db)
    _, asker = await _person(db)
    teen, teen_h = await _person(db, area=KUMI, date_of_birth=datetime.utcnow() - timedelta(days=365 * 16))
    nobday, nob_h = await _person(db, area=KUMI, date_of_birth=None)
    for target in (teen, nobday):
        r = await _ask(client, asker, creator_id=target)
        assert r.status_code == 403, r.text
    rid = (await _ask(client, asker, place_id=KUMI)).json()["id"]
    for h in (teen_h, nob_h):
        inbox = (await client.get(f"{S}/inbox", headers=h)).json()
        assert inbox["requests"] == [] and inbox["can_take"] is False
        assert (await client.post(f"{S}/requests/{rid}/claim", headers=h)).status_code == 403


async def test_sm4_creep_requests_refused(client, db):
    await _on(db)
    _, h = await _person(db)
    c, _ = await _person(db)
    bad = ["Where does she live in Kumi?", "Show me your bedroom", "film her body please", "show me naked dancing",
           "What is your phone number", "Show me school girls dancing", "Show me nudes", "see www.spam.com for more",
           "show me in the shower", "s e x y dance for me"]
    for t in bad:
        r = await _ask(client, h, text=t, creator_id=c)
        assert r.status_code == 422, (t, r.text)
    assert await db.show_me.count_documents({}) == 0
    r = await _ask(client, h, text="Show me how you cook atap with your mum", creator_id=c)
    assert r.status_code == 201


async def test_sm5_blocked_and_switched_off_creators(client, db):
    await _on(db)
    me, h = await _person(db)
    c, ch = await _person(db)
    await db.users.update_one({"_id": ObjectId(c)}, {"$addToSet": {"blocked_users": ObjectId(me)}})
    assert (await _ask(client, h, creator_id=c)).status_code == 403
    c2, c2h = await _person(db)
    await client.put(f"{S}/settings", json={"allow_requests": False}, headers=c2h)
    assert (await _ask(client, h, creator_id=c2)).status_code == 403
    assert (await _ask(client, h, creator_id=me)).status_code == 403   # not yourself


async def test_sm6_fake_votes_do_not_count_and_no_double_votes(client, db):
    await _on(db)
    _, h = await _person(db)
    c, _ = await _person(db)
    rid = (await _ask(client, h, creator_id=c)).json()["id"]
    _, old = await _person(db)
    _, fresh = await _person(db, created_at=datetime.utcnow() - timedelta(days=1))
    _, nophone = await _person(db, phone_number=None)
    for v in (old, fresh, nophone):
        assert (await client.post(f"{S}/requests/{rid}/vote", headers=v)).status_code == 200
    again = (await client.post(f"{S}/requests/{rid}/vote", headers=old)).json()
    assert again["changed"] is False
    doc = await db.show_me.find_one({"_id": ObjectId(rid)})
    assert doc["votes_counted"] == 1 and doc["votes_all"] == 3
    assert again["waiting"] == 2 and again["voted"] is True
    assert (await client.post(f"{S}/requests/{rid}/vote", headers=h)).status_code == 409   # own request
    await client.delete(f"{S}/requests/{rid}/vote", headers=old)
    await client.delete(f"{S}/requests/{rid}/vote", headers=old)
    doc = await db.show_me.find_one({"_id": ObjectId(rid)})
    assert doc["votes_counted"] == 0 and doc["votes_all"] == 2


async def test_sm7_new_accounts_wait_for_review(client, db):
    await _on(db)
    _, h = await _person(db, created_at=datetime.utcnow() - timedelta(days=2))
    _, local = await _person(db, area=KUMI)
    r = (await _ask(client, h, place_id=KUMI)).json()
    assert r["in_review"] is True
    assert (await client.get(f"{S}/inbox", headers=local)).json()["requests"] == []
    _, admin = await _person(db, user_type="admin")
    view = (await client.get(f"{S}/admin", headers=admin)).json()
    assert r["id"] in view["review_ids"]
    assert (await client.post(f"{S}/admin/{r['id']}", json={"action": "approve"}, headers=admin)).status_code == 200
    assert [x["id"] for x in (await client.get(f"{S}/inbox", headers=local)).json()["requests"]] == [r["id"]]


async def test_sm8_answer_tells_everyone_once(client, db, monkeypatch):
    await _on(db)
    pushed = []

    async def fake(token, body, data, title):
        pushed.append((token, data["type"]))
    from app.services import growth_notifications as g
    monkeypatch.setattr(g, "_send_one", fake)
    asker, ah = await _person(db, expo_push_tokens=["ExponentPushToken[a]"], area=KAMPALA)
    voter, vh = await _person(db, expo_push_tokens=["ExponentPushToken[v]"])
    c, ch = await _person(db, area=KUMI)
    rid = (await _ask(client, ah, place_id=KUMI, show_name=True)).json()["id"]
    await client.post(f"{S}/requests/{rid}/vote", headers=vh)
    claimed = (await client.post(f"{S}/requests/{rid}/claim", headers=ch)).json()
    assert claimed["claimed_by_me"] is True and claimed["ask_permission"] is True     # a wedding
    vid = await make_video(db, c)
    r = await client.post(f"{S}/requests/{rid}/answer", json={"video_id": vid}, headers=ch)
    assert r.status_code == 200, r.text
    assert r.json()["told"] == 2 and r.json()["banner"]["asked_from"] == "Kampala"
    assert sorted(pushed) == [("ExponentPushToken[a]", "show_me_answer"), ("ExponentPushToken[v]", "show_me_answer")]
    again = await client.post(f"{S}/requests/{rid}/answer", json={"video_id": vid}, headers=ch)
    assert again.json()["told"] == 0 and len(pushed) == 2
    mine = (await client.get(f"{S}/answers", headers=vh)).json()
    assert mine["unseen"] == 1 and mine["answers"][0]["video_id"] == vid
    await client.post(f"{S}/answers/{vid}/seen", headers=vh)
    assert (await client.get(f"{S}/answers", headers=vh)).json()["unseen"] == 0
    v = await db.videos.find_one({"_id": ObjectId(vid)})
    assert v["show_me"]["request_id"] == rid


async def test_sm9_cannot_answer_with_others_or_hidden_posts(client, db):
    await _on(db)
    _, ah = await _person(db)
    c, ch = await _person(db, area=KUMI)
    other, _ = await _person(db, area=KUMI)
    rid = (await _ask(client, ah, place_id=KUMI)).json()["id"]
    theirs = await make_video(db, other)
    private = await make_video(db, c, privacy="private")
    held = await make_video(db, c, moderation={"state": "held"})
    for v in (theirs, private, held, str(ObjectId())):
        r = await client.post(f"{S}/requests/{rid}/answer", json={"video_id": v}, headers=ch)
        assert r.status_code == 404, v
    _, far = await _person(db, area=NAIROBI)
    mine = await make_video(db, (await db.users.find_one({"area.id": NAIROBI}))["_id"])
    assert (await client.post(f"{S}/requests/{rid}/answer", json={"video_id": mine}, headers=far)).status_code == 404


async def test_sm10_asker_name_only_if_allowed_and_16_plus(client, db):
    await _on(db)
    c, ch = await _person(db, area=KUMI)
    _, teen = await _person(db, area=KAMPALA, date_of_birth=datetime.utcnow() - timedelta(days=365 * 15))
    _, quiet = await _person(db, area=KAMPALA)
    for h, name in ((teen, True), (quiet, False)):
        rid = (await _ask(client, h, place_id=KUMI, show_name=name)).json()["id"]
        vid = await make_video(db, c)
        b = (await client.post(f"{S}/requests/{rid}/answer", json={"video_id": vid}, headers=ch)).json()["banner"]
        assert b["asked_by"] is None and b["asked_from"] is None


async def test_sm11_web_votes_no_account_kept_apart_and_limited(client, db):
    await _on(db)
    _, h = await _person(db)
    c, _ = await _person(db)
    rid = (await _ask(client, h, creator_id=c)).json()["id"]
    page = (await client.get(f"{S}/public/{rid}")).json()
    assert page["to"] == "a creator" and "asked_by" not in page and page["waiting"] == 1
    r = await client.post(f"{S}/public/{rid}/vote", json={"who": "browser-aaaa1111"})
    r2 = await client.post(f"{S}/public/{rid}/vote", json={"who": "browser-aaaa1111"})
    assert r.json()["waiting"] == 2 and r2.json()["waiting"] == 2
    codes = [(await client.post(f"{S}/public/{rid}/vote", json={"who": "flooder-0000"})).status_code for _ in range(25)]
    assert 429 in codes
    doc = await db.show_me.find_one({"_id": ObjectId(rid)})
    assert doc["votes_counted"] == 0


async def test_sm12_creator_controls_dismiss_report(client, db):
    await _on(db)
    _, ah = await _person(db)
    c, ch = await _person(db)
    rid = (await _ask(client, ah, creator_id=c)).json()["id"]
    assert [x["id"] for x in (await client.get(f"{S}/inbox", headers=ch)).json()["requests"]] == [rid]
    await client.post(f"{S}/requests/{rid}/report", json={"reason": "harassment"}, headers=ch)
    assert (await client.get(f"{S}/inbox", headers=ch)).json()["requests"] == []
    assert (await db.show_me.find_one({"_id": ObjectId(rid)}))["hidden"] is True
    assert (await client.get(f"{S}/public/{rid}")).status_code == 404


async def test_sm13_daily_limit_and_similar_first(client, db):
    await _on(db)
    _, h = await _person(db)
    texts = ["Kumi market at dawn", "Atap cooking", "Ekiriakiria dance rehearsal", "Sunday choir", "Fishing on the lake"]
    for t in texts:
        assert (await _ask(client, h, text=t, place_id=KUMI)).status_code == 201
    assert (await _ask(client, h, text="One more please", place_id=KUMI)).status_code == 429
    _, other = await _person(db)
    got = (await client.get(f"{S}/requests", params={"place_id": KUMI, "q": "dance rehearsal"}, headers=other)).json()
    assert got["requests"][0]["text"] == "Ekiriakiria dance rehearsal"


async def test_sm14_claim_lapses_after_72_hours(client, db):
    await _on(db)
    _, ah = await _person(db)
    c, ch = await _person(db, area=KUMI)
    rid = (await _ask(client, ah, place_id=KUMI, text="Show me Kumi market")).json()["id"]
    await client.post(f"{S}/requests/{rid}/claim", headers=ch)
    await db.show_me.update_one({"_id": ObjectId(rid)}, {"$set": {"claims.0.at": datetime.utcnow() - timedelta(hours=73)}})
    item = (await client.get(f"{S}/inbox", headers=ch)).json()["requests"][0]
    assert item["state"] == "open" and item["claimed_by_me"] is False


async def test_sm15_bad_input(client, db):
    await _on(db)
    _, h = await _person(db)
    assert (await _ask(client, h, place_id=KUMI, creator_id=str(ObjectId()))).status_code == 422
    assert (await _ask(client, h)).status_code == 422
    assert (await _ask(client, h, place_id="nowhere")).status_code == 404
    assert (await _ask(client, h, text="x" * 250, place_id=KUMI)).status_code == 422
    assert (await _ask(client, h, text=123, place_id=KUMI)).status_code == 422
    assert (await client.post(f"{S}/requests/not-an-id/vote", headers=h)).status_code == 404
    assert (await client.post(f"{S}/requests", json={"text": "hi there", "place_id": KUMI, "x": 1}, headers=h)).status_code == 422


async def test_sm16_whatsapp_page_no_names_vote_without_scripts(client, db):
    from tests.pressure.test_show_me import _on as on_
    assert (await client.get(f"/ask/{ObjectId()}")).status_code in (404, 410, 200)
    await on_(db)
    _, h = await _person(db, display_name="Aisha Secret")
    rid = (await _ask(client, h, place_id=KUMI, show_name=True)).json()["id"]
    page = await client.get(f"/ask/{rid}", headers={"user-agent": "Mozilla/5.0 (Linux; Android 14)"})
    assert page.status_code == 200
    assert "Aisha" not in page.text and "Kumi" in page.text and "<script" not in page.text
    assert "form-action 'self'" in page.headers["content-security-policy"]
    v = await client.post(f"/ask/{rid}/vote", headers={"user-agent": "UA-1", "x-forwarded-for": "41.1.1.1"})
    assert v.status_code == 303 and v.headers["location"].endswith("?voted=1")
    await client.post(f"/ask/{rid}/vote", headers={"user-agent": "UA-1", "x-forwarded-for": "41.1.1.1"})
    doc = await db.show_me.find_one({"_id": ObjectId(rid)})
    assert doc["web_votes"] == 1 and doc["votes_counted"] == 0
    assert "1 person" not in (await client.get(f"/ask/{rid}")).text   # now 2 waiting
    await db.config.insert_one({"features": {"show_me": False}})
    gone = await client.get(f"/ask/{rid}")
    assert "Aisha" not in gone.text and "wedding" not in gone.text


async def test_sm17_perf_hosts_and_open_parts(client, db):
    await db.config.insert_one({"features": {"perf": True}})
    body = {"events": [{"name": "video_start", "ms": 900, "host": "cf_stream"},
                       {"name": "open_load", "ms": 400}, {"name": "open_feed", "ms": 300},
                       {"name": "open_video", "ms": 1200, "host": "do_cdn"},
                       {"name": "feed_load", "ms": 100, "host": "do_cdn"}], "tz": "Africa/Lagos", "net": "cellular"}
    r = await client.post("/api/v1/perf", json=body)
    assert r.status_code == 200 and r.json()["recorded"] == 7
    metrics = {d["metric"] async for d in db.perf_daily.find({})}
    assert {"video_start@cf_stream", "open_video@do_cdn", "open_load", "open_feed"} <= metrics
    assert "feed_load@do_cdn" not in metrics
    bad = await client.post("/api/v1/perf", json={"events": [{"name": "video_start", "ms": 1, "host": "evil.com"}]})
    assert bad.status_code == 422


async def test_sm18_answer_line_in_feeds_only_with_switch(client, db):
    c, ch = await _person(db, area=KUMI)
    _, ah = await _person(db, area=KAMPALA)
    await _on(db)
    rid = (await _ask(client, ah, place_id=KUMI, show_name=True)).json()["id"]
    vid = await make_video(db, c)
    await client.post(f"{S}/requests/{rid}/answer", json={"video_id": vid}, headers=ch)
    _, viewer = await _person(db)
    feed = (await client.get("/api/v1/feed/", params={"user_id": c}, headers=viewer)).json()
    item = [v for v in feed if v["id"] == vid][0]
    assert item["show_me"]["asked_from"] == "Kampala" and item["show_me"]["waiting"] == 1
    await db.config.insert_one({"features": {"show_me": False}})
    feed = (await client.get("/api/v1/feed/", params={"user_id": c}, headers=viewer)).json()
    assert [v for v in feed if v["id"] == vid][0]["show_me"] is None
