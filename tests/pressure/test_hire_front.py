"""hire_front (Dec 2026): a job sent from a Hire-ready creator's profile.

Honest use: the business asks one creator; only that creator sees and can take it;
they get a push once it's live (straight away, or when staff approve a new poster's job).
Abuse: asking someone who isn't Hire-ready (spam strangers), yourself, across a block,
in another country, or with the switch off; other creators peeking at or applying to
someone else's direct job; the profile flag is right."""

import pytest
from bson import ObjectId

from tests.pressure.test_v282_growth import H, _approve_all, _job, _on, _person, _ready
from tests.pressure.conftest import make_video

pytestmark = pytest.mark.asyncio


@pytest.fixture
def pushes(monkeypatch):
    sent = []
    from app.services import hire

    async def fake(db, uid, title, body, data):
        sent.append((str(uid), title, data.get("type")))
    monkeypatch.setattr(hire, "_push_one", fake)
    return sent


async def test_f1_direct_job_only_for_that_creator(client, db, pushes):
    await _on(db, hire=1, hire_front=1)
    poster, ph = await _person(db)
    star, sh = await _person(db)
    other, oh = await _person(db)
    for u in (star, other):
        await make_video(db, u)
    await _ready(db, star, other)
    r = await _job(client, ph, invite=star)
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    assert r.json()["direct"] is True
    await _approve_all(db)
    # the asked creator sees it, marked for them; the other creator doesn't
    lst = (await client.get(f"{H}/jobs", headers=sh)).json()["jobs"]
    assert [j["id"] for j in lst] == [jid] and lst[0]["for_you"] is True
    assert (await client.get(f"{H}/jobs", headers=oh)).json()["jobs"] == []
    assert (await client.get(f"{H}/jobs/{jid}", headers=oh)).status_code == 404
    assert (await client.post(f"{H}/jobs/{jid}/apply", json={}, headers=oh)).status_code == 404
    assert (await client.post(f"{H}/jobs/{jid}/apply", json={}, headers=sh)).status_code == 200


async def test_f2_who_can_be_asked(client, db, pushes):
    await _on(db, hire=1, hire_front=1)
    poster, ph = await _person(db)
    plain, _ = await _person(db)                                    # not Hire-ready
    blocker, _ = await _person(db, blocked_users=[])
    kenyan, _ = await _person(db, localization={"country": "ke"})
    await _ready(db, blocker, kenyan)
    await db.users.update_one({"_id": ObjectId(blocker)}, {"$set": {"blocked_users": [ObjectId(poster)]}})
    assert (await _job(client, ph, invite=plain)).status_code == 404
    assert (await _job(client, ph, invite=poster)).status_code == 404
    assert (await _job(client, ph, invite=blocker)).status_code == 404
    assert (await _job(client, ph, invite=kenyan)).status_code == 422
    assert (await _job(client, ph, invite="nonsense")).status_code == 404
    assert await db.hire_jobs.count_documents({}) == 0


async def test_f3_push_once_live(client, db, pushes):
    await _on(db, hire=1, hire_front=1)
    poster, ph = await _person(db)
    star, _ = await _person(db)
    await _ready(db, star)
    jid = (await _job(client, ph, invite=star)).json()["id"]
    assert pushes == []                                             # new poster: in review, no push yet
    _, admin_h = await _person(db, user_type="admin")
    r = await client.post(f"{H}/admin/jobs/{jid}", json={"action": "approve"}, headers=admin_h)
    assert r.status_code == 200, r.text
    assert pushes == [(star, "Someone wants to hire you", "hire_invite")]


async def test_f4_off_and_profile_flag(client, db, pushes):
    await _on(db, hire=1)
    poster, ph = await _person(db)
    star, sh = await _person(db)
    await _ready(db, star)
    assert (await _job(client, ph, invite=star)).status_code == 404
    assert (await client.get(f"{H}/people/{star}", headers=ph)).json()["hire_ready"] is True
    assert (await client.get(f"{H}/people/{poster}", headers=sh)).json()["hire_ready"] is False
