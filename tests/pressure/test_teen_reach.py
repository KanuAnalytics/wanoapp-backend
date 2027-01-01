"""Under-16 creators and discovery (switch "teen_reach", Jan 2027), like TikTok:
their videos stay out of For You, New, Trending and the New bubble for strangers;
people who follow them, and they themselves, still see them; profiles unchanged.
Also: a birthday given at sign-up must be 13+, and a refused phone can't retry at once.
And (always on): the New bubble shows signed-out viewers only 16+ creators."""
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video
from tests.pressure.test_for_you import _feed, ago, mix_on, rb  # noqa: F401

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def fresh_cache():
    from app.services import guest_safe, teen_reach
    guest_safe.forget()
    teen_reach.forget()
    yield
    guest_safe.forget()
    teen_reach.forget()


async def _switch(db, on=True):
    from app.services import teen_reach
    teen_reach.forget()
    await db.config.update_one({}, {"$set": {"features.teen_reach": on}}, upsert=True)


def _years_ago(y, extra_days=0):
    return datetime.utcnow() - timedelta(days=round(y * 365.25) + extra_days)


async def _people(db):
    adult, _ = await make_user(db, date_of_birth=datetime(1995, 5, 5))
    teen, teen_h = await make_user(db, date_of_birth=_years_ago(14.5))
    unknown, _ = await make_user(db, date_of_birth=None)
    return adult, teen, teen_h, unknown


async def _posts(db, creators, n=4):
    return {c: [await make_video(db, c, created_at=ago(days=1 + i), views_count=500, isReadyToStream=True)
                for i in range(n)] for c in creators}


# ------------------------------------------------------------------ the rule itself

def test_TR1_rule_edges():
    from app.services import teen_reach
    now = datetime(2027, 6, 15)
    assert teen_reach.young({"date_of_birth": datetime(2012, 1, 1)}, now)          # 15
    assert not teen_reach.young({"date_of_birth": datetime(2011, 6, 15)}, now)     # 16 today
    assert teen_reach.young({"date_of_birth": datetime(2011, 6, 16)}, now)         # 16 tomorrow
    assert not teen_reach.young({"date_of_birth": None}, now)                      # unknown = adult
    assert not teen_reach.young({"date_of_birth": datetime(2025, 1, 1)}, now)      # impossible date
    assert not teen_reach.young({"date_of_birth": "2012-01-01"}, now)              # junk
    assert not teen_reach.young(None, now)


async def test_TR2_off_by_default_nothing_changes(client, db, rb):
    from app.services import teen_reach
    adult, teen, _, unknown = await _people(db)
    assert await teen_reach.among(db, [teen]) == set()
    assert await teen_reach.all_young(db) == []
    ids = await _posts(db, [adult, teen, unknown], n=3)
    rb.pool = [v for c in (teen, adult) for v in ids[c]]
    _, h = await make_user(db)
    r = await _feed(client, {**h, "X-Device-Id": "tr2"}, limit=20)
    assert teen in {v["creator_id"] for v in r.json()}
    r = await client.get("/api/v1/feed/?limit=30", headers=h)
    assert teen in {v["creator_id"] for v in r.json()}


# ------------------------------------------------------------------ For You

async def test_TR3_for_you_strangers_dont_get_teens(client, db, rb):
    adult, teen, _, unknown = await _people(db)
    await _switch(db)
    ids = await _posts(db, [adult, teen, unknown], n=4)
    rb.pool = [v for c in (teen, unknown, adult) for v in ids[c]]
    _, h = await make_user(db)
    r = await _feed(client, {**h, "X-Device-Id": "tr3"}, limit=20)
    assert r.status_code == 200, r.text
    got = {v["creator_id"] for v in r.json()}
    assert teen not in got and adult in got and unknown in got, got


async def test_TR4_for_you_followers_and_self_still_get_teens(client, db, rb):
    adult, teen, teen_h, _ = await _people(db)
    await _switch(db)
    ids = await _posts(db, [adult, teen], n=4)
    rb.pool = [v for c in (teen, adult) for v in ids[c]]
    _, fan = await make_user(db, following=[ObjectId(teen)])
    r = await _feed(client, {**fan, "X-Device-Id": "tr4"}, limit=20)
    assert teen in {v["creator_id"] for v in r.json()}
    # A teen's own For You isn't emptied of their own posts by this rule.
    r = await _feed(client, {**teen_h, "X-Device-Id": "tr4b"}, limit=20)
    assert r.status_code == 200, r.text


async def test_TR5_for_you_fallback_never_refills_with_teens(client, db, rb):
    """Only teen posts exist besides one adult's: the popular backup mustn't bring them back."""
    adult, teen, _, _ = await _people(db)
    await _switch(db)
    await _posts(db, [teen], n=12)
    await _posts(db, [adult], n=1)
    rb.pool = []
    _, h = await make_user(db)
    r = await _feed(client, {**h, "X-Device-Id": "tr5"}, limit=20)
    assert r.status_code == 200, r.text
    assert teen not in {v["creator_id"] for v in r.json()}


# ------------------------------------------------------------------ New tab (both paging styles) and bubble

async def test_TR6_new_tab_strangers_followers_profile(client, db):
    adult, teen, _, _ = await _people(db)
    await _switch(db)
    await _posts(db, [adult, teen], n=3)
    _, h = await make_user(db)
    r = await client.get("/api/v1/feed/?limit=30", headers=h)
    assert r.status_code == 200, r.text
    got = {v["creator_id"] for v in r.json()}
    assert teen not in got and adult in got, got
    r = await client.get("/api/v1/feed/?limit=30&cursor=start", headers=h)
    assert r.status_code == 200, r.text
    assert teen not in {v["creator_id"] for v in r.json()}
    _, fan = await make_user(db, following=[ObjectId(teen)])
    r = await client.get("/api/v1/feed/?limit=30", headers=fan)
    assert teen in {v["creator_id"] for v in r.json()}
    # The teen's profile still shows everything to a signed-in stranger.
    r = await client.get(f"/api/v1/feed/?user_id={teen}", headers=h)
    assert len(r.json()) == 3


async def test_TR7_new_bubble_counts_only_what_new_shows(client, db):
    adult, teen, _, _ = await _people(db)
    await _switch(db)
    first = await make_video(db, adult, created_at=ago(hours=5), isReadyToStream=True)
    for i in range(3):
        await make_video(db, teen, created_at=ago(hours=1, minutes=i), isReadyToStream=True)
    _, h = await make_user(db)
    r = await client.get(f"/api/v1/feed/new-count?since={first}", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 0, body
    assert all(c["id"] != teen for c in body.get("creators") or [])


async def test_TR8_guest_bubble_never_shows_under_16_faces(client, db):
    """Always on (the Dec 14 rule for signed-out viewers), switch or not."""
    adult, teen, _, unknown = await _people(db)
    first = await make_video(db, adult, created_at=ago(hours=5), isReadyToStream=True)
    await make_video(db, teen, created_at=ago(hours=1), isReadyToStream=True)
    await make_video(db, unknown, created_at=ago(hours=2), isReadyToStream=True)
    await make_video(db, adult, created_at=ago(hours=3), isReadyToStream=True)
    r = await client.get(f"/api/v1/feed/new-count?since={first}&authenticated=false")
    assert r.status_code == 200, r.text
    ids = {c["id"] for c in r.json().get("creators") or []}
    assert teen not in ids and unknown not in ids, ids


# ------------------------------------------------------------------ Trending

async def test_TR9_trending_leaves_out_teens(client, db, rb):
    from app.services import trending
    adult, teen, _, _ = await _people(db)
    await _switch(db)
    t = await make_video(db, teen, created_at=ago(hours=2), isReadyToStream=True)
    a = await make_video(db, adult, created_at=ago(hours=3), isReadyToStream=True)
    viewers = [await make_user(db) for _ in range(6)]
    for vid in (t, a):
        for _, vh in viewers:
            await client.post(f"/api/v1/videos/{vid}/watch", headers=vh, json={"portion": 1})
            await client.post(f"/api/v1/videos/{vid}/like", headers=vh)
    from app.services.metrics_service import metrics_buffer
    flush = getattr(metrics_buffer, "flush", None)
    if flush:
        await flush()
    trending.clear_cache()
    _, h = await make_user(db)
    r = await client.get("/api/v1/feed/trending", headers=h)
    assert r.status_code == 200, r.text
    assert t not in [v["id"] for v in r.json()]


# ------------------------------------------------------------------ sign-up birthday

async def _verified(client, monkeypatch, addr):
    from app.api.v1 import auth

    async def fake_send(to_email, username=None):
        return True, "111222"
    monkeypatch.setattr(auth.email_service, "send_registration_otp", fake_send)
    await client.post("/api/v1/auth/request-registration-otp", json={"email": addr})
    r = await client.post("/api/v1/auth/verify-registration-otp", json={"email": addr, "otp": "111222"})
    assert r.status_code == 200, r.text


def _form(name, addr, dob=None):
    body = {"username": name, "email": addr, "password": "Password1", "display_name": name.title(),
            "localization": {"country": "ng"}}
    if dob:
        body["date_of_birth"] = dob
    return body


async def test_TR10_signup_under_13_refused_and_phone_locked(client, db, monkeypatch):
    await _verified(client, monkeypatch, "kid@example.com")
    young = (datetime.utcnow() - timedelta(days=365 * 11)).strftime("%Y-%m-%dT00:00:00")
    r = await client.post("/api/v1/auth/register", json=_form("kidone", "kid@example.com", young),
                          headers={"X-Device-Id": "kidphone"})
    assert r.status_code == 400 and "13 or older" in r.text, r.text
    assert await db.users.count_documents({"username": "kidone"}) == 0
    # Same phone, a different (adult) year straight away: still refused.
    r = await client.post("/api/v1/auth/register", json=_form("kidtwo", "kid@example.com", "1990-01-01T00:00:00"),
                          headers={"X-Device-Id": "kidphone"})
    assert r.status_code == 400, r.text
    # Another phone isn't affected.
    r = await client.post("/api/v1/auth/register", json=_form("grownup", "kid@example.com", "1990-01-01T00:00:00"),
                          headers={"X-Device-Id": "otherphone"})
    assert r.status_code == 200, r.text
    u = await db.users.find_one({"username": "grownup"})
    assert u["date_of_birth"] == datetime(1990, 1, 1)


async def test_TR11_signup_birthday_saved_and_old_apps_unchanged(client, db, monkeypatch):
    await _verified(client, monkeypatch, "teen@example.com")
    dob = (datetime.utcnow() - timedelta(days=round(14 * 365.25))).strftime("%Y-%m-%dT15:30:00Z")
    r = await client.post("/api/v1/auth/register", json=_form("teenone", "teen@example.com", dob),
                          headers={"X-Device-Id": "tphone"})
    assert r.status_code == 200, r.text
    u = await db.users.find_one({"username": "teenone"})
    assert u["date_of_birth"].hour == 0 and u["date_of_birth"].tzinfo is None
    # Apps that send no birthday sign up as before.
    await _verified(client, monkeypatch, "old@example.com")
    r = await client.post("/api/v1/auth/register", json=_form("oldapp", "old@example.com"))
    assert r.status_code == 200, r.text


async def test_TR12_signup_impossible_birthday_refused(client, db, monkeypatch):
    await _verified(client, monkeypatch, "odd@example.com")
    r = await client.post("/api/v1/auth/register", json=_form("oddone", "odd@example.com", "1880-01-01T00:00:00"))
    assert r.status_code == 400, r.text
    r = await client.post("/api/v1/auth/register", json=_form("oddtwo", "odd@example.com",
                          (datetime.utcnow() + timedelta(days=30)).strftime("%Y-%m-%dT00:00:00")))
    assert r.status_code == 400, r.text


# ------------------------------------------------------------------ replies and duets

async def test_TR13_no_replies_or_duets_on_under_16_videos(client, db):
    from tests.pressure.test_engagement import _post
    adult, teen, teen_h, _ = await _people(db)
    t = await make_video(db, teen)
    a = await make_video(db, adult)
    _, h = await make_user(db)
    # Off: as before.
    r = await _post(client, h, reply_to=t, reply_type="duet")
    assert r.status_code == 201, r.text
    await _switch(db)
    for kind in ("reply", "duet"):
        r = await _post(client, h, reply_to=t, reply_type=kind)
        assert r.status_code == 403 and "aren't available" in r.text, r.text
        assert "16" not in r.text
    # Followers too (like TikTok), but the teen can reply to their own video, and adults' videos are fine.
    _, fan = await make_user(db, following=[ObjectId(teen)])
    assert (await _post(client, fan, reply_to=t)).status_code == 403
    assert (await _post(client, teen_h, reply_to=t)).status_code == 201
    assert (await _post(client, h, reply_to=a, reply_type="duet")).status_code == 201
