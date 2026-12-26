"""feed_cards (Dec 2026, app 2.3.83): Admin-made feed cards (Wano TV, announcements,
sponsors) and the Admin "How often" settings.

Pressure points (a troll, a first-timer, someone who gives up easily, an old app):
- apps that don't send `kinds` (before 2.3.83) never get these; switch off = challenges only;
  testers-only = testers only;
- only staff make cards; buttons only go inside Wano or to wanoafrica.com; pictures only from
  Wano's storage or Cloudflare; betting / loans / crypto / adult brands refused; 30 days max;
  at most 10 running;
- a sponsor card says Sponsored, stays in its countries and (if set) with known adults;
- a Wano TV card goes when its title is hidden; 16+/18+ titles only to known adults;
- a card for a creator stops when they're banned or deleted;
- 'Not now' hides that card; all kinds share one daily limit and one gap;
- "How often" is bounded, applies straight away, and challenge cards follow it too;
- a troll sending 'seen' for made-up cards gets 404s and can't inflate the numbers.
"""

import random
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video
from app.services import challenge_card as cc, challenges as csvc, feed_cards as fc

pytestmark = pytest.mark.asyncio
C = "/api/v1/challenges"
F = "/api/v1/feed-cards"
IMG = "https://wano-africadev.lon1.cdn.digitaloceanspaces.com/wanoafrica-dospaces-key/flyers/x.webp"
ALL_KINDS = "tv,note,sponsor"


@pytest.fixture(autouse=True)
def always(monkeypatch):
    monkeypatch.setattr(cc.random, "random", lambda: 0.0)
    monkeypatch.setattr(cc.random, "randint", lambda a, b: a)


async def _switches(db, on=True, testers=None, extra=None):
    await db.config.delete_many({})
    feats = {"challenges": True, "challenge_plus": True, "feed_challenge": True, **(extra or {})}
    doc = {"features": feats}
    if testers is not None:
        doc["features_testers_only"] = {"feed_cards": True}
        doc["feature_testers"] = testers
    elif on:
        feats["feed_cards"] = True
    await db.config.insert_one(doc)
    csvc.clear_info_cache()


async def _admin(db):
    return await make_user(db, user_type="admin")


def _body(**kw):
    now = datetime.utcnow()
    b = {"kind": "note", "title": "Watch without data", "body": "Save today's videos on Wi-Fi.", "cta": "Try it",
         "image": IMG, "target": {"type": "screen", "value": "no_data"},
         "starts_at": (now - timedelta(hours=1)).isoformat() + "Z", "ends_at": (now + timedelta(days=5)).isoformat() + "Z"}
    b.update(kw)
    return b


async def _make(client, ah, **kw):
    r = await client.post(f"{F}/admin", headers=ah, json=_body(**kw))
    assert r.status_code == 200, r.text
    return r.json()


async def _old(db, key):
    await db.challenge_cards.update_one({"_id": key}, {"$set": {"first_seen": datetime.utcnow() - timedelta(days=3)}}, upsert=True)


async def _ask(client, headers, kinds=ALL_KINDS, **params):
    p = {"tab": "for_you", "page": 3, **params}
    if kinds:
        p["kinds"] = kinds
    if "Authorization" not in headers:
        p["authenticated"] = "false"
    r = await client.get(f"{C}/feed-card", params=p, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


async def _viewer(db, **kw):
    uid, h = await make_user(db, localization={"country": "UG"}, **kw)
    await _old(db, f"u:{uid}")
    return uid, h


# ---------------------------------------------------------------- who gets them

async def test_old_app_and_switch_off_only_get_challenges(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    await _make(client, ah)
    uid, h = await _viewer(db)
    assert (await _ask(client, h))["kind"] == "note"
    assert (await _ask(client, h, kinds=None)) == {"card": None}           # an app before 2.3.83
    assert (await _ask(client, h, kinds="bogus,<script>")) == {"card": None}
    await _switches(db, on=False)
    assert (await _ask(client, h)) == {"card": None}                        # switch off: challenge cards only
    await db.challenges.insert_one({"hashtag": "dance", "title": "Dance", "description": "", "prize_points": 0,
                                    "starts_at": datetime.utcnow() - timedelta(hours=1), "ends_at": datetime.utcnow() + timedelta(days=3)})
    assert (await _ask(client, h))["kind"] == "challenge"


async def test_testers_only(client, db):
    _, ah = await _admin(db)
    tester, th = await _viewer(db)
    other, oh = await _viewer(db)
    await _switches(db, testers=[tester])
    await _make(client, ah)
    assert (await _ask(client, th))["kind"] == "note"
    assert (await _ask(client, oh)) == {"card": None}


async def test_card_shape_has_no_staff_fields(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    await _make(client, ah, kind="sponsor", sponsor={"name": "Kitenge House"}, title="New season prints",
                cta="See the shop", target={"type": "link", "value": "https://wanoafrica.com/kitenge"})
    _, h = await _viewer(db)
    out = await _ask(client, h)
    c = out["card"]
    assert out["kind"] == "sponsor" and c["sponsor"]["name"] == "Kitenge House"
    assert set(c) == {"id", "kind", "title", "body", "cta", "image", "target", "days_left", "sponsor"}
    assert "stats" not in str(out) and "created_by" not in str(out)
    assert cc.FIRST_POS <= out["position"] <= cc.LAST_POS


# ---------------------------------------------------------------- making cards

async def test_only_staff_make_cards(client, db):
    await _switches(db)
    _, h = await make_user(db)
    assert (await client.post(f"{F}/admin", headers=h, json=_body())).status_code == 403
    assert (await client.get(f"{F}/admin/all", headers=h)).status_code == 403
    assert (await client.put(f"{F}/admin-settings", headers=h, json={"daily": 8})).status_code == 403
    assert (await client.post(f"{F}/admin", json=_body())).status_code == 401


@pytest.mark.parametrize("bad", [
    {"kind": "popup"},
    {"title": "x"}, {"title": "x" * 61}, {"body": "y" * 161}, {"cta": ""},
    {"image": "http://wano-africadev.lon1.cdn.digitaloceanspaces.com/a.png"},
    {"image": "https://evil.example.com/a.png"}, {"image": "https://digitaloceanspaces.com.evil.io/a.png"},
    {"target": {"type": "link", "value": "https://evil.example.com"}},
    {"target": {"type": "link", "value": "http://wanoafrica.com/x"}},
    {"target": {"type": "link", "value": "https://wanoafrica.com.evil.io/x"}},
    {"target": {"type": "link", "value": "javascript:alert(1)"}},
    {"target": {"type": "screen", "value": "settings"}},
    {"target": {"type": "tv", "value": "not-an-id"}},
    {"target": {"type": "profile", "value": "@nobody_here"}},
    {"target": {"type": "url", "value": "https://wanoafrica.com"}},
    {"title": "Sports betting bonus"}, {"body": "Quick loans today"}, {"cta": "Buy crypto"},
    {"kind": "sponsor", "sponsor": {"name": "BetKing"}}, {"kind": "sponsor", "sponsor": {"name": "SportyBet"}},
    {"kind": "sponsor", "sponsor": {"name": "1xBet"}}, {"kind": "sponsor", "sponsor": {"name": "Betway Uganda"}},
    {"kind": "sponsor", "sponsor": {"name": "SportPesa"}}, {"title": "Win the jackpot"}, {"kind": "sponsor", "sponsor": {}},
    {"ends_at": (datetime.utcnow() + timedelta(days=40)).isoformat()},
    {"ends_at": (datetime.utcnow() - timedelta(days=1)).isoformat(), "starts_at": (datetime.utcnow() - timedelta(days=2)).isoformat()},
    {"starts_at": "tomorrow"},
    {"countries": ["Uganda"]}, {"countries": "UG"},
    {"kind": "tv", "target": {"type": "screen", "value": "wano_tv"}},
])
async def test_bad_cards_refused(client, db, bad):
    _, ah = await _admin(db)
    await _switches(db)
    r = await client.post(f"{F}/admin", headers=ah, json=_body(**bad))
    assert r.status_code == 422, (bad, r.status_code, r.text)


async def test_profile_target_never_a_minor(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    await make_user(db, username="teen_star", date_of_birth=datetime.utcnow() - timedelta(days=365 * 14))
    assert (await client.post(f"{F}/admin", headers=ah, json=_body(target={"type": "profile", "value": "@teen_star"}))).status_code == 422
    await make_user(db, username="banned_one", is_banned=True)
    assert (await client.post(f"{F}/admin", headers=ah, json=_body(target={"type": "profile", "value": "banned_one"}))).status_code == 422


async def test_at_most_ten_running(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    for i in range(fc.MAX_LIVE):
        await _make(client, ah, title=f"Card {i}")
    assert (await client.post(f"{F}/admin", headers=ah, json=_body(title="Eleventh"))).status_code == 409
    first = (await client.get(f"{F}/admin/all", headers=ah)).json()["cards"][0]
    assert (await client.post(f"{F}/admin/{first['id']}/end", headers=ah)).status_code == 200
    await _make(client, ah, title="Now fits")


# ---------------------------------------------------------------- serving rules

async def test_sponsor_countries_and_adults(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    await _make(client, ah, kind="sponsor", sponsor={"name": "Mama Mia Bar"}, countries=["KE"], adults_only=True)
    adult_ke, h1 = await make_user(db, localization={"country": "KE"}, date_of_birth=datetime(1990, 1, 1))
    teen_ke, h2 = await make_user(db, localization={"country": "KE"}, date_of_birth=datetime.utcnow() - timedelta(days=365 * 16 + 30))
    adult_ug, h3 = await make_user(db, localization={"country": "UG"}, date_of_birth=datetime(1990, 1, 1))
    for u in (adult_ke, teen_ke, adult_ug):
        await _old(db, f"u:{u}")
    assert (await _ask(client, h1))["kind"] == "sponsor"
    assert (await _ask(client, h2)) == {"card": None}          # 16 is not 18
    assert (await _ask(client, h3)) == {"card": None}          # wrong country
    await _old(db, "d:phone-guest-1")
    assert (await _ask(client, {"X-Device-Id": "phone-guest-1"})) == {"card": None}   # not signed in: not a known adult


async def test_tv_card_follows_its_title(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    tid = (await db.tv_titles.insert_one({"title": "Kampala Nights", "is_active": True, "age_rating": "13+",
                                          "poster": IMG})).inserted_id
    card = await _make(client, ah, kind="tv", image=None, title="Kampala Nights", cta="Watch on Wano TV",
                       target={"type": "tv", "value": str(tid)})
    assert card["image"] == IMG                                  # the poster, when none given
    _, h = await _viewer(db)
    assert (await _ask(client, h))["card"]["target"] == {"type": "tv", "value": str(tid)}
    await db.tv_titles.update_one({"_id": tid}, {"$set": {"is_active": False}})
    assert (await _ask(client, h)) == {"card": None}             # title hidden: the card goes too
    await db.tv_titles.update_one({"_id": tid}, {"$set": {"is_active": True, "age_rating": "18+"}})
    teen, th = await _viewer(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 15))
    assert (await _ask(client, th)) == {"card": None}            # 18+ film: never to a teen
    assert (await _ask(client, h))["kind"] == "tv"


async def test_creator_card_stops_when_they_are_banned(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    cid, _ = await make_user(db, username="amina_dance")
    await _make(client, ah, title="Meet Amina", target={"type": "profile", "value": "@amina_dance"})
    _, h = await _viewer(db)
    assert (await _ask(client, h))["card"]["target"]["username"] == "amina_dance"
    await db.users.update_one({"_id": ObjectId(cid)}, {"$set": {"is_banned": True}})
    assert (await _ask(client, h)) == {"card": None}


async def test_ended_upcoming_and_not_now(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    now = datetime.utcnow()
    await _make(client, ah, title="Later", starts_at=(now + timedelta(days=1)).isoformat(), ends_at=(now + timedelta(days=2)).isoformat())
    _, h = await _viewer(db)
    assert (await _ask(client, h)) == {"card": None}             # not started yet
    card = await _make(client, ah, title="Now")
    got = await _ask(client, h)
    assert got["card"]["id"] == card["id"]
    assert (await client.post(f"{F}/{card['id']}/dismiss", headers=h)).status_code == 200
    assert (await _ask(client, h)) == {"card": None}             # 'Not now'
    other = await _make(client, ah, title="Another")
    assert (await _ask(client, h))["card"]["id"] == other["id"]
    await client.post(f"{F}/admin/{other['id']}/end", headers=ah)
    assert (await _ask(client, h)) == {"card": None}             # ended early: gone at once


async def test_all_kinds_share_one_daily_limit_and_gap(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    card = await _make(client, ah, ends_at=(datetime.utcnow() + timedelta(days=1)).isoformat())   # ends first: picked first
    await db.challenges.insert_one({"hashtag": "dance", "title": "Dance", "description": "", "prize_points": 0,
                                    "starts_at": datetime.utcnow() - timedelta(hours=1), "ends_at": datetime.utcnow() + timedelta(days=3)})
    uid, h = await _viewer(db)
    key = f"u:{uid}"
    shown = 0
    for _ in range(10):
        got = await _ask(client, h)
        if not got.get("card"):
            break
        path = f"{F}/{got['card']['id']}/seen" if got["kind"] != "challenge" else f"{C}/{got['card']['id']}/card-seen"
        await client.post(path, headers=h)
        shown += 1
        # right after one: the gap holds the next back
        assert (await _ask(client, h)) == {"card": None}
        await db.challenge_cards.update_one({"_id": key}, {"$set": {"last_shown": datetime.utcnow() - timedelta(minutes=10)}})
    assert shown == 3                                             # the daily limit, whatever the kind
    assert (await db.feed_cards.find_one({"_id": ObjectId(card["id"])}))["stats"]["seen"] >= 1


async def test_trending_never_gets_other_kinds(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    await _make(client, ah)
    _, h = await _viewer(db)
    assert (await _ask(client, h, tab="trending")) == {"card": None}


# ---------------------------------------------------------------- how often

async def test_how_often_settings(client, db, monkeypatch):
    _, ah = await _admin(db)
    await _switches(db)
    await _make(client, ah)
    for bad in ({"daily": 99}, {"chance_pct": -1}, {"gap_minutes": 0}, {"daily": "3"}, {"daily": True}, {"surprise": 1}):
        assert (await client.put(f"{F}/admin-settings", headers=ah, json=bad)).status_code == 422, bad
    r = await client.put(f"{F}/admin-settings", headers=ah, json={"daily": 1, "first_pos": 9, "last_pos": 5})
    assert r.status_code == 200 and r.json()["daily"] == 1 and r.json()["last_pos"] == 9     # last never before first
    uid, h = await _viewer(db)
    got = await _ask(client, h)
    assert got["position"] == 9
    await client.post(f"{F}/{got['card']['id']}/seen", headers=h)
    await db.challenge_cards.update_one({"_id": f"u:{uid}"}, {"$set": {"last_shown": datetime.utcnow() - timedelta(hours=1)}})
    assert (await _ask(client, h)) == {"card": None}             # 1 a day now
    # chance 0 = no cards at all (challenges too)
    await client.put(f"{F}/admin-settings", headers=ah, json={"chance_pct": 0, "daily": 3})
    v2, h2 = await _viewer(db)
    assert (await _ask(client, h2)) == {"card": None}
    # the 'new viewer' wait comes from the settings too
    await client.put(f"{F}/admin-settings", headers=ah, json={"chance_pct": 33, "new_viewer_hours": 0})
    assert (await _ask(client, {"X-Device-Id": "phone-brand-new-1"}, page=1))["kind"] == "note"


async def test_settings_never_break_on_junk_in_the_database(db):
    await db.config.insert_one({"feed_card_settings": {"daily": "lots", "chance_pct": 500, "gap_minutes": None}})
    s = await fc.settings(db)
    assert s["daily"] == 3 and s["chance_pct"] == 60 and s["gap_minutes"] == 3


# ---------------------------------------------------------------- trolls

async def test_troll_cannot_inflate_numbers(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    card = await _make(client, ah)
    h = {"X-Device-Id": "troll-phone-01"}
    for _ in range(30):
        await client.post(f"{F}/{card['id']}/seen", headers=h, params={"authenticated": "false"})
        await client.post(f"{F}/{card['id']}/tap", headers=h, params={"authenticated": "false"})
    st = (await db.feed_cards.find_one({"_id": ObjectId(card["id"])}))["stats"]
    assert st["seen"] <= 3 and st["tap"] == 1
    assert (await client.post(f"{F}/{ObjectId()}/seen", headers=h, params={"authenticated": "false"})).status_code == 404
    assert (await client.post(f"{F}/nonsense/tap", headers=h, params={"authenticated": "false"})).status_code == 404
    await _switches(db, on=False)
    assert (await client.post(f"{F}/{card['id']}/seen", headers=h, params={"authenticated": "false"})).status_code == 404


@pytest.mark.parametrize("seed", range(100))
async def test_random_worlds(client, db, monkeypatch, seed):
    """100 random worlds: every card served is live, allowed for this viewer, not hidden,
    never on Trending, never to an old app, and never more than the daily limit."""
    rng = random.Random(seed)
    monkeypatch.setattr(cc.random, "random", rng.random)
    monkeypatch.setattr(cc.random, "randint", rng.randint)
    monkeypatch.setattr(cc.random, "choice", rng.choice)
    _, ah = await _admin(db)
    await _switches(db)
    daily = rng.randint(1, 4)
    await client.put(f"{F}/admin-settings", headers=ah, json={"daily": daily, "chance_pct": rng.choice([20, 40, 60])})
    tid = (await db.tv_titles.insert_one({"title": "Film", "is_active": True, "age_rating": rng.choice(["All", "13+", "16+", "18+"]),
                                          "poster": IMG})).inserted_id
    made = []
    for i in range(rng.randint(1, 5)):
        kind = rng.choice(["note", "sponsor", "tv"])
        kw = {"kind": kind, "title": f"Card {i}", "countries": rng.choice([[], ["UG"], ["KE"]]), "adults_only": rng.random() < 0.3}
        if kind == "sponsor":
            kw["sponsor"] = {"name": "Brand"}
        if kind == "tv":
            kw["target"] = {"type": "tv", "value": str(tid)}
        made.append(await _make(client, ah, **kw))
    if rng.random() < 0.3:
        await db.tv_titles.update_one({"_id": tid}, {"$set": {"is_active": False}})
    tv = await db.tv_titles.find_one({"_id": tid})
    by_id = {c["id"]: c for c in made}
    people = []
    for i in range(3):
        age = rng.choice([15, 17, 25])
        uid, h = await make_user(db, localization={"country": rng.choice(["UG", "KE"])},
                                 date_of_birth=datetime.utcnow() - timedelta(days=365 * age + 20))
        await _old(db, f"u:{uid}")
        people.append((uid, h, age))
    seen = {p[0]: 0 for p in people}
    hidden = {p[0]: set() for p in people}
    for _ in range(rng.randint(10, 30)):
        uid, h, age = rng.choice(people)
        tab = rng.choice(["for_you", "new", "trending"])
        old_app = rng.random() < 0.15
        got = await _ask(client, h, kinds=None if old_app else ALL_KINDS, tab=tab)
        c = got.get("card")
        if not c:
            continue
        assert seen[uid] < daily
        if got["kind"] == "challenge":
            continue
        assert not old_app and tab != "trending"
        src = by_id[c["id"]]
        u = await db.users.find_one({"_id": ObjectId(uid)})
        country = u["localization"]["country"]
        assert not src["countries"] or country in src["countries"]
        assert not src["adults_only"] or age >= 18
        assert c["id"] not in hidden[uid]
        if got["kind"] == "tv":
            assert tv["is_active"] and (age >= 18 or tv["age_rating"] in ("All", "13+"))
        what = rng.random()
        if what < 0.6:
            await client.post(f"{F}/{c['id']}/seen", headers=h)
            seen[uid] += 1
            await db.challenge_cards.update_one({"_id": f"u:{uid}"}, {"$set": {"last_shown": datetime.utcnow() - timedelta(hours=1)}})
        elif what < 0.8:
            await client.post(f"{F}/{c['id']}/dismiss", headers=h)
            hidden[uid].add(c["id"])


@pytest.mark.parametrize("ok", ["Better prices this week", "Alphabet soup", "Tibet tea house", "Bethel church choir",
                                "Elizabeth's salon", "Mabati roofing", "Betty's bakery"])
async def test_ordinary_words_with_bet_inside_are_fine(client, db, ok):
    _, ah = await _admin(db)
    await _switches(db)
    r = await client.post(f"{F}/admin", headers=ah, json=_body(kind="sponsor", sponsor={"name": ok}, title=ok))
    assert r.status_code == 200, (ok, r.text)


@pytest.mark.parametrize("brand,blocked", [("BetKing", True), ("SportyBet", True), ("1xBet", True), ("Betway", True),
                                           ("Bet9ja", True), ("Odibets", True), ("SportPesa", True), ("Alphabet Media", False),
                                           ("Better Homes", False), ("Tibet Foods", False), ("Bethel Choir", False)])
def test_one_blocked_list_everywhere(brand, blocked):
    from fastapi import HTTPException
    from app.services import blocked_words, challenges, order_button
    assert blocked_words.blocked(brand) is blocked
    # sponsored challenges
    if blocked:
        with pytest.raises(HTTPException):
            challenges.clean_sponsor({"name": brand, "prize": "A phone", "terms": "Top 3 win", "logo": IMG})
    # order buttons
    if blocked:
        with pytest.raises(HTTPException):
            order_button.clean_item(brand + " jersey")
    else:
        assert order_button.clean_item(brand + " jersey")


async def test_edit_keeps_numbers_and_rechecks_everything(client, db):
    _, ah = await _admin(db)
    await _switches(db)
    card = await _make(client, ah)
    await db.feed_cards.update_one({"_id": ObjectId(card["id"])}, {"$set": {"stats.seen": 7}})
    r = await client.put(f"{F}/admin/{card['id']}", headers=ah, json=_body(title="Watch with no data"))
    assert r.status_code == 200 and r.json()["title"] == "Watch with no data" and r.json()["stats"]["seen"] == 7
    assert (await client.put(f"{F}/admin/{card['id']}", headers=ah, json=_body(title="Casino night"))).status_code == 422
    assert (await client.put(f"{F}/admin/{card['id']}", headers=ah,
                             json=_body(target={"type": "link", "value": "https://evil.io"}))).status_code == 422
    await client.post(f"{F}/admin/{card['id']}/end", headers=ah)
    assert (await client.put(f"{F}/admin/{card['id']}", headers=ah, json=_body())).status_code == 404   # ended stays ended
    assert (await client.put(f"{F}/admin/nonsense", headers=ah, json=_body())).status_code == 404


async def test_emergency_stop_turns_them_off(client, db):
    from app.services import features
    _, ah = await _admin(db)
    await _switches(db)
    await _make(client, ah)
    _, h = await _viewer(db)
    assert (await _ask(client, h))["kind"] == "note"
    await features.all_off(db)
    r = await client.get(f"{C}/feed-card", params={"tab": "for_you", "page": 3, "kinds": ALL_KINDS}, headers=h)
    assert r.status_code == 404
