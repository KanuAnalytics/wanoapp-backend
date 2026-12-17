"""feed_mix: For You pages of 5 (what the app asks for) get their share of
fresh, trending, following and local posts, instead of none. Off = as before."""

import random
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import for_you
from tests.pressure.conftest import make_user, make_video
from tests.pressure.test_recombee_eu import _switch

pytestmark = pytest.mark.asyncio

OTHERS = ("fresh", "trending", "following", "local")


def _mix_viewer(want="mix"):
    while True:
        v = str(ObjectId())
        if for_you.variant_for(v) == want:
            return v


def _avg(n, **kw):
    rng = random.Random(7)
    tot = {}
    for _ in range(n):
        q = for_you._quotas(5, "mix", True, True, rng=rng, **kw)
        assert sum(q.values()) == 5
        for k, v in q.items():
            tot[k] = tot.get(k, 0) + v
    return {k: v / n for k, v in tot.items()}


async def test_FM1_off_a_page_of_5_is_all_personal_as_before():
    assert for_you._quotas(5, "mix", True, True) == {"fresh": 0, "trending": 0, "following": 0, "local": 0,
                                                    "personal": 5}


async def test_FM2_on_each_source_gets_its_share_on_average():
    a = _avg(20000, mix=True, follows=1)
    # 0.15/0.10/0.05/0.10 of 5 = 0.75/0.5/0.25/0.5; the cap trims a little
    assert 0.65 < a["fresh"] < 0.78 and 0.45 < a["trending"] < 0.55
    assert 0.2 < a["following"] < 0.3 and 0.42 < a["local"] < 0.55
    assert 2.9 < a["personal"] < 3.2


async def test_FM3_every_page_keeps_at_least_one_personal_pick():
    rng = random.Random(1)
    for _ in range(20000):
        q = for_you._quotas(5, "mix", True, True, mix=True, follows=50, rng=rng)
        assert q["personal"] >= 1 and min(q.values()) >= 0


async def test_FM4_following_5_or_more_gets_more_room():
    few, many = _avg(20000, mix=True, follows=4), _avg(20000, mix=True, follows=5)
    assert 0.2 < few["following"] < 0.3
    assert 0.65 < many["following"] < 0.78


async def test_FM5_no_follows_no_following_slot_no_city_no_local():
    rng = random.Random(2)
    for _ in range(2000):
        q = for_you._quotas(5, "mix", False, False, mix=True, follows=0, rng=rng)
        assert "following" not in q and "local" not in q


async def test_FM6_control_is_untouched():
    assert for_you._quotas(5, "control", True, True, mix=True, follows=9) == {"personal": 5}
    assert for_you._quotas(20, "control", True, True, mix=True, follows=9) == {"personal": 20}


async def test_FM7_big_pages_as_before_except_more_following():
    assert for_you._quotas(20, "mix", True, True) == for_you._quotas(20, "mix", True, True, mix=True, follows=1)
    assert for_you._quotas(20, "mix", True, True, mix=True, follows=5)["following"] == 3


async def test_FM8_tiny_pages_stay_personal():
    assert for_you._quotas(1, "mix", True, True, mix=True, follows=9) == {
        "fresh": 0, "trending": 0, "following": 0, "local": 0, "personal": 1}


async def _people(db, n_follow=6):
    me_id = None
    creators = []
    for i in range(n_follow):
        c, _ = await make_user(db)
        creators.append(c)
        for h in range(3):
            await make_video(db, c, created_at=datetime.now(timezone.utc) - timedelta(hours=h + i),
                             isReadyToStream=True)
    return creators


async def _personal_ids(db, n=40):
    out = []
    for _ in range(n):
        c, _ = await make_user(db)
        out.append(await make_video(db, c, isReadyToStream=True,
                                    created_at=datetime.now(timezone.utc) - timedelta(days=10)))
    return out


async def _pages(db, monkeypatch, viewer, current_user, n_pages=12):
    pool = await _personal_ids(db)

    async def fake_personal(*a, **k):
        return list(pool), "r1"

    monkeypatch.setattr(for_you, "_personal", fake_personal)
    srcs = []
    for _ in range(n_pages):
        page = await for_you.build_page(db, viewer=viewer, current_user=current_user, scenario="for-you",
                                        limit=5, next_recomm_id=None, featured=None)
        assert len(page.items) == 5
        srcs += [it["source"] for it in page.items]
    return srcs


async def test_FM9_on_people_you_follow_reach_the_feed(db, monkeypatch):
    creators = await _people(db)
    viewer = _mix_viewer()
    await make_user(db, _id=ObjectId(viewer), following=[ObjectId(c) for c in creators])
    await _switch(db, feed_mix=True)
    srcs = await _pages(db, monkeypatch, viewer, viewer)
    assert srcs.count("following") >= 3 and "personal" in srcs


async def test_FM10_off_people_you_follow_never_get_a_slot(db, monkeypatch):
    creators = await _people(db)
    viewer = _mix_viewer()
    await make_user(db, _id=ObjectId(viewer), following=[ObjectId(c) for c in creators])
    await _switch(db)
    srcs = await _pages(db, monkeypatch, viewer, viewer)
    assert srcs.count("following") == 0


async def test_FM11_guests_still_never_see_teen_or_unknown_age_creators(db, monkeypatch):
    teen, _ = await make_user(db, date_of_birth=datetime(2012, 1, 1))
    nobday, _ = await make_user(db, date_of_birth=None)
    for c in (teen, nobday):
        for _ in range(5):
            await make_video(db, c, isReadyToStream=True)
    await _switch(db, feed_mix=True)
    guest = "anon-" + _mix_viewer()[:20]
    monkeypatch.setattr(for_you, "variant_for", lambda v: "mix")
    pool = await _personal_ids(db)
    bad = {teen, nobday}

    async def fake_personal(*a, **k):
        return list(pool), "r1"

    monkeypatch.setattr(for_you, "_personal", fake_personal)
    for _ in range(8):
        page = await for_you.build_page(db, viewer=guest, current_user=None, scenario="for-you",
                                        limit=5, next_recomm_id=None, featured=None)
        assert not {it["creator_id"] for it in page.items} & bad


async def test_FM12_recombee_down_the_page_still_fills(db, monkeypatch):
    creators = await _people(db)
    viewer = _mix_viewer()
    await make_user(db, _id=ObjectId(viewer), following=[ObjectId(c) for c in creators])
    await _switch(db, feed_mix=True)

    async def down(*a, **k):
        return [], None

    monkeypatch.setattr(for_you, "_personal", down)
    page = await for_you.build_page(db, viewer=viewer, current_user=viewer, scenario="for-you",
                                    limit=5, next_recomm_id=None, featured=None)
    assert len(page.items) == 5


async def test_FM13_same_creator_rules_still_hold(db, monkeypatch):
    creators = await _people(db, n_follow=1)      # one creator, many posts
    for _ in range(10):
        await make_video(db, creators[0], isReadyToStream=True)
    viewer = _mix_viewer()
    await make_user(db, _id=ObjectId(viewer), following=[ObjectId(creators[0])])
    await _switch(db, feed_mix=True)
    pool = await _personal_ids(db)

    async def fake_personal(*a, **k):
        return list(pool), "r1"

    monkeypatch.setattr(for_you, "_personal", fake_personal)
    for _ in range(6):
        page = await for_you.build_page(db, viewer=viewer, current_user=viewer, scenario="for-you",
                                        limit=5, next_recomm_id=None, featured=None)
        cs = [it["creator_id"] for it in page.items]
        assert all(a != b for a, b in zip(cs, cs[1:]))
        assert max(cs.count(c) for c in cs) <= for_you.MAX_PER_CREATOR


async def test_FM14_guests_get_no_fresh_slots_when_on():
    rng = random.Random(3)
    for _ in range(3000):
        q = for_you._quotas(5, "mix", False, False, mix=True, rng=rng, guest=True)
        assert "fresh" not in q and q["personal"] >= 1
    # off: as before
    assert for_you._quotas(20, "mix", False, False, guest=True)["fresh"] == 3


async def _trending_country(db, monkeypatch, country, on):
    seen = {}

    async def fake_trending(db_, excluded, own, c=None):
        seen["country"] = c
        return []

    async def fake_personal(*a, **k):
        return [], None

    monkeypatch.setattr(for_you, "_trending", fake_trending)
    monkeypatch.setattr(for_you, "_personal", fake_personal)
    viewer = _mix_viewer()
    await make_user(db, _id=ObjectId(viewer), localization={"country": country})
    await _switch(db, **({"feed_mix": True} if on else {}))
    await for_you.build_page(db, viewer=viewer, current_user=viewer, scenario="for-you", limit=5,
                             next_recomm_id=None, featured=None)
    return seen.get("country")


async def test_FM15_diaspora_get_wano_wide_trending_when_on(db, monkeypatch):
    assert await _trending_country(db, monkeypatch, "gb", True) is None
    assert await _trending_country(db, monkeypatch, "us", False) == "us"


async def test_FM16_in_africa_trending_stays_country_first(db, monkeypatch):
    assert await _trending_country(db, monkeypatch, "ng", True) == "ng"
    assert await _trending_country(db, monkeypatch, "ug", True) == "ug"
