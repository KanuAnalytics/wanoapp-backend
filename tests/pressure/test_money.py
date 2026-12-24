"""How Wano makes money (Dec 2026): business accounts, the Business plan, Promote,
sponsored challenges. All behind switches that start off.

Attacks: switches off; teens, new or phoneless accounts applying; scam words
and phone numbers in a business name; ordering in a country with no prices;
promoting someone else's post or a held one; a fake or reused transaction ID;
paying for someone else's order; credit spent twice; old apps (no sponsored=1)
getting unlabelled ads; signed-out, first-day, under-18 viewers; ad flooding
(gap and per-day caps); the business seeing its own ad; "Not interested";
reach counted twice for one person; unused reach lost; jobs without an approved
business; betting brands sponsoring a challenge; sponsored challenges leaking
outside their countries."""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
B = "/api/v1/business"
OLD = datetime.utcnow() - timedelta(days=60)
ADULT = datetime.utcnow() - timedelta(days=365 * 30)
PRICES = {"UG": {"currency": "UGX", "pay_to": "MTN MoMo merchant 000000 (Wano app)",
                 "promote": [{"people": 1000, "price": 50000}, {"people": 5000, "price": 200000}],
                 "plan": {"price": 100000, "credit": 2000}}}


async def _on(db, **sw):
    await db.config.insert_one({"features": {k: True for k in sw}})


async def _person(db, **kw):
    extra = {"created_at": OLD, "phone_number": f"+2567{str(ObjectId())[-8:]}", "date_of_birth": ADULT, **kw}
    return await make_user(db, **extra)


async def _admin(db):
    return await make_user(db, user_type="admin", created_at=OLD)


async def _business(client, db, ah, **kw):
    uid, h = await _person(db, **kw)
    r = await client.post(f"{B}/apply", json={"name": "Mama Rosa Kitchen", "category": "food", "city": "Kampala"},
                          headers=h)
    assert r.status_code == 200, r.text
    assert (await client.post(f"{B}/admin/accounts/{uid}", json={"action": "approve"}, headers=ah)).status_code == 200
    return uid, h


async def _prices(client, ah, body=PRICES):
    r = await client.put(f"{B}/admin/prices", json=body, headers=ah)
    assert r.status_code == 200, r.text


async def _feed(client, h, sponsored=True):
    q = "&sponsored=true" if sponsored else ""
    return (await client.get(f"/api/v1/feed/v2?scenario=for-you&limit=5{q}", headers=h)).json()


async def _live_promo(client, db, ah, bh, vid, package=0):
    r = await client.post(f"{B}/promos", json={"video_id": vid, "package": package}, headers=bh)
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert (await client.post(f"{B}/admin/promos/{pid}/review", json={"action": "approve"}, headers=ah)).json()["state"] == "unpaid"
    assert (await client.post(f"{B}/promos/{pid}/paid", json={"reference": f"MP{str(ObjectId())[-10:]}"},
                              headers=bh)).status_code == 200
    assert (await client.post(f"{B}/admin/promos/{pid}/payment", json={"ok": True}, headers=ah)).json()["state"] == "live"
    from app.services import promote
    promote.clear_cache()
    return pid


# ------------------------------------------------------------------ accounts
async def test_m1_off_means_404(client, db):
    _, h = await _person(db)
    assert (await client.get(f"{B}/me", headers=h)).status_code == 404
    assert (await client.post(f"{B}/apply", json={"name": "Shop", "category": "food", "city": "Kampala"},
                              headers=h)).status_code == 404
    f = (await client.get("/api/v1/config/features")).json()
    for k in ("business", "promote", "challenge_sponsor"):
        assert f[k] is False


async def test_m2_who_can_apply_and_scam_names(client, db):
    await _on(db, business=1)
    body = {"name": "Mama Rosa Kitchen", "category": "food", "city": "Kampala"}
    _, teen = await _person(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 16))
    assert (await client.post(f"{B}/apply", json=body, headers=teen)).status_code == 403
    _, new = await _person(db, created_at=datetime.utcnow() - timedelta(days=2))
    assert (await client.post(f"{B}/apply", json=body, headers=new)).status_code == 403
    _, nophone = await _person(db, phone_number=None)
    me = (await client.get(f"{B}/me", headers=nophone)).json()
    assert me["can_apply"] is False and "phone number" in me["why_not"]
    _, ok = await _person(db)
    for name in ("Call 0772 123 456 now", "Send money first shop", "www.scam.com"):
        assert (await client.post(f"{B}/apply", json={**body, "name": name}, headers=ok)).status_code == 422, name
    assert (await client.post(f"{B}/apply", json={**body, "category": "betting"}, headers=ok)).status_code == 422
    r = await client.post(f"{B}/apply", json=body, headers=ok)
    assert r.status_code == 200 and r.json()["state"] == "waiting"


async def test_m3_admin_only_and_decline_waits_30_days(client, db):
    await _on(db, business=1)
    aid, ah = await _admin(db)
    uid, h = await _person(db)
    body = {"name": "Mama Rosa Kitchen", "category": "food", "city": "Kampala"}
    await client.post(f"{B}/apply", json=body, headers=h)
    assert (await client.get(f"{B}/admin", headers=h)).status_code == 403
    assert (await client.post(f"{B}/admin/accounts/{uid}", json={"action": "approve"}, headers=h)).status_code == 403
    rows = (await client.get(f"{B}/admin", headers=ah)).json()["accounts"]
    assert [r["user_id"] for r in rows] == [uid]
    await client.post(f"{B}/admin/accounts/{uid}", json={"action": "decline", "reason": "Not a real business"}, headers=ah)
    assert (await client.post(f"{B}/apply", json=body, headers=h)).status_code == 429


async def test_m4_prices_never_in_the_app_and_no_prices_no_sale(client, db):
    await _on(db, business=1, promote=1)
    _, ah = await _admin(db)
    uid, h = await _business(client, db, ah)
    vid = str(await make_video(db, uid))
    app_view = (await client.get(f"{B}/me", headers=h)).json()
    assert "prices" not in app_view and "orders" not in app_view
    assert (await client.post(f"{B}/promos", json={"video_id": vid, "package": 0}, headers=h)).status_code == 409
    assert (await client.post(f"{B}/plan", headers=h)).status_code == 409
    bad = {"UG": {"currency": "XXX", "pay_to": "x", "promote": []}}
    assert (await client.put(f"{B}/admin/prices", json=bad, headers=ah)).status_code == 422
    assert (await client.put(f"{B}/admin/prices", json={"UG": {**PRICES["UG"], "promote": [{"people": 10, "price": 1}]}},
                             headers=ah)).status_code == 422
    await _prices(client, ah)
    web = (await client.get(f"{B}/me?web=true", headers=h)).json()
    assert web["prices"]["promote"][0] == {"people": 1000, "price": 50000} and "MoMo" in web["prices"]["pay_to"]
    # Kenya has no prices: a Kenyan business can't buy.
    await db.users.update_one({"_id": ObjectId(uid)}, {"$set": {"business.country": "KE"}})
    assert (await client.post(f"{B}/promos", json={"video_id": vid, "package": 0}, headers=h)).status_code == 409


# ------------------------------------------------------------------ promote
async def test_m5_what_can_be_promoted(client, db):
    await _on(db, business=1, promote=1)
    _, ah = await _admin(db)
    await _prices(client, ah)
    uid, h = await _business(client, db, ah)
    other, _ = await _person(db)
    theirs = str(await make_video(db, other))
    held = str(await make_video(db, uid, moderation={"state": "held"}))
    private = str(await make_video(db, uid, privacy="private"))
    good = str(await make_video(db, uid))
    for v in (theirs, held, private):
        assert (await client.post(f"{B}/promos", json={"video_id": v, "package": 0}, headers=h)).status_code in (404, 409), v
    assert (await client.post(f"{B}/promos", json={"video_id": good, "package": 7}, headers=h)).status_code == 422
    _, plain = await _person(db)                      # not a business
    assert (await client.post(f"{B}/promos", json={"video_id": good, "package": 0}, headers=plain)).status_code == 403
    r = await client.post(f"{B}/promos", json={"video_id": good, "package": 0}, headers=h)
    assert r.status_code == 200 and r.json()["state"] == "review" and r.json()["price"] == 50000
    assert (await client.post(f"{B}/promos", json={"video_id": good, "package": 1}, headers=h)).status_code == 409
    # Can't pay before Wano approved it.
    pid = r.json()["id"]
    assert (await client.post(f"{B}/promos/{pid}/paid", json={"reference": "MP12345678"}, headers=h)).status_code == 404


async def test_m6_payment_references(client, db):
    await _on(db, business=1, promote=1)
    _, ah = await _admin(db)
    await _prices(client, ah)
    uid, h = await _business(client, db, ah)
    uid2, h2 = await _business(client, db, ah)
    v1, v2 = str(await make_video(db, uid)), str(await make_video(db, uid2))
    p1 = (await client.post(f"{B}/promos", json={"video_id": v1, "package": 0}, headers=h)).json()["id"]
    p2 = (await client.post(f"{B}/promos", json={"video_id": v2, "package": 0}, headers=h2)).json()["id"]
    for p in (p1, p2):
        await client.post(f"{B}/admin/promos/{p}/review", json={"action": "approve"}, headers=ah)
    assert (await client.post(f"{B}/promos/{p1}/paid", json={"reference": "x"}, headers=h)).status_code == 422
    assert (await client.post(f"{B}/promos/{p1}/paid", json={"reference": "MP111222333"}, headers=h2)).status_code == 404
    assert (await client.post(f"{B}/promos/{p1}/paid", json={"reference": "MP111222333"}, headers=h)).status_code == 200
    # The same transaction ID can't pay for a second thing.
    assert (await client.post(f"{B}/promos/{p2}/paid", json={"reference": "MP111222333"}, headers=h2)).status_code == 409
    # Staff can't find the money: back to unpaid; twice and the account pauses.
    await client.post(f"{B}/admin/promos/{p1}/payment", json={"ok": False}, headers=ah)
    assert (await db.promos.find_one({"_id": ObjectId(p1)}))["state"] == "unpaid"
    await client.post(f"{B}/promos/{p1}/paid", json={"reference": "MP999888777"}, headers=h)
    await client.post(f"{B}/admin/promos/{p1}/payment", json={"ok": False}, headers=ah)
    assert (await db.users.find_one({"_id": ObjectId(uid)}))["business"]["state"] == "paused"
    assert (await client.post(f"{B}/promos", json={"video_id": str(await make_video(db, uid)), "package": 0},
                              headers=h)).status_code == 403


async def test_m7_delivery_rules(client, db):
    await _on(db, business=1, promote=1)
    _, ah = await _admin(db)
    await _prices(client, ah)
    biz_id, bh = await _business(client, db, ah)
    creators = [await _person(db) for _ in range(8)]
    for cid, _ in creators:
        for _ in range(3):
            await make_video(db, cid)
    vid = str(await make_video(db, biz_id))
    pid = await _live_promo(client, db, ah, bh, vid)

    _, viewer = await _person(db)
    page = await _feed(client, viewer)
    spon = [v for v in page if v.get("sponsor")]
    assert len(spon) == 1 and spon[0]["id"] == vid and spon[0]["why"].startswith("Sponsored")
    assert page[0]["id"] != vid and spon[0]["nudge_ok"] is False
    # Gap: the next page right away has none.
    assert not [v for v in await _feed(client, viewer) if v.get("sponsor")]

    # Old apps (no sponsored=1) never get one.
    _, old_app = await _person(db)
    assert not [v for v in await _feed(client, old_app, sponsored=False) if v.get("sponsor")]
    # First day on Wano, under 18, another country, the business itself: none.
    _, newbie = await _person(db, created_at=datetime.utcnow() - timedelta(hours=3))
    _, teen = await _person(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 15))
    _, kenyan = await _person(db, localization={"country": "ke"})
    for h in (newbie, teen, kenyan, bh):
        assert not [v for v in await _feed(client, h) if v.get("sponsor")]
    # Signed out: none.
    out = (await client.get("/api/v1/feed/v2?scenario=for-you&limit=5&sponsored=true&authenticated=false",
                             headers={"X-Device-Id": "dev-guest-1"})).json()
    assert isinstance(out, list), out
    assert not [v for v in out if v.get("sponsor")]
    # One person counts once toward the reach.
    p = await db.promos.find_one({"_id": ObjectId(pid)})
    assert p["reached"] == 1
    # Not interested: hidden for 30 days.
    _, v2 = await _person(db)
    assert (await client.post(f"{B}/promos/{pid}/not-interested", headers=v2)).status_code == 200
    assert not [v for v in await _feed(client, v2) if v.get("sponsor")]


async def test_m8_alcohol_only_known_adults(client, db):
    await _on(db, business=1, promote=1)
    _, ah = await _admin(db)
    await _prices(client, ah)
    uid, h = await _person(db)
    await client.post(f"{B}/apply", json={"name": "Nile Bar", "category": "drinks", "city": "Kampala"}, headers=h)
    await client.post(f"{B}/admin/accounts/{uid}", json={"action": "approve"}, headers=ah)
    for _ in range(4):
        c, _ = await _person(db)
        await make_video(db, c)
        await make_video(db, c)
    vid = str(await make_video(db, uid))
    await _live_promo(client, db, ah, h, vid)
    _, nobday = await _person(db, date_of_birth=None)
    assert not [v for v in await _feed(client, nobday) if v.get("sponsor")]
    _, adult = await _person(db)
    assert [v for v in await _feed(client, adult) if v.get("sponsor")]


async def test_m9_unused_reach_becomes_credit_and_credit_spends_once(client, db):
    await _on(db, business=1, promote=1)
    _, ah = await _admin(db)
    await _prices(client, ah)
    uid, h = await _business(client, db, ah)
    vid = str(await make_video(db, uid))
    pid = await _live_promo(client, db, ah, h, vid)
    await db.promos.update_one({"_id": ObjectId(pid)}, {"$set": {"reached": 300,
                                                                "ends_at": datetime.utcnow() - timedelta(minutes=1)}})
    me = (await client.get(f"{B}/me", headers=h)).json()
    assert me["credit"] == 700
    assert [p for p in me["promos"] if p["id"] == pid][0]["state"] == "ended"
    # 700 isn't enough for 1,000 with credit.
    v2 = str(await make_video(db, uid))
    assert (await client.post(f"{B}/promos", json={"video_id": v2, "package": 0, "with_credit": True},
                              headers=h)).status_code == 409
    await db.users.update_one({"_id": ObjectId(uid)}, {"$set": {"business.credit": 1500}})
    r = await client.post(f"{B}/promos", json={"video_id": v2, "package": 0, "with_credit": True}, headers=h)
    assert r.json()["price"] is None
    p2 = r.json()["id"]
    r = await client.post(f"{B}/admin/promos/{p2}/review", json={"action": "approve"}, headers=ah)
    assert r.json()["state"] == "live"
    assert (await db.users.find_one({"_id": ObjectId(uid)}))["business"]["credit"] == 500


async def test_m10_plan_order_and_jobs(client, db):
    await _on(db, business=1, hire=1)
    _, ah = await _admin(db)
    await _prices(client, ah)
    _, plain = await _person(db)
    job = {"text": "Film a 30 second video of my restaurant's lunch rush in Ntinda", "pay": 50000, "currency": "UGX"}
    r = await client.post("/api/v1/hire/jobs", json=job, headers=plain)
    assert r.status_code == 403 and "business account" in r.json()["detail"]
    uid, h = await _business(client, db, ah)
    assert (await client.post("/api/v1/hire/jobs", json=job, headers=h)).status_code == 201      # first one free
    r = await client.post("/api/v1/hire/jobs", json=job, headers=h)
    assert r.status_code == 403 and "Business plan" in r.json()["detail"]
    o = (await client.post(f"{B}/plan", headers=h)).json()
    assert o["price"] == 100000 and o["state"] == "unpaid"
    # Staff can't confirm before the business says it paid.
    assert (await client.post(f"{B}/admin/orders/{o['id']}", json={"ok": True}, headers=ah)).status_code == 409
    await client.post(f"{B}/orders/{o['id']}/paid", json={"reference": "MP55554444"}, headers=h)
    assert (await client.post(f"{B}/admin/orders/{o['id']}", json={"ok": True}, headers=ah)).json()["state"] == "paid"
    assert (await client.post(f"{B}/admin/orders/{o['id']}", json={"ok": True}, headers=ah)).status_code == 409
    me = (await client.get(f"{B}/me", headers=h)).json()
    assert me["plan_active"] is True and me["credit"] == 2000
    assert (await client.post("/api/v1/hire/jobs", json=job, headers=h)).status_code == 201


# ------------------------------------------------------------------ sponsored challenges
async def test_m11_sponsored_challenges(client, db):
    await _on(db, challenges=1, challenge_sponsor=1)
    _, ah = await _admin(db)
    now = datetime.utcnow()
    ch = {"hashtag": "MyKampalaMorning", "title": "My Kampala morning", "starts_at": (now - timedelta(hours=1)).isoformat(),
          "ends_at": (now + timedelta(days=5)).isoformat()}
    r = await client.post("/api/v1/challenges", json=ch, headers=ah)
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    bad = {"name": "SuperBet", "prize": "Top 3 win free bets", "terms": "SuperBet pays the winners within 7 days."}
    assert (await client.put(f"/api/v1/challenges/{cid}/sponsor", json=bad, headers=ah)).status_code == 422
    sp = {"name": "Fresh Juice Co", "prize": "Top 3 win UGX 200,000 airtime",
          "terms": "Fresh Juice Co pays the winners within 7 days of the end.", "countries": ["ug"]}
    _, user = await _person(db)
    assert (await client.put(f"/api/v1/challenges/{cid}/sponsor", json=sp, headers=user)).status_code == 403
    assert (await client.put(f"/api/v1/challenges/{cid}/sponsor", json=sp, headers=ah)).status_code == 200
    lst = (await client.get("/api/v1/challenges", headers=user)).json()
    assert lst[0]["sponsor"]["name"] == "Fresh Juice Co" and "airtime" in lst[0]["sponsor"]["prize"]
    _, kenyan = await _person(db, localization={"country": "ke"})
    assert (await client.get("/api/v1/challenges", headers=kenyan)).json() == []
    assert (await client.get("/api/v1/challenges?authenticated=false")).json() == []          # signed out: no country


async def test_m12_business_label_on_profile(client, db):
    await _on(db, business=1)
    _, ah = await _admin(db)
    uid, h = await _business(client, db, ah)
    _, viewer = await _person(db)
    prof = (await client.get(f"/api/v1/users/{uid}/complete", headers=viewer)).json()
    assert prof["business"] == {"name": "Mama Rosa Kitchen", "category": "Food & restaurants"}
    await client.post(f"{B}/admin/accounts/{uid}", json={"action": "pause", "reason": "x"}, headers=ah)
    assert (await client.get(f"/api/v1/users/{uid}/complete", headers=viewer)).json().get("business") is None
