"""Ad placement from Admin ("flyer_priority" switch, app 2.3.73). While the
switch is on, phones get admin_limits with the rules (they then follow Admin's
numbers within their safety limits), and a flyer ticked 'Paid campaign' is
marked for the app (ahead of Wano TV) with its reserved posts. Attacks: switch off (no mark), an unticked flyer
(no mark), a non-admin ticking it (refused), a paid flyer still never reaching
another country, an under-18 or a logged-out viewer, an edit keeping or
removing the mark, and a non-boolean value."""

import pytest

from app.services import flyers as svc
from tests.pressure.conftest import make_user
from tests.pressure.test_flyers import A, F, _body, _viewer

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _fresh():
    svc._cache.update(at=0.0, db=None, rows=[])
    yield
    svc._cache.update(at=0.0, db=None, rows=[])


async def _switches(db, priority):
    await db.config.update_one({}, {"$set": {"features.flyers": True, "features.flyer_priority": priority,
                                             "features.tv_strip": True, "features.tv_series": True}}, upsert=True)
    from app.services import features
    if hasattr(features, "_forget_cached"):
        features._forget_cached()


async def _make(client, db, **over):
    _, ah = await make_user(db, user_type="admin")
    r = await client.post(A, json=_body(**over), headers=ah)
    assert r.status_code == 200, r.text
    svc._cache["at"] = 0.0
    return r.json(), ah


async def _got(client, h):
    r = await client.get(F, headers=h or {})
    assert r.status_code == 200, r.text
    return {f["business"]: f.get("priority") for f in r.json()["flyers"]}


async def test_FP1_marked_only_while_the_switch_is_on(client, db):
    await _switches(db, False)
    made, _ = await _make(client, db, business="Coffee at Last", priority=True)
    assert made["priority"] is True                        # kept on the flyer either way
    await _make(client, db, business="Mama Rose Kitchen")
    _, h = await _viewer(db)
    assert await _got(client, h) == {"Coffee at Last": None, "Mama Rose Kitchen": None}
    await _switches(db, True)
    svc._cache["at"] = 0.0
    assert await _got(client, h) == {"Coffee at Last": True, "Mama Rose Kitchen": None}


async def test_FP2_paid_still_never_crosses_countries_or_reaches_minors_or_guests(client, db):
    await _switches(db, True)
    await _make(client, db, business="Coffee at Last", priority=True)
    _, ke = await _viewer(db, country="ke")
    _, kid = await _viewer(db, dob=__import__("datetime").datetime(2013, 1, 1))
    assert await _got(client, ke) == {}
    assert await _got(client, kid) == {}
    r = await client.get(F)                               # logged out: turned away at the door
    assert r.status_code == 401 or r.json().get("flyers") == []


async def test_FP3_edit_keeps_or_removes_the_mark(client, db):
    await _switches(db, True)
    made, ah = await _make(client, db, business="Coffee at Last", priority=True)
    _, h = await _viewer(db)
    r = await client.put(f"{A}/{made['id']}", json=_body(business="Coffee at Last", priority=True,
                                                         line="Now with their logo"), headers=ah)
    assert r.status_code == 200 and r.json()["priority"] is True
    svc._cache["at"] = 0.0
    assert await _got(client, h) == {"Coffee at Last": True}
    r = await client.put(f"{A}/{made['id']}", json=_body(business="Coffee at Last"), headers=ah)
    assert r.status_code == 200 and r.json()["priority"] is False
    svc._cache["at"] = 0.0
    assert await _got(client, h) == {"Coffee at Last": None}


async def test_FP4_only_admins_and_only_true_or_false(client, db):
    await _switches(db, True)
    _, uh = await make_user(db)
    assert (await client.post(A, json=_body(priority=True), headers=uh)).status_code == 403
    _, ah = await make_user(db, user_type="admin")
    for bad in ("yes", 1, "true"):
        assert (await client.post(A, json=_body(priority=bad), headers=ah)).status_code == 422


async def _full(client, h):
    r = await client.get(F, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def test_FP5_reserved_posts_checked_and_tidied(client, db):
    await _switches(db, True)
    _, ah = await make_user(db, user_type="admin")
    bad = [[1, 3, 5, 7, 9, 11], [0], [31], [1, 2], [3, 4, 9], [True], ["1"], [1.5]]
    for b in bad:
        r = await client.post(A, json=_body(priority=True, slots=b), headers=ah)
        assert r.status_code == 422, (b, r.status_code, r.text)
    r = await client.post(A, json=_body(priority=True, slots=[8, 1, 3, 3]), headers=ah)
    assert r.status_code == 200 and r.json()["slots"] == [1, 3, 8]
    r = await client.post(A, json=_body(priority=True), headers=ah)
    assert r.json()["slots"] == []


async def test_FP6_reserved_posts_sent_only_for_a_paid_flyer_with_the_switch_on(client, db):
    await _switches(db, False)
    await _make(client, db, business="Coffee at Last", priority=True, slots=[1, 3])
    await _make(client, db, business="Unpaid", slots=[2])
    _, h = await _viewer(db)
    got = {f["business"]: (f.get("priority"), f.get("slots")) for f in (await _full(client, h))["flyers"]}
    assert got == {"Coffee at Last": (None, None), "Unpaid": (None, None)}
    await _switches(db, True)
    svc._cache["at"] = 0.0
    got = {f["business"]: (f.get("priority"), f.get("slots")) for f in (await _full(client, h))["flyers"]}
    assert got == {"Coffee at Last": (True, [1, 3]), "Unpaid": (None, None)}


async def test_FP7_rules_carry_admin_limits_only_with_the_switch_on(client, db):
    await _switches(db, False)
    await _make(client, db)
    _, h = await _viewer(db)
    assert "admin_limits" not in (await _full(client, h))["rules"]
    tv = await client.get("/api/v1/tv/strip", headers=h)
    assert tv.status_code == 200, tv.text
    assert "admin_limits" not in tv.json()["rules"]
    await _switches(db, True)
    assert (await _full(client, h))["rules"]["admin_limits"] is True
    assert (await client.get("/api/v1/tv/strip", headers=h)).json()["rules"]["admin_limits"] is True
    # Admin's own view of the rules is unchanged (no extra key in the editable rules)
    _, ah = await make_user(db, user_type="admin")
    r = await client.get("/api/v1/admin/tv/strip", headers=ah)
    if r.status_code == 200:
        assert "admin_limits" not in r.json()["rules"]
