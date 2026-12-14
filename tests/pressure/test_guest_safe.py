"""Signed-out viewers (the guest_first launch) and the public website see only
creators with a known birthday who are 16 or older (Eilmer, 14 Dec 2026).
Under-16s and unknown ages stay out. Signed-in viewers are unchanged."""
from datetime import datetime

import pytest

from tests.pressure.conftest import make_user, make_video
from tests.pressure.test_for_you import _catalog, _feed, ago, mix_on, rb  # noqa: F401

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def fresh_cache():
    from app.services import guest_safe
    guest_safe.forget()
    yield
    guest_safe.forget()


async def _people(db):
    adult, _ = await make_user(db, date_of_birth=datetime(1995, 5, 5))
    teen, _ = await make_user(db, date_of_birth=datetime(datetime.utcnow().year - 15, 1, 1))
    unknown, _ = await make_user(db, date_of_birth=None)
    return adult, teen, unknown


async def _posts(db, creators, n=8):
    ids = {}
    for c in creators:
        ids[c] = [await make_video(db, c, created_at=ago(days=3 + i), views_count=500, isReadyToStream=True)
                  for i in range(n)]
    return ids


async def test_GS1_guest_for_you_has_only_known_adults(client, db, rb):
    adult, teen, unknown = await _people(db)
    ids = await _posts(db, [adult, teen, unknown])
    rb.pool = [v for c in (teen, unknown, adult) for v in ids[c]]
    r = await _feed(client, {"X-Device-Id": "guest1"}, authenticated="false", limit=20)
    assert r.status_code == 200, r.text
    got = {v["creator_id"] for v in r.json()}
    assert got and got <= {adult}, got


async def test_GS2_signed_in_viewer_unchanged(client, db, rb):
    adult, teen, unknown = await _people(db)
    ids = await _posts(db, [adult, teen, unknown], n=3)
    rb.pool = [v for c in (teen, unknown, adult) for v in ids[c]]
    _, headers = await make_user(db)
    r = await _feed(client, {**headers, "X-Device-Id": "me1"}, limit=20)
    assert r.status_code == 200, r.text
    got = {v["creator_id"] for v in r.json()}
    assert teen in got and unknown in got, got


async def test_GS3_guest_link_to_teen_post_not_featured(client, db, rb):
    adult, teen, _ = await _people(db)
    ids = await _posts(db, [adult, teen], n=3)
    rb.pool = ids[adult]
    r = await _feed(client, {"X-Device-Id": "guest2"}, authenticated="false", video_id=ids[teen][0])
    assert r.status_code == 200, r.text
    assert all(v["creator_id"] == adult for v in r.json())
    r = await _feed(client, {"X-Device-Id": "guest3"}, authenticated="false", video_id=ids[adult][0])
    assert r.json()[0]["id"] == ids[adult][0]


async def test_GS4_guest_new_tab_and_profiles(client, db):
    adult, teen, unknown = await _people(db)
    await _posts(db, [adult, teen, unknown], n=3)
    r = await client.get("/api/v1/feed/?limit=20&authenticated=false")
    assert r.status_code == 200, r.text
    assert {v["creator_id"] for v in r.json()} == {adult}
    r = await client.get(f"/api/v1/feed/?user_id={teen}&authenticated=false")
    assert r.status_code == 200 and r.json() == []
    _, headers = await make_user(db)
    r = await client.get(f"/api/v1/feed/?user_id={teen}", headers=headers)
    assert len(r.json()) == 3


async def test_GS5_guest_trending(client, db):
    adult, teen, unknown = await _people(db)
    await _posts(db, [adult, teen, unknown], n=3)
    r = await client.get("/api/v1/feed/trending?limit=20")
    assert r.status_code == 200, r.text
    assert {v["creator_id"] for v in r.json()} <= {adult}



async def test_GS6_implausible_birthday_counts_as_unknown(db):
    from app.services import guest_safe
    kid_default, _ = await make_user(db, date_of_birth=datetime(2024, 1, 1))  # old sign-up default
    off, _ = await make_user(db, date_of_birth=datetime(1990, 1, 1), is_active=False)
    adult, _ = await make_user(db, date_of_birth=datetime(1990, 1, 1))
    ok = {str(i) for i in await guest_safe.adult_ids(db, [kid_default, off, adult, "junk"])}
    assert ok == {adult}


async def test_GS7_guest_opening_teen_video_by_id(client, db):
    adult, teen, unknown = await _people(db)
    ids = await _posts(db, [adult, teen, unknown], n=1)
    for c, code in ((adult, 200), (teen, 404), (unknown, 404)):
        r = await client.get(f"/api/v1/videos/{ids[c][0]}?authenticated=false")
        assert r.status_code == code, (c, r.text)
    _, headers = await make_user(db)
    r = await client.get(f"/api/v1/videos/{ids[teen][0]}", headers=headers)
    assert r.status_code == 200


async def test_GS8_sixteen_and_seventeen_are_public(db):
    from app.services import guest_safe
    now = datetime.utcnow()
    seventeen, _ = await make_user(db, date_of_birth=datetime(now.year - 17, 1, 1))
    sixteen_soon, _ = await make_user(db, date_of_birth=datetime(now.year - 16, 12, 31))  # turns 16 on 31 Dec
    ok = {str(i) for i in await guest_safe.adult_ids(db, [seventeen, sixteen_soon])}
    assert seventeen in ok and (sixteen_soon in ok) == (now.month == 12 and now.day == 31)


async def test_GS9_guest_comments_hide_young_and_unknown_commenters(client, db):
    from tests.pressure.test_comment_guard import _list, _on, _post
    await _on(db)
    owner, _ = await make_user(db)
    vid = await make_video(db, owner)
    adult, ah = await make_user(db, date_of_birth=datetime(1990, 1, 1))
    young, yh = await make_user(db, date_of_birth=datetime(datetime.utcnow().year - 14, 1, 1))
    nobday, nh = await make_user(db, date_of_birth=None)
    for h, t in ((ah, "from an adult"), (yh, "from a 14 year old"), (nh, "no birthday")):
        await _post(client, h, vid, t)
    r = await _list(client, vid)
    assert r.status_code == 200, r.text
    assert [c["content"] for c in r.json()] == ["from an adult"]
    _, viewer = await make_user(db)
    r = await _list(client, vid, viewer)
    assert len(r.json()) == 3


async def test_GS10_guest_profile_of_young_creator_not_found(client, db):
    adult, teen, unknown = await _people(db)
    r = await client.get(f"/api/v1/users/{adult}")
    assert r.status_code == 200, r.text
    for who in (teen, unknown):
        assert (await client.get(f"/api/v1/users/{who}")).status_code == 404
    _, headers = await make_user(db)
    assert (await client.get(f"/api/v1/users/{teen}", headers=headers)).status_code == 200


async def test_GS11_guest_search_and_listing(client, db):
    adult, teen, _ = await _people(db)
    a = await make_video(db, adult, title="kampala sunset", isReadyToStream=True)
    t = await make_video(db, teen, title="kampala sunset too", isReadyToStream=True)
    r = await client.get("/api/v1/videos/search?q=kampala")
    assert r.status_code == 200, r.text
    got = [v.get("id") or v.get("_id") for v in (r.json() if isinstance(r.json(), list) else r.json().get("items", []))]
    assert a in got and t not in got, got
    _, headers = await make_user(db)
    r = await client.get("/api/v1/videos/search?q=kampala", headers=headers)
    got = [v.get("id") or v.get("_id") for v in (r.json() if isinstance(r.json(), list) else r.json().get("items", []))]
    assert t in got
    r = await client.get("/api/v1/videos/")
    ids = [v.get("id") or v.get("_id") for v in r.json()]
    assert a in ids and t not in ids


async def test_GS12_guest_home_ground_board(client, db):
    from tests.pressure.test_home_ground import _on
    await _on(db)
    from app.services import guest_safe
    # The walker: a board row whose user isn't allowed goes; others stay.
    adult, teen, _ = await _people(db)
    data = {"entries": [{"rank": 1, "user": {"id": teen, "username": "t"}},
                        {"rank": 2, "user": {"id": adult, "username": "a"}}],
            "place": {"id": "kampala", "name": "Kampala"}}
    out = await guest_safe.scrub(db, data)
    assert [e["user"]["id"] for e in out["entries"]] == [adult] and out["place"]["name"] == "Kampala"


async def test_GS13_scrub_keeps_comments_posts_and_nulls_single_people(db):
    from app.services import guest_safe
    adult, teen, _ = await _people(db)
    data = {"comment": {"id": "65a000000000000000000001", "user_id": teen, "content": "hi", "username": "t"},
            "top": {"id": adult, "username": "a"}, "nobody": {"id": teen, "display_name": "t"}}
    out = await guest_safe.scrub(db, data)
    assert out["comment"] is None and out["top"]["id"] == adult and out["nobody"] is None
