"""Dec 2026 growth switches (app 2.3.83), each off by default:

offline_pack  today's short trending videos to download on Wi-Fi and watch with no data.
order_button  "Order on WhatsApp" on an approved business's posts.
momo_payouts  creator payouts to a mobile money network, marked paid with a reference.

Pressure points: switches off = 404 / no change; teens and long videos never in a pack;
a removed post leaves a cached pack; only approved businesses with a phone get Order;
scam words / links / numbers refused in the item; the number only comes out on a tap,
20 taps a day; at most 2 Order buttons per page; a blocked viewer gets nothing; payout
numbers must belong to the country and network; paid needs a transaction ID; the creator
sees network + reference."""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio


async def _on(db, *keys):
    await db.config.delete_many({})
    await db.config.insert_one({"features": {k: True for k in keys}})


# ---------------------------------------------------------------- offline_pack

@pytest.fixture
def cf(monkeypatch):
    from app.services import tv_cf, trending
    calls = {"enable": [], "status": []}

    def enable(uid):
        calls["enable"].append(uid)
        return {"ready": True, "pct": 100}

    def status(uid):
        calls["status"].append(uid)
        return {"ready": True, "pct": 100}
    monkeypatch.setattr(tv_cf, "enable_download", enable)
    monkeypatch.setattr(tv_cf, "download_status", status)
    state = {"ids": []}

    async def top(db, country=None, limit=40, **kw):
        return [{"_id": ObjectId(i)} for i in state["ids"]][:limit]
    monkeypatch.setattr(trending, "top", top)
    return calls, state


async def test_pack_off_is_404(client, db):
    await db.config.delete_many({})
    assert (await client.get("/api/v1/feed/offline-pack", params={"country": "UG"}, headers={"X-Device-Id": "phone-0001"})).status_code == 404


async def test_pack_picks_short_adult_videos_and_mp4s(client, db, cf):
    calls, state = cf
    await _on(db, "offline_pack")
    adult, _ = await make_user(db, username="amina")
    teen, _ = await make_user(db, username="teen", date_of_birth=datetime.utcnow() - timedelta(days=365 * 15))
    ok = await make_video(db, adult, duration=30)
    long = await make_video(db, adult, duration=300)
    young = await make_video(db, teen, duration=20)
    photo = await make_video(db, adult, duration=10, media_type="photo")
    state["ids"] = [ok, long, young, photo]
    r = await client.get("/api/v1/feed/offline-pack", params={"country": "UG"}, headers={"X-Device-Id": "phone-0001"})
    assert r.status_code == 200
    items = r.json()["items"]
    assert [i["id"] for i in items] == [ok]
    assert items[0]["url"].endswith("/downloads/default.mp4") and items[0]["user"]["username"] == "amina"
    assert len(calls["enable"]) == 1
    # cached pack: a removed post leaves at once, without asking Cloudflare again
    await db.offline_packs.update_one({}, {"$set": {"items": items * 10}})
    await db.videos.update_one({"_id": ObjectId(ok)}, {"$set": {"moderation": {"state": "removed"}}})
    assert (await client.get("/api/v1/feed/offline-pack", params={"country": "UG"}, headers={"X-Device-Id": "phone-0001"})).json()["items"] == []
    assert len(calls["enable"]) == 1


async def test_pack_not_ready_yet_is_left_out(client, db, cf, monkeypatch):
    from app.services import tv_cf
    calls, state = cf
    monkeypatch.setattr(tv_cf, "enable_download", lambda uid: {"ready": False, "pct": 10})
    await _on(db, "offline_pack")
    a, _ = await make_user(db)
    v = await make_video(db, a, duration=20)
    state["ids"] = [v]
    assert (await client.get("/api/v1/feed/offline-pack", params={"country": "KE"}, headers={"X-Device-Id": "phone-0001"})).json()["items"] == []
    assert (await db.videos.find_one({"_id": ObjectId(v)}))["offline_mp4"] == "asked"


# ---------------------------------------------------------------- order_button

async def _business(db, phone="+256 772 123 456", **extra):
    return await make_user(db, phone_number=phone, localization={"country": "UG"},
                           business={"state": "approved", "name": "Kitenge House", "category": "fashion"}, **extra)


async def test_order_off_404(client, db):
    await db.config.delete_many({})
    b, bh = await _business(db)
    v = await make_video(db, b)
    assert (await client.put(f"/api/v1/videos/{v}/order-button", headers=bh, json={"item": "Dress", "price": 5})).status_code == 404


async def test_order_set_show_tap(client, db):
    await _on(db, "business", "order_button")
    b, bh = await _business(db)
    v = await make_video(db, b)
    r = await client.put(f"/api/v1/videos/{v}/order-button", headers=bh, json={"item": "Kitenge dress", "price": 50000})
    assert r.status_code == 200 and r.json()["order"]["label"] == "UGX 50,000"
    owner = (await client.get(f"/api/v1/videos/{v}/order-button", headers=bh)).json()
    assert owner["allowed"] and owner["currency"] == "UGX" and owner["taps"] == 0
    feed = (await client.get("/api/v1/feed/", params={"authenticated": "false", "video_id": v})).json()
    row = next(x for x in feed if x["id"] == v)
    assert row["order"]["item"] == "Kitenge dress"
    assert "phone" not in str(row) and "772123456" not in str(row)         # never the number in the feed
    viewer, vh = await make_user(db)
    t = await client.post(f"/api/v1/videos/{v}/order", headers=vh)
    assert t.status_code == 200
    assert t.json()["url"].startswith("https://wa.me/256772123456?text=Hi%2C%20I%20saw%20your%20Kitenge%20dress")
    assert (await client.get(f"/api/v1/videos/{v}/order-button", headers=bh)).json()["taps"] == 1


async def test_order_rules(client, db):
    await _on(db, "business", "order_button")
    b, bh = await _business(db)
    v = await make_video(db, b)
    for bad in ({"item": "Quick loans", "price": 100}, {"item": "Dress www.x.com", "price": 100},
                {"item": "Call 0772123456", "price": 100}, {"item": "Dress", "price": 0}, {"item": "D", "price": 5}):
        assert (await client.put(f"/api/v1/videos/{v}/order-button", headers=bh, json=bad)).status_code == 422, bad
    plain, ph = await make_user(db, phone_number="+256700000000")
    pv = await make_video(db, plain)
    assert (await client.put(f"/api/v1/videos/{pv}/order-button", headers=ph, json={"item": "Dress", "price": 5})).status_code == 403
    # someone else's post
    assert (await client.put(f"/api/v1/videos/{pv}/order-button", headers=bh, json={"item": "Dress", "price": 5})).status_code == 404
    nophone, nh = await make_user(db, business={"state": "approved", "name": "X", "category": "food"})
    nv = await make_video(db, nophone)
    assert (await client.put(f"/api/v1/videos/{nv}/order-button", headers=nh, json={"item": "Rolex", "price": 5})).status_code == 400


async def test_order_paused_business_loses_buttons_and_blocked_viewer(client, db):
    await _on(db, "business", "order_button")
    viewer, vh = await make_user(db)
    b, bh = await _business(db, blocked_users=[ObjectId(viewer)])
    v = await make_video(db, b)
    await client.put(f"/api/v1/videos/{v}/order-button", headers=bh, json={"item": "Dress", "price": 9000})
    assert (await client.post(f"/api/v1/videos/{v}/order", headers=vh)).status_code == 404       # blocked
    await db.users.update_one({"_id": ObjectId(b)}, {"$set": {"business.state": "paused"}})
    other, oh = await make_user(db)
    assert (await client.post(f"/api/v1/videos/{v}/order", headers=oh)).status_code == 404
    feed = (await client.get("/api/v1/feed/", params={"authenticated": "false", "video_id": v})).json()
    assert next(x for x in feed if x["id"] == v)["order"] is None


async def test_order_taps_capped_and_page_cap(client, db):
    from app.services import order_button
    await _on(db, "business", "order_button")
    b, bh = await _business(db)
    v = await make_video(db, b)
    await client.put(f"/api/v1/videos/{v}/order-button", headers=bh, json={"item": "Dress", "price": 9000})
    _, vh = await make_user(db)
    for _ in range(order_button.ORDER_TAPS_PER_DAY):
        assert (await client.post(f"/api/v1/videos/{v}/order", headers=vh)).status_code == 200
    assert (await client.post(f"/api/v1/videos/{v}/order", headers=vh)).status_code == 429
    # page cap: 3 businesses, only 2 buttons
    docs = {}
    for i in range(3):
        bb, bbh = await _business(db, username=f"shop{i}")
        vv = await make_video(db, bb)
        await client.put(f"/api/v1/videos/{vv}/order-button", headers=bbh, json={"item": "Shoes", "price": 100})
        docs[vv] = await db.videos.find_one({"_id": ObjectId(vv)})
    assert len(await order_button.for_page(db, docs)) == 2


# ---------------------------------------------------------------- momo_payouts

async def test_momo_network_and_number_checked(client, db):
    await _on(db, "points", "earnings", "momo_payouts")
    a, h = await make_user(db)
    put = lambda body: client.put("/api/v1/points/payout-account", headers=h, json=body)
    assert (await put({"method": "mobile_money", "account": "0772123456", "country": "UG"})).status_code == 422   # no network
    assert (await put({"method": "mobile_money", "account": "0772123456", "country": "UG", "operator": "mpesa"})).status_code == 422
    assert (await put({"method": "mobile_money", "account": "+254712345678", "country": "UG", "operator": "mtn"})).status_code == 422
    r = await put({"method": "mobile_money", "account": "0772 123 456", "country": "UG", "operator": "mtn"})
    assert r.status_code == 200 and r.json()["operator"] == "mtn"
    acct = await db.payout_accounts.find_one({"_id": ObjectId(a)})
    assert acct["account"] == "256772123456"
    nets = (await client.get("/api/v1/points/momo-networks", params={"country": "KE"}, headers=h)).json()["networks"]
    assert [n["id"] for n in nets] == ["mpesa", "airtel"]


async def test_momo_paid_needs_ref_and_creator_sees_it(client, db, monkeypatch):
    from app.services import business, points
    pushes = []

    async def fake_notify(db_, uid, title, body, data=None):
        pushes.append(body)
    monkeypatch.setattr(business, "notify", fake_notify)
    await _on(db, "points", "earnings", "momo_payouts")
    _, ah = await make_user(db, user_type="admin")
    a, h = await make_user(db)
    await points._credit_cash(db, ObjectId(a), 2500)
    await client.put("/api/v1/points/payout-account", headers=h,
                     json={"method": "mobile_money", "account": "0712345678", "country": "KE", "operator": "mpesa"})
    pid = (await client.post("/api/v1/points/payouts", headers=h)).json()["id"]
    rows = (await client.get("/api/v1/admin/payouts", headers=ah)).json()
    assert rows[0]["payout_account"]["network"] == "M-Pesa" and rows[0]["payout_account"]["account"] == "254712345678"
    assert (await client.post(f"/api/v1/points/admin/payouts/{pid}/approve", headers=ah)).status_code == 422
    assert (await client.post(f"/api/v1/points/admin/payouts/{pid}/approve", headers=ah, json={"ref": "x"})).status_code == 422
    assert (await client.post(f"/api/v1/points/admin/payouts/{pid}/approve", headers=ah, json={"ref": "QFT7A1B2C3"})).status_code == 200
    assert pushes and "M-Pesa" in pushes[0] and "QFT7A1B2C3" in pushes[0]
    mine = await points._earnings(db, ObjectId(a))
    assert mine["payouts"][0] == {**mine["payouts"][0], "state": "approved", "ref": "QFT7A1B2C3", "network": "M-Pesa", "usd": 25.0}


async def test_momo_off_keeps_old_rules(client, db):
    await _on(db, "points", "earnings")
    a, h = await make_user(db)
    r = await client.put("/api/v1/points/payout-account", headers=h,
                         json={"method": "mobile_money", "account": "+256 700 000 001", "country": "UG"})
    assert r.status_code == 200 and "operator" not in r.json()


async def test_order_needs_sign_in_and_local_numbers_become_international(client, db):
    await _on(db, "business", "order_button")
    b, bh = await _business(db, phone="0772 123 456")
    v = await make_video(db, b)
    await client.put(f"/api/v1/videos/{v}/order-button", headers=bh, json={"item": "Dress", "price": 9000})
    r = await client.post(f"/api/v1/videos/{v}/order", params={"authenticated": "false"}, headers={"X-Device-Id": "fake-device-1234"})
    assert r.status_code == 401                                   # nobody farms numbers with fake phone ids
    _, vh = await make_user(db)
    assert (await client.post(f"/api/v1/videos/{v}/order", headers=vh)).json()["url"].startswith("https://wa.me/256772123456?")
    # a number that can't be made international: no button at all (it would open the wrong person)
    bad, bah = await _business(db, phone="12345")
    bv = await make_video(db, bad)
    assert (await client.put(f"/api/v1/videos/{bv}/order-button", headers=bah, json={"item": "Dress", "price": 9})).status_code == 400


async def test_momo_admin_warns_new_number_and_not_own_phone(client, db):
    from app.services import points
    await _on(db, "points", "earnings", "momo_payouts")
    _, ah = await make_user(db, user_type="admin")
    a, h = await make_user(db, phone_number="+256772000111")
    await points._credit_cash(db, ObjectId(a), 2500)
    await client.put("/api/v1/points/payout-account", headers=h,
                     json={"method": "mobile_money", "account": "0701 999 888", "country": "UG", "operator": "airtel"})
    await client.post("/api/v1/points/payouts", headers=h)
    w = (await client.get("/api/v1/admin/payouts", headers=ah)).json()[0]["warnings"]
    assert any("changed 0 day" in x for x in w) and any("isn't the account's phone" in x for x in w)
    # an old, own number: no warnings
    b, bh = await make_user(db, phone_number="+256772000222")
    await points._credit_cash(db, ObjectId(b), 2500)
    await client.put("/api/v1/points/payout-account", headers=bh,
                     json={"method": "mobile_money", "account": "0772 000 222", "country": "UG", "operator": "mtn"})
    await db.payout_accounts.update_one({"_id": ObjectId(b)}, {"$set": {"changed_at": datetime.utcnow() - timedelta(days=30)}})
    await client.post("/api/v1/points/payouts", headers=bh)
    rows = (await client.get("/api/v1/admin/payouts", headers=ah)).json()
    assert next(r for r in rows if r["user"]["id"] == b)["warnings"] == []


async def test_pack_daily_phone_cap(client, db, cf, monkeypatch):
    from app.services import offline_pack
    calls, state = cf
    monkeypatch.setattr(offline_pack, "DAILY_PHONES", 4)          # guests' share: 4 // 4 = 1
    await _on(db, "offline_pack")
    a, _ = await make_user(db)
    state["ids"] = [await make_video(db, a, duration=20)]
    get = lambda dev, h=None: client.get("/api/v1/feed/offline-pack", params={"country": "UG"},
                                         headers={"X-Device-Id": dev, **(h or {})})
    assert len((await get("phone-aaaa1")).json()["items"]) == 1
    guest2 = (await get("phone-aaaa2")).json()                       # made-up phone ids only get the guests' share
    assert guest2["items"] == [] and guest2["full"] is True
    people = [await make_user(db) for _ in range(4)]
    for _, h in people[:3]:
        assert len((await get("phone-real", h)).json()["items"]) == 1
    fifth = (await get("phone-real", people[3][1])).json()
    assert fifth["items"] == [] and fifth["full"] is True            # cap reached: no download, no Cloudflare minutes
    assert len((await get("phone-aaaa1")).json()["items"]) == 1      # a phone already in today keeps its pack
    assert (await get("x")).json()["items"] == []                    # no real phone id: nothing
