""""mix_plus" (Dec 2026): a test inside the For You mix with more trending posts
and Wano Picks and fewer personal picks, measured against the plain mix."""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video
from tests.pressure.test_for_you import _feed, _world, ago, mix_on, rb  # noqa: F401  (fixtures)

pytestmark = pytest.mark.asyncio


def _viewer_in(variant):
    from app.services.for_you import variant_for
    for i in range(5000):
        if variant_for(f"dev{i}") == variant:
            return f"dev{i}"
    raise AssertionError("no viewer found")


async def test_split_inside_the_mix(monkeypatch):
    from app.core.config import settings
    from app.services.for_you import variant_for
    monkeypatch.setattr(settings, "FOR_YOU_PLUS_ROLLOUT", 50)
    got = [variant_for(f"user{i}") for i in range(4000)]
    assert set(got) == {"mix", "mix_plus"}
    assert 1800 < got.count("mix_plus") < 2200
    # Turning the test off puts everyone back on the plain mix; the old feed stays off.
    monkeypatch.setattr(settings, "FOR_YOU_PLUS_ROLLOUT", 0)
    assert {variant_for(f"user{i}") for i in range(500)} == {"mix"}
    # The control group still works if the mix rollout is lowered again.
    monkeypatch.setattr(settings, "FOR_YOU_MIX_ROLLOUT", 0)
    assert {variant_for(f"user{i}") for i in range(200)} == {"control"}


async def test_mix_plus_page_has_fewer_personal_picks():
    from app.services.for_you import _quotas
    plain = _quotas(20, "mix", follows_anyone=True, mix=True, follows=1)
    plus = _quotas(20, "mix_plus", follows_anyone=True, mix=True, follows=1)
    assert plus["trending"] == 5 and plus["picks"] == 2 and plus["fresh"] == 2
    assert plain["trending"] == 2 and "picks" not in plain and plain["fresh"] == 3
    assert plus["personal"] < plain["personal"]
    assert sum(plus.values()) == sum(plain.values()) == 20
    # Small pages still keep one personal pick so Recombee keeps learning.
    for _ in range(50):
        assert _quotas(5, "mix_plus", follows_anyone=True, mix=True)["personal"] >= 1


async def test_mix_plus_shows_wano_picks_and_mix_does_not(client, db, rb):
    ids, *_ = await _world(db)
    rb.pool = ids
    creator, _ = await make_user(db)
    picked = await make_video(db, creator, created_at=ago(days=3), views_count=50, isReadyToStream=True)
    now = datetime.utcnow()
    await db.picks.insert_one({"video_id": ObjectId(picked), "creator_id": ObjectId(creator), "active": True,
                               "at": now, "until": now + timedelta(days=7)})
    plus = (await _feed(client, {"X-Device-Id": _viewer_in("mix_plus")}, authenticated="false", limit=20)).json()
    assert {v["variant"] for v in plus} == {"mix_plus"}
    assert any(v["id"] == picked and v["source"] == "picks" for v in plus), [(v["id"], v["source"]) for v in plus]
    plain = (await _feed(client, {"X-Device-Id": _viewer_in("mix")}, authenticated="false", limit=20)).json()
    assert {v["variant"] for v in plain} == {"mix"}
    assert all(v["source"] != "picks" for v in plain)


async def test_an_ended_pick_and_your_own_pick_stay_out(client, db, rb):
    ids, *_ = await _world(db)
    rb.pool = ids
    me, h = await make_user(db)
    mine = await make_video(db, me, created_at=ago(days=2), isReadyToStream=True)
    other, _ = await make_user(db)
    old = await make_video(db, other, created_at=ago(days=20), isReadyToStream=True)
    now = datetime.utcnow()
    await db.picks.insert_many([
        {"video_id": ObjectId(mine), "creator_id": ObjectId(me), "active": True, "at": now, "until": now + timedelta(days=7)},
        {"video_id": ObjectId(old), "creator_id": ObjectId(other), "active": True, "at": now - timedelta(days=9),
         "until": now - timedelta(days=2)},
    ])
    from app.services import for_you
    got = [str(d["_id"]) for d in await for_you._picks(db, set(), ObjectId(me))]
    assert mine not in got and old not in got


async def test_report_names_the_test(client, db):
    _, ah = await make_user(db, user_type="admin")
    r = (await client.get("/api/v1/metrics/for-you?days=7", headers=ah)).json()
    assert r["plus_rollout"] == 50
