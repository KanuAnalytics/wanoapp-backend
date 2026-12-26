"""Randomized pressure test of the Dec 2026 launch switches, 100 rounds each.

Every round builds a new random world (people of every age, businesses paused and
live, posts long/short/removed/private/photo, trolls with fake phone ids, first-time
viewers, people who give up after one try) and checks the rules that must always hold:

- no request ever crashes (no 500);
- a business's phone number never appears in any feed, only after a signed-in tap;
- at most 20 Order taps a day per person, at most 2 Order buttons per page;
- a paused business, a removed post or a blocked viewer gets no Order;
- a no-data pack only holds public, live videos of 60 s or less by adults;
- fake phone ids can't use up the day's no-data packs meant for signed-in people;
- a challenge card: never on a new viewer's first page, at most 3 counted a day,
  'Not now' keeps it away, never shown to someone who already posted to it;
- mobile money numbers typed any way a person would type them come out right;
- item names with links, phone numbers or money words are refused.
"""

import random
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video
from app.services import challenge_card as cc, challenges as csvc, momo, order_button as ob, offline_pack as op

pytestmark = pytest.mark.asyncio
ROUNDS = range(100)


async def _on(db, *keys):
    await db.config.delete_many({})
    await db.config.insert_one({"features": {k: True for k in keys}})


def _no_500(r):
    assert r.status_code < 500, (r.status_code, r.text[:300])
    return r


# ------------------------------------------------------------ mobile money numbers

def _formats(rng, dial, national, keeps_zero):
    local = national if keeps_zero else "0" + national
    spaced = " ".join(national[i:i + 3] for i in range(0, len(national), 3))
    return [f"+{dial}{national}", f"+{dial} {spaced}", f"00{dial}{national}", local,
            f"{dial}{national}", f"+{dial}-{national[:3]}-{national[3:]}",
            f"({local[:4]}) {local[4:]}", f"+{dial} {local}"]          # last one: "+256 0772..." people really type


@pytest.mark.parametrize("seed", ROUNDS)
async def test_momo_numbers_any_format(seed):
    rng = random.Random(seed)
    for c, dial in momo.DIAL.items():
        n = momo.NATIONAL[c]
        keeps_zero = c in ("CI", "BJ")
        first = "0" + rng.choice("157") if keeps_zero else rng.choice("6789")     # CI/BJ: 01, 05, 07...
        national = first + "".join(rng.choice("0123456789") for _ in range(n - len(first)))
        for raw in _formats(rng, dial, national, keeps_zero):
            assert momo.normalize_number(c, raw) == dial + national, (c, raw)
        # wrong length / letters / another country's code never pass
        assert momo.normalize_number(c, national[:-1]) is None
        assert momo.normalize_number(c, national + "x") is None


# ------------------------------------------------------------ Order item names

BAD_ITEMS = ["Quick loans", "Sports betting tips", "Buy USDT here", "Dress at kitenge.com", "Shoes kitenge.co.ug",
             "Call 0772 123 456", "Whatsapp 0772-123-456", "Dress +256772123456", "Join fee", "shop @kitenge",
             "Bag http://x.ug", "Registration package", "Forex classes", "Visit www.shop.ke"]
GOOD_ITEMS = ["Kitenge dress", "Rolex (chapati roll)", "Hair braiding", "Size 42 shoes", "Mango juice 1L",
              "Gomesi, silk", "Smocha", "Boda helmet", "2 piece suit", "Hand-made basket"]


@pytest.mark.parametrize("seed", ROUNDS)
def test_order_item_rules(seed):
    rng = random.Random(seed)
    for bad in BAD_ITEMS:
        t = rng.choice([bad, bad.upper(), bad.lower(), f"  {bad}  ", bad.replace(" ", "  ")])
        with pytest.raises(Exception):
            ob.clean_item(t)
    for good in GOOD_ITEMS:
        assert ob.clean_item(rng.choice([good, good.lower(), f" {good} "])).lower() == good.lower()


# ------------------------------------------------------------ Order flow

@pytest.mark.parametrize("seed", ROUNDS)
async def test_order_world(client, db, seed):
    rng = random.Random(seed)
    await _on(db, "business", "order_button")
    phones = ["+256 772 123 456", "0772123456", "+254712345678", "0712 345 678", None, "123"]
    countries = ["UG", "KE", "TZ", "XX"]
    bizs = []
    for i in range(rng.randint(2, 4)):
        state = rng.choice(["approved", "approved", "approved", "paused", "declined"])
        phone = rng.choice(phones)
        uid, h = await make_user(db, phone_number=phone, localization={"country": rng.choice(countries)},
                                 business={"state": state, "name": f"Shop{i}", "category": "fashion"})
        vids = [await make_video(db, uid, privacy=rng.choice(["public", "public", "private"])) for _ in range(rng.randint(1, 3))]
        bizs.append((uid, h, vids, phone))
    viewers = [await make_user(db) for _ in range(3)]
    secret_bits = {"772123456", "712345678"}
    successes = {v[0]: 0 for v in viewers}
    for _ in range(rng.randint(25, 60)):
        uid, h, vids, phone = rng.choice(bizs)
        v = rng.choice(vids)
        act = rng.random()
        if act < 0.3:
            r = _no_500(await client.put(f"/api/v1/videos/{v}/order-button", headers=h,
                                         json={"item": rng.choice(GOOD_ITEMS + BAD_ITEMS), "price": rng.choice([5, 50000, 0, -1, 10**10])}))
        elif act < 0.35:
            _no_500(await client.delete(f"/api/v1/videos/{v}/order-button", headers=h))
        elif act < 0.4:
            await db.users.update_one({"_id": ObjectId(uid)}, {"$set": {"business.state": rng.choice(["approved", "paused"])}})
        elif act < 0.45:
            await db.videos.update_one({"_id": ObjectId(v)}, {"$set": {"moderation.state": rng.choice(["removed", "ok"])}})
        elif act < 0.5:
            viewer = rng.choice(viewers)
            await db.users.update_one({"_id": ObjectId(uid)}, {"$addToSet": {"blocked_users": ObjectId(viewer[0])}})
        elif act < 0.75:
            viewer = rng.choice(viewers)
            r = _no_500(await client.post(f"/api/v1/videos/{v}/order", headers=viewer[1]))
            if r.status_code == 200:
                successes[viewer[0]] += 1
                assert successes[viewer[0]] <= ob.ORDER_TAPS_PER_DAY
                u = await db.users.find_one({"_id": ObjectId(uid)})
                vd = await db.videos.find_one({"_id": ObjectId(v)})
                assert u["business"]["state"] == "approved"
                assert ObjectId(viewer[0]) not in (u.get("blocked_users") or [])
                assert (vd.get("moderation") or {}).get("state") != "removed" and vd.get("privacy") == "public"
                assert r.json()["url"].startswith("https://wa.me/")
            # guests never get a number
            g = _no_500(await client.post(f"/api/v1/videos/{v}/order"))
            assert g.status_code in (401, 403, 404)
        else:
            feed = _no_500(await client.get("/api/v1/feed/", params={"authenticated": "false"}))
            if feed.status_code == 200:
                body = feed.text
                assert not any(b in body for b in secret_bits), "phone number leaked into the feed"
                rows = feed.json()
                assert sum(1 for x in rows if x.get("order")) <= ob.PAGE_CAP


# ------------------------------------------------------------ no-data packs

@pytest.fixture
def cf(monkeypatch):
    from app.services import tv_cf, trending
    monkeypatch.setattr(tv_cf, "enable_download", lambda uid: {"ready": True, "pct": 100})
    monkeypatch.setattr(tv_cf, "download_status", lambda uid: {"ready": True, "pct": 100})
    state = {"ids": []}

    async def top(db, country=None, limit=40, **kw):
        return [{"_id": ObjectId(i)} for i in state["ids"]][:limit]
    monkeypatch.setattr(trending, "top", top)
    return state


@pytest.mark.parametrize("seed", ROUNDS)
async def test_offline_pack_world(client, db, cf, monkeypatch, seed):
    rng = random.Random(seed)
    monkeypatch.setattr(op, "DAILY_PHONES", 10)
    await _on(db, "offline_pack")
    ids = []
    for _ in range(rng.randint(5, 25)):
        age = rng.choice([30, 30, 20, 15, 13])
        uid, _ = await make_user(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * age + 10),
                                 is_active=rng.random() > 0.1)
        ids.append(await make_video(db, uid, duration=rng.choice([5, 30, 59, 60, 61, 300, None, -1, "x"]),
                                    media_type=rng.choice(["video", "video", "photo"]),
                                    privacy=rng.choice(["public", "public", "private"]),
                                    moderation={"state": rng.choice(["ok", "ok", "removed", "held"])}))
    cf["ids"] = ids
    users = [await make_user(db) for _ in range(5)]
    # a troll makes up phone ids first
    for i in range(rng.randint(0, 40)):
        _no_500(await client.get("/api/v1/feed/offline-pack", params={"country": "UG", "authenticated": "false"},
                                 headers={"X-Device-Id": f"fake-{seed}-{i:05d}"}))
    for uid, h in users:
        r = _no_500(await client.get("/api/v1/feed/offline-pack", params={"country": "UG"},
                                     headers={**h, "X-Device-Id": f"real-{uid}"}))
        assert r.status_code == 200
        body = r.json()
        assert not body.get("full"), "fake phone ids used up the day's packs before real people got one"
        for it in body["items"]:
            v = await db.videos.find_one({"_id": ObjectId(it["id"])})
            u = await db.users.find_one({"_id": v["creator_id"]})
            assert isinstance(v["duration"], (int, float)) and 0 < v["duration"] <= op.MAX_SECONDS
            assert v["media_type"] != "photo" and v["privacy"] == "public"
            assert (v.get("moderation") or {}).get("state") not in ("removed", "held")
            assert (datetime.utcnow() - u["date_of_birth"]).days >= 365 * 16
            assert it["url"].endswith("/downloads/default.mp4")
        assert len(body["items"]) <= op.PACK_SIZE
    day = datetime.utcnow().strftime("%Y-%m-%d")
    c = await db.offline_pack_daily.find_one({"_id": day}) or {}
    assert (c.get("phones") or 0) <= op.DAILY_PHONES


@pytest.mark.parametrize("seed", range(20))
async def test_offline_pack_small_country_does_not_rebuild_every_call(client, db, cf, monkeypatch, seed):
    """A country with fewer than 8 ready videos: the pack is still kept for a while,
    so one phone opening the app 50 times doesn't ask Cloudflare 50 times."""
    from app.services import tv_cf
    asks = []
    monkeypatch.setattr(tv_cf, "download_status", lambda uid: asks.append(uid) or {"ready": False, "pct": 5})
    monkeypatch.setattr(tv_cf, "enable_download", lambda uid: asks.append(uid) or {"ready": False, "pct": 5})
    await _on(db, "offline_pack")
    uid, h = await make_user(db)
    cf["ids"] = [await make_video(db, uid, duration=20) for _ in range(3)]
    for _ in range(50):
        _no_500(await client.get("/api/v1/feed/offline-pack", params={"country": "RW"}, headers={**h, "X-Device-Id": "phone-12345"}))
    assert len(asks) <= 6, f"asked Cloudflare {len(asks)} times for 50 opens"


# ------------------------------------------------------------ challenge cards

@pytest.mark.parametrize("seed", ROUNDS)
async def test_challenge_card_world(client, db, monkeypatch, seed):
    rng = random.Random(seed)
    monkeypatch.setattr(cc.random, "random", rng.random)
    monkeypatch.setattr(cc.random, "randint", rng.randint)
    monkeypatch.setattr(cc.random, "choice", rng.choice)
    await db.config.delete_many({})
    await db.config.insert_one({"features": {"challenges": True, "challenge_plus": True, "feed_challenge": True}})
    csvc.clear_info_cache()
    cc.clear_cache()
    now = datetime.utcnow()
    chs = []
    for i in range(rng.randint(1, 3)):
        kind = rng.choice(["live", "live", "upcoming", "ended", "early"])
        doc = {"hashtag": f"Dance{i}", "title": f"Dance {i}", "description": "x", "prize_points": 0,
               "starts_at": now - timedelta(hours=2) if kind != "upcoming" else now + timedelta(days=1),
               "ends_at": now + timedelta(days=5) if kind != "ended" else now - timedelta(hours=1)}
        if kind == "early":
            doc["ended_early_by"] = "admin"
        chs.append(((await db.challenges.insert_one(doc)).inserted_id, kind))
    live = {str(c) for c, k in chs if k == "live"}
    people = []
    for i in range(3):
        uid, h = await make_user(db)
        people.append(("u:" + uid, h, uid))
    for i in range(3):
        dev = f"device-{seed}-{i:04d}"
        people.append(("d:" + dev, {"X-Device-Id": dev}, None))
    seen_count = {p[0]: 0 for p in people}
    hidden = {p[0]: set() for p in people}
    joined = {p[0]: set() for p in people}
    for step in range(rng.randint(20, 50)):
        key, h, uid = rng.choice(people)
        page = rng.choice([1, 1, 2, 3, 7])
        params = {"tab": rng.choice(["for_you", "new", "trending", "bogus"]), "page": page}
        anon = {"authenticated": "false"} if uid is None else {}
        params.update(anon)
        first_time = not await db.challenge_cards.find_one({"_id": key})
        r = _no_500(await client.get("/api/v1/challenges/feed-card", params=params, headers=h))
        if r.status_code != 200:
            continue
        card = r.json().get("card")
        if card:
            assert card["id"] in live
            assert card["id"] not in hidden[key], "'Not now' card came back"
            assert card["id"] not in joined[key], "card shown to someone who already posted"
            assert not (first_time and page <= 1)
            assert seen_count[key] < cc.DAILY
            assert cc.FIRST_POS <= r.json()["position"] <= cc.LAST_POS
            what = rng.random()
            if what < 0.5:
                # reset the 3-minute gap so the daily limit itself is tested
                _no_500(await client.post(f"/api/v1/challenges/{card['id']}/card-seen", headers=h, params=anon))
                seen_count[key] += 1
                await db.challenge_cards.update_one({"_id": key}, {"$set": {"last_shown": now - timedelta(minutes=10)}})
            elif what < 0.7:
                _no_500(await client.post(f"/api/v1/challenges/{card['id']}/card-dismiss", headers=h, params=anon))
                hidden[key].add(card["id"])
            elif what < 0.85 and uid:
                c = await db.challenges.find_one({"_id": ObjectId(card["id"])})
                await make_video(db, uid, hashtags=[f"#{c['hashtag']}"])
                joined[key].add(card["id"])
        # a troll marks random cards seen from their own phone: only their own limit moves
        if rng.random() < 0.1:
            cid = rng.choice(chs)[0]
            _no_500(await client.post(f"/api/v1/challenges/{cid}/card-seen", headers={"X-Device-Id": f"troll-{seed}-x"}, params={"authenticated": "false"}))
        # make every viewer an "old" viewer sometimes, so page-1 rules are tested both ways
        if rng.random() < 0.2:
            await db.challenge_cards.update_one({"_id": key}, {"$set": {"first_seen": now - timedelta(days=3)}}, upsert=True)
