"""challenge_live + fy_taste (Dec 2026).

Challenges: joined count and faces (never under-16s or unknown birthdays, even
when they win), a playable preview that skips private/removed/teen videos and photos,
views on entries, swipe-through feed in board order with the tapped one first,
sponsored challenges hidden outside their countries even by direct link (old bug),
the sponsor shown on the detail page (old bug), switch off = as before.
For You taste: finished creators move up, twice-skipped creators move back (never
removed), followed creators aren't pushed back, only the viewer's own watching counts,
switch off = no change."""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video
from app.services import challenges as csvc, challenge_fair, for_you

pytestmark = pytest.mark.asyncio
C = "/api/v1/challenges"


async def _on(db, *keys):
    await db.config.delete_many({})
    await db.config.insert_one({"features": {k: True for k in ("challenges", "challenge_plus", *keys)}})
    csvc.clear_info_cache()
    challenge_fair._cache.clear() if hasattr(challenge_fair, "_cache") else None
    for_you.clear_cache()


async def _challenge(db, **kw):
    now = datetime.utcnow()
    doc = {"hashtag": "DanceUG", "title": "Dance UG", "description": "Show your moves", "prize_points": 0,
           "starts_at": now - timedelta(days=1), "ends_at": now + timedelta(days=2), **kw}
    return (await db.challenges.insert_one(doc)).inserted_id


async def _entry(db, uid, views=10, **kw):
    v = await make_video(db, uid, hashtags=["DanceUG"], created_at=datetime.utcnow() - timedelta(hours=2),
                         urls={"thumbnail": "https://cdn/t.jpg"}, **kw)
    await db.video_reach.update_one({"_id": ObjectId(v)}, {"$set": {"views": views}}, upsert=True)
    return v


async def test_l1_joined_faces_preview_views(client, db):
    await _on(db, "challenge_live")
    a, _ = await make_user(db, username="ada", profile_picture="https://cdn/a.jpg")
    teen, _ = await make_user(db, username="teen", profile_picture="https://cdn/t.jpg",
                              date_of_birth=datetime.utcnow() - timedelta(days=365 * 14))
    nob, _ = await make_user(db, username="nob", profile_picture="https://cdn/n.jpg", date_of_birth=None)
    va = await _entry(db, a, views=50)
    vt = await _entry(db, teen, views=500)          # the teen is winning
    await _entry(db, nob, views=5)
    cid = await _challenge(db)
    lst = (await client.get(C, params={"authenticated": "false"})).json()
    c = next(x for x in lst if x["id"] == str(cid))
    assert c["joined"] == 3
    assert [f["username"] for f in c["faces"]] == ["ada"]
    # preview: never the teen's video even though it's top
    assert c["preview"]["video_id"] == va and c["preview"]["stream"].startswith("https://")
    _, h = await make_user(db)
    board = (await client.get(f"{C}/{cid}/leaderboard", headers=h)).json()
    views = {e["video_id"]: e["views"] for e in board["entries"]}
    assert views[va] == 50 and views[vt] == 500


async def test_l2_preview_skips_bad_videos(client, db):
    await _on(db, "challenge_live")
    a, _ = await make_user(db)
    priv = await make_video(db, a, privacy="private")
    photo = await make_video(db, a, media_type="photo", remoteUrl_CF=None)
    held = await make_video(db, a, moderation={"state": "held"})
    cid = await _challenge(db, look={"example_video": priv})
    info = await csvc.live_info(db, await db.challenges.find_one({"_id": cid}))
    assert info["preview"] is None and info["joined"] == 0
    for bad in (photo, held):
        csvc.clear_info_cache()
        await db.challenges.update_one({"_id": cid}, {"$set": {"look.example_video": bad}})
        assert (await csvc.live_info(db, await db.challenges.find_one({"_id": cid})))["preview"] is None


async def test_l3_swipe_feed_in_board_order(client, db):
    await _on(db, "challenge_live")
    us = [(await make_user(db))[0] for _ in range(3)]
    v1 = await _entry(db, us[0], views=300)
    v2 = await _entry(db, us[1], views=200)
    v3 = await _entry(db, us[2], views=100)
    cid = await _challenge(db)
    _, h = await make_user(db)
    r = await client.get("/api/v1/feed/", params={"challenge_id": str(cid), "video_id": v2, "limit": 10}, headers=h)
    assert r.status_code == 200, r.text
    ids = [d["id"] for d in r.json()]
    assert ids[0] == v2 and set(ids) == {v1, v2, v3} and ids.index(v1) < ids.index(v3)


async def test_l4_sponsored_hidden_by_link_and_shown_on_detail(client, db):
    await _on(db, "challenge_live", "challenge_sponsor")
    cid = await _challenge(db, sponsor={"name": "Mukwano", "prize": "500,000 UGX", "terms": "", "countries": ["KE"],
                                       "adults_only": False, "logo": None})
    _, ug = await make_user(db)                                    # make_user is Uganda
    _, ke = await make_user(db, localization={"country": "ke"})
    assert (await client.get(f"{C}/{cid}/leaderboard", headers=ug)).status_code == 404
    assert (await client.get("/api/v1/feed/", params={"challenge_id": str(cid)}, headers=ug)).status_code == 404
    d = (await client.get(f"{C}/{cid}/leaderboard", headers=ke)).json()
    assert d["challenge"]["sponsor"]["name"] == "Mukwano"


async def test_l5_off_is_as_before(client, db):
    await _on(db)
    a, _ = await make_user(db, profile_picture="https://cdn/a.jpg")
    await _entry(db, a)
    cid = await _challenge(db)
    c = next(x for x in (await client.get(C, params={"authenticated": "false"})).json() if x["id"] == str(cid))
    assert "joined" not in c and "faces" not in c
    _, h = await make_user(db)
    assert "views" not in (await client.get(f"{C}/{cid}/leaderboard", headers=h)).json()["entries"][0]
    assert (await client.get("/api/v1/feed/", params={"challenge_id": str(cid)}, headers=h)).status_code == 404


# ------------------------------------------------------------------ For You taste
async def _imp(db, viewer, vid, portion):
    await db.feed_impressions.insert_one({"viewer": viewer, "video_id": ObjectId(vid), "portion": portion,
                                          "at": datetime.utcnow() - timedelta(hours=1)})


async def test_t1_taste_scores(db):
    loved, _ = await make_user(db)
    tired, _ = await make_user(db)
    mixed, _ = await make_user(db)
    lv = await make_video(db, loved)
    tv1, tv2 = await make_video(db, tired), await make_video(db, tired)
    mv1, mv2, mv3 = await make_video(db, mixed), await make_video(db, mixed), await make_video(db, mixed)
    await _imp(db, "dev1", lv, 1.0)
    await _imp(db, "dev1", tv1, 0.05)
    await _imp(db, "dev1", tv2, 0.02)
    await _imp(db, "dev1", mv1, 0.05)
    await _imp(db, "dev1", mv2, 0.05)
    await _imp(db, "dev1", mv3, 0.95)                               # skipped twice but finished once: not tired
    t = await for_you.taste(db, "dev1")
    assert t == {loved: 1, tired: -1, mixed: 1}
    # someone else's watching never counts for dev1
    assert await for_you.taste(db, "dev2") == {}
    # old watching (beyond 3 days) is forgotten
    await db.feed_impressions.update_many({}, {"$set": {"at": datetime.utcnow() - timedelta(days=4)}})
    for_you.clear_cache()                                         # (kept a minute per viewer otherwise)
    assert await for_you.taste(db, "dev1") == {}


async def test_t2_apply_taste_reorders_never_removes(db):
    q = {"personal": [{"_id": 1, "creator_id": "n1"}, {"_id": 2, "creator_id": "tired"}, {"_id": 3, "creator_id": "liked"},
                      {"_id": 4, "creator_id": "n2"}],
         "following": [{"_id": 5, "creator_id": "tired"}, {"_id": 6, "creator_id": "n3"}]}
    for_you.apply_taste(q, {"tired": -1, "liked": 1})
    assert [d["_id"] for d in q["personal"]] == [3, 1, 4, 2]
    assert [d["_id"] for d in q["following"]] == [5, 6]           # followed creators untouched


async def test_t3_switch_decides(db, monkeypatch):
    await _on(db)
    called = []

    async def fake(db_, viewer):
        called.append(viewer)
        return {"x": 1}
    monkeypatch.setattr(for_you, "taste", fake)
    from app.services import features
    assert not await features.is_on(db, for_you.TASTE_SWITCH)
    await _on(db, "fy_taste")
    assert await features.is_on(db, for_you.TASTE_SWITCH)


async def test_l6_opened_entry_never_repeats_on_later_pages(client, db):
    await _on(db, "challenge_live")
    us = [(await make_user(db))[0] for _ in range(4)]
    vids = [await _entry(db, u, views=100 - i) for i, u in enumerate(us)]
    cid = await _challenge(db)
    _, h = await make_user(db)
    p2 = await client.get("/api/v1/feed/", params={"challenge_id": str(cid), "challenge_start": vids[0], "skip": 2, "limit": 2},
                          headers=h)
    assert vids[0] not in [d["id"] for d in p2.json()]
