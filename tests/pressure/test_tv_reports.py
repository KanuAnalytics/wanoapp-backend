"""Monthly Wano TV reports to each title's owner (app/services/tv_reports.py, Dec 2026).

Attacks and failures written first: switch off; a title going live with no owner
email or no rating; an owner replaying their own film to pad the report; two
servers (or a restart) sending the same month twice; SendGrid failing; the 1st
of the month before 09:00 Kampala; a server down on the 1st; a submission
pointing two titles at one email; a typed email overwritten by autofill; a
title name with HTML in it; a test email reaching the real owner; countries
small enough to identify a viewer; a month with no viewers at all; an old admin
page wiping the owner on save."""

from datetime import date, datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user
from app.services import tv_admin, tv_reports

pytestmark = pytest.mark.asyncio
CDN = "https://cdn.test"
NOV = datetime(2026, 11, 1)


async def _on(db):
    await db.config.insert_one({"features": {"tv_monthly_reports": True}})


async def _title(db, slug="middleton", **extra):
    doc = {"slug": slug, "title": slug.title(), "type": "movie", "genres": ["Documentary"], "year": 2026,
           "release_date": "2026-10-01", "duration_minutes": 58, "age_rating": "13+", "description": "d", "synopsis": "s",
           "trailer": {"duration_seconds": 60, "thumbnail": f"{CDN}/{slug}/land.jpg", "video_url": f"{CDN}/{slug}/t.m3u8"},
           "credits": {"director": "Eilmer Bahri", "cast": [], "production": "Ondore Media", "distributor": "Wano TV"},
           "poster": f"{CDN}/{slug}/p.jpg", "backdrop": f"{CDN}/{slug}/land.jpg", "video_url": f"{CDN}/{slug}/master.m3u8",
           "is_active": True, "status": "live", "owner_email": "owner@film.test", "owner_name": "Paul"}
    doc.update(extra)
    res = await db.tv_titles.insert_one(doc)
    return await db.tv_titles.find_one({"_id": res.inserted_id})


async def _plays(db, t, day, n):
    await db.tv_title_daily.insert_one({"_id": f"{t['_id']}:{day:%Y%m%d}", "title_id": t["_id"], "day": day, "plays": n})


async def _session(db, t, viewer, at, position, duration=3480, completed=0, country="", session="s1"):
    await db.tv_playback_sessions.insert_one({"_id": f"{viewer}:{t['_id']}:{session}:{at.isoformat()}", "title_id": t["_id"],
                                              "viewer": viewer, "episode": None, "trailer": False, "created_at": at,
                                              "position": position, "duration": duration, "started": 1,
                                              "completed": completed, "failed": 0, "country": country})


@pytest.fixture
def outbox(monkeypatch):
    sent = []

    async def fake(to, subject, text, html):
        sent.append({"to": to, "subject": subject, "text": text, "html": html})
        return True
    monkeypatch.setattr(tv_reports, "_deliver", fake)
    return sent


async def test_r1_switch_off_sends_nothing(db, outbox):
    await _title(db)
    out = await tv_reports.run(db, now=datetime(2026, 12, 1, 7))
    assert out["sent"] == 0 and outbox == []


async def test_r2_no_live_without_owner_email_and_rating(db):
    t = await _title(db, owner_email="", age_rating="")
    p = tv_admin.problems(t)
    assert any("owner's email" in x for x in p) and any("age rating" in x for x in p)
    t2 = await _title(db, slug="ok-film")
    assert not any("owner" in x or "rating" in x for x in tv_admin.problems(t2))
    with pytest.raises(ValueError):
        tv_admin.TitleIn.model_validate({**{k: t2[k] for k in ("slug", "title", "year")}, "owner_email": "not-an-email"})
    with pytest.raises(ValueError):
        tv_admin.TitleIn.model_validate({**{k: t2[k] for k in ("slug", "title", "year")}, "age_rating": "PG"})


async def test_r3_numbers_and_padding(db):
    t = await _title(db)
    await _plays(db, t, datetime(2026, 11, 3), 900)          # already once per viewer per day (tv_popularity)
    await _plays(db, t, datetime(2026, 11, 20), 100)
    await _plays(db, t, datetime(2026, 10, 9), 800)           # the month before
    day = datetime(2026, 11, 5, 10)
    # the owner replays their own film 30 times in one day: one viewer, one day = one row
    for i in range(30):
        await _session(db, t, "owner", day + timedelta(minutes=i), 60 * (i + 1), session=f"o{i}")
    for i in range(19):   # 19 viewers in Kenya: too few to show
        await _session(db, t, f"ke{i}", day, 3480, completed=1, country="KE")
    for i in range(20):   # 20 in Uganda: shown
        await _session(db, t, f"ug{i}", day, 600, country="UG")
    rep = await tv_reports.build(db, t, "2026-11")
    assert rep["plays"] == 1000 and rep["plays_change"] == 25
    assert rep["countries"] == ["UG"]
    assert rep["finish_pct"] == round(100 * 19 / 40)          # 40 viewer-days, 19 finished
    assert rep["reached"]["25"] == 50 and rep["reached"]["75"] == 48   # the owner got past halfway once, counted once
    assert rep["total_plays"] == 1800


async def test_r4_exactly_once(db, outbox):
    await _on(db)
    await _title(db)
    now = datetime(2026, 12, 1, 7)
    a = await tv_reports.run(db, now=now)
    b = await tv_reports.run(db, now=now + timedelta(hours=1))
    assert a["sent"] == 1 and b["sent"] == 0 and len(outbox) == 1
    assert outbox[0]["to"] == "owner@film.test" and "November 2026" in outbox[0]["subject"]
    import asyncio
    await _title(db, slug="second")
    r = await asyncio.gather(tv_reports.run(db, now=now), tv_reports.run(db, now=now))
    assert sum(x["sent"] for x in r) == 1 and len(outbox) == 2


async def test_r5_failed_send_retried_then_stops(db, monkeypatch):
    await _on(db)
    await _title(db)
    calls = []

    async def failing(*a):
        calls.append(1)
        return False
    monkeypatch.setattr(tv_reports, "_deliver", failing)
    for h in range(10):
        await tv_reports.run(db, now=datetime(2026, 12, 1, 7 + h))
    assert len(calls) == tv_reports.MAX_ATTEMPTS
    doc = await db.tv_monthly_reports.find_one({})
    assert doc["state"] == "failed" and doc["attempts"] == tv_reports.MAX_ATTEMPTS


async def test_r6_timing_and_catch_up(db, outbox):
    await _on(db)
    await _title(db)
    assert (await tv_reports.run(db, now=datetime(2026, 12, 1, 5)))["sent"] == 0      # 08:00 Kampala: wait
    assert (await tv_reports.run(db, now=datetime(2026, 12, 9, 13)))["sent"] == 1     # server was down: catch up
    assert "November 2026" in outbox[0]["subject"]
    assert (await tv_reports.run(db, now=datetime(2027, 1, 1, 6)))["month"] == "2026-12"


async def test_r7_missing_owner_doesnt_block_others(db, outbox):
    await _on(db)
    await _title(db, slug="no-owner", owner_email="")
    await _title(db, slug="has-owner")
    out = await tv_reports.run(db, now=datetime(2026, 12, 1, 7))
    assert out["missing_owner"] == 1 and out["sent"] == 1
    adm = await tv_reports.owners(db)
    assert adm["missing_live"] == 1


async def test_r8_autofill(db):
    await db.film_submissions.insert_many([
        {"_id": "WTV-000001", "email": "Maker@Film.test", "full_name": "Ama", "film_title": "Roots", "status": "licensed"},
        {"_id": "WTV-000002", "email": "a@x.test", "full_name": "A", "film_title": "Twins", "status": "published"},
        {"_id": "WTV-000003", "email": "b@x.test", "full_name": "B", "film_title": "Twins", "status": "licensed"},
        {"_id": "WTV-000004", "email": "c@x.test", "full_name": "C", "film_title": "Typed", "status": "licensed"}])
    by_ref = await _title(db, slug="by-ref", title="Something else", owner_email="", submission_ref="WTV-000001")
    by_name = await _title(db, slug="roots", title="roots", owner_email="")
    twins = await _title(db, slug="twins", title="Twins", owner_email="")
    typed = await _title(db, slug="typed", title="Typed", owner_email="team@wano.test")
    assert await tv_reports.autofill_owners(db) == 2
    get = lambda t: db.tv_titles.find_one({"_id": t["_id"]})
    assert (await get(by_ref))["owner_email"] == "maker@film.test"
    assert (await get(by_name))["owner_email"] == "maker@film.test" and (await get(by_name))["submission_ref"] == "WTV-000001"
    assert not (await get(twins)).get("owner_email")            # two matches: the team decides
    assert (await get(typed))["owner_email"] == "team@wano.test"  # never overwritten


async def test_r9_admin_owner_preview_test(client, db, outbox):
    _, ha = await make_user(db, user_type="admin")
    t = await _title(db, title="<script>alert(1)</script>")
    tid = str(t["_id"])
    r = await client.put(f"/api/v1/admin/tv/titles/{tid}/owner", json={"owner_email": "New@Owner.test"}, headers=ha)
    assert r.status_code == 200 and r.json()["owner_email"] == "new@owner.test"
    assert await db.admin_log.find_one({"action": "tv_owner_set"}) or await db.admin_logs.find_one({"action": "tv_owner_set"})
    assert (await client.put(f"/api/v1/admin/tv/titles/{tid}/owner", json={"owner_email": "nope"}, headers=ha)).status_code in (400, 422)
    p = (await client.post(f"/api/v1/admin/tv/titles/{tid}/report/preview", json={"month": "2026-11"}, headers=ha)).json()
    assert "<script>" not in p["html"] and "&lt;script&gt;" in p["html"] and p["to"] == "new@owner.test"
    r = await client.post(f"/api/v1/admin/tv/titles/{tid}/report/test", json={"month": "2026-11", "to": "me@wano.test"}, headers=ha)
    assert r.json()["sent"] and outbox[-1]["to"] == "me@wano.test" and outbox[-1]["subject"].startswith("[Test]")
    assert await db.tv_monthly_reports.count_documents({}) == 0          # a test claims nothing
    _, hu = await make_user(db)
    assert (await client.get("/api/v1/admin/tv/reports", headers=hu)).status_code in (401, 403)
    assert (await client.post("/api/v1/admin/tv/reports/send-now", headers=ha)).status_code == 400   # switch off


async def test_r10_quiet_month_is_kind(db):
    t = await _title(db)
    rep = await tv_reports.build(db, t, "2026-11")
    subject, text, html = tv_reports.render(rep, "Paul")
    assert rep["plays"] == 0 and "Nobody watched" in rep["tip"] and "Reply to this email" in rep["tip"]
    assert "Hello Paul" in text and "—" in text


async def test_r11_old_admin_page_keeps_owner(db):
    t = await _title(db)
    body = tv_admin.TitleIn.model_validate({k: t[k] for k in ("slug", "title", "year", "type", "genres", "release_date",
                                                               "duration_minutes", "age_rating", "description", "synopsis",
                                                               "poster", "backdrop", "video_url")}
                                           | {"trailer": t["trailer"], "credits": t["credits"]})
    await tv_admin.update_title(db, str(t["_id"]), body)
    assert (await db.tv_titles.find_one({"_id": t["_id"]}))["owner_email"] == "owner@film.test"


async def test_r12_country_capture(db):
    uid, _ = await make_user(db, localization={"country": "ug"})
    assert await tv_reports.viewer_country(db, uid, "KE") == "UG"
    assert await tv_reports.viewer_country(db, None, "ke") == "KE"
    assert await tv_reports.viewer_country(db, None, "XX") == ""
    assert await tv_reports.viewer_country(db, None, "<x>") == ""
