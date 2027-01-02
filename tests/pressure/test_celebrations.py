"""Celebrations: a calendar that never embarrasses Wano. Attacks: off means nothing;
nothing shows until the team marks it ready; dates are right in every time zone and a
guessed date never looks final; lights never name a town for one person or place a
teen in a city; children's festivals show adults only; stamps give points once, never
into the cash pool, never for a deleted post or without a phone; reminders come once,
in the morning, never for a guessed date; only admins edit, and what they type is
checked; the 210 pictures are safe to serve."""

import json
import re
from datetime import datetime, timedelta, date

import pytest
from bson import ObjectId

from app.services import celebrations as cel
from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
C = "/api/v1/celebrations"
A = "/api/v1/admin/celebrations"
SLUG = "01-19-timkat"


async def _on(db):
    await db.config.insert_one({"features": {"celebrations": True}})


async def _admin(db):
    return (await make_user(db, user_type="admin"))[1]


async def _import(client, ah):
    r = await client.post(f"{A}/import", headers=ah)
    assert r.status_code == 200, r.text
    return r.json()


async def _ready(client, ah, slug=SLUG, **kw):
    body = {"greetings": {"en": "Happy Timkat!", "am": "እንኳን ለብርሃነ ጥምቀቱ አደረሳችሁ!"}, "ready": True, **kw}
    r = await client.put(f"{A}/{slug}", json=body, headers=ah)
    assert r.status_code == 200, r.text
    return r.json()


def _iso(d: date) -> str:
    return d.isoformat()


# ------------------------------------------------------------------ the list itself

async def test_CE0_the_list_is_sound():
    rows = cel.seed_rows()
    assert len(rows) == 210
    assert len({r["slug"] for r in rows}) == 210
    assert len({r["hashtag"].lower() for r in rows}) == 210
    for r in rows:
        date.fromisoformat(r["date"])
        assert r["date"].startswith("2027-")
        assert re.match(r"^[A-Za-z0-9_]{2,30}$", r["hashtag"]), r["hashtag"]
        assert all(re.match(r"^[A-Z]{2}$", c) for c in r["countries"]), r
        p = cel.art_path(r["art"])
        assert p is not None, r["art"]
        svg = p.read_text(encoding="utf-8")
        assert svg.startswith("<svg") and len(svg) < 60_000
        low = svg.lower()
        assert "<script" not in low and "javascript:" not in low
        assert not re.search(r"\son[a-z]+\s*=", svg), r["art"]
        assert "<image" not in low and "<foreignobject" not in low and "http://" not in low.replace("http://www.w3.org", "")
    by = {r["title"]: r for r in rows}
    assert by["Buhe (Ethiopia)"]["adult_shelf"] and by["Ashenda, Shadey and Solel (northern Ethiopia)"]["adult_shelf"]
    assert by["Timkat"]["faith"] and not by["Timkat"]["flag"]           # no flags on faith days
    assert by["Eid al-Fitr (Sallah)"]["date_is"] == "moon"
    assert not any(r["flag"] for r in rows if r["kind"] == "faith")
    for r in rows:                                   # the picture description is public: no production notes in it
        assert not re.search(r"\((no |we )|don't copy|no deities|not copied", r["note"]), r["note"]


async def test_CE1_off_means_nothing(client, db):
    ah = await _admin(db)
    await _import(client, ah)
    await _ready(client, ah)
    _, h = await make_user(db)
    for path in ("/upcoming", "/passport", f"/{SLUG}", f"/{SLUG}/posts"):
        assert (await client.get(C + path, headers=h)).status_code == 404, path
    assert (await client.post(f"{C}/{SLUG}/stamp", json={"via": "greeting"}, headers=h)).status_code == 404
    assert (await client.post(f"{C}/{SLUG}/remind", json={"on": True}, headers=h)).status_code == 404
    assert await cel.award_post_stamps(db) == 0
    assert await cel.send_reminders(db) == 0


async def test_CE2_art_is_served_safely(client, db):
    r = await client.get(f"{C}/art/{SLUG}.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    for bad in ("..%2F..%2Fmain.py", "../../main.py", "Timkat.svg", "x.svg.png", "a" * 80 + ".svg", "%00.svg"):
        r = await client.get(f"{C}/art/{bad}")
        assert r.status_code in (404, 405) and "import" not in r.text, bad


async def test_CE2b_art_names_are_checked_directly():
    assert cel.art_path("01-19-timkat.svg")
    for bad in ("../../main.py", "../celebrations.py", "/etc/passwd", "01-19-timkat.svg/..", "..", "",
                "01-19-timkat.SVG", "01-19-timkat.svg\x00", None, 5, "a" * 80 + ".svg", "ok.svg\n"):
        assert cel.art_path(bad) is None, bad


async def test_CE3_import_never_overwrites_the_teams_edits(client, db):
    ah = await _admin(db)
    first = await _import(client, ah)
    assert first["added"] == 210 and first["total"] == 210
    await client.put(f"{A}/{SLUG}", json={"title": "Timkat (Epiphany)", "hashtag": "TimkatLive"}, headers=ah)
    again = await _import(client, ah)
    assert again["added"] == 0
    row = await db.celebrations.find_one({"_id": SLUG})
    assert row["title"] == "Timkat (Epiphany)" and row["hashtag"] == "TimkatLive"
    assert row["greeting_default"] == "Happy Timkat!" and row["greetings"] == {}
    await db.celebrations.update_one({"_id": "06-03-uganda-martyrs-day"}, {"$unset": {"greeting_default": 1}})
    await db.celebrations.update_one({"_id": SLUG}, {"$set": {"greeting_default": "Team wording"}})
    again = await _import(client, ah)
    assert again["added"] == 0 and again["filled"] == 1                              # fills only what's missing
    assert (await db.celebrations.find_one({"_id": SLUG}))["greeting_default"] == "Team wording"


async def test_CE4_only_admins_and_only_clean_values(client, db):
    ah = await _admin(db)
    await _import(client, ah)
    _, h = await make_user(db)
    assert (await client.get(A, headers=h)).status_code == 403
    assert (await client.post(f"{A}/import", headers=h)).status_code == 403
    assert (await client.put(f"{A}/{SLUG}", json={"ready": True}, headers=h)).status_code == 403
    bad = [{"hashtag": "ti.*"}, {"hashtag": "#a"}, {"hashtag": "x" * 31}, {"countries": ["Uganda"]},
           {"countries": ["ug", "<b>"]}, {"greetings": {"english": "hi"}}, {"date": "19/01/2027"}, {"days": 0},
           {"days": 100}, {"kind": "party"}, {"date_is": "soon"}, {"challenge_id": str(ObjectId())},
           {"unknown": 1}]
    for b in bad:
        r = await client.put(f"{A}/{SLUG}", json=b, headers=ah)
        assert r.status_code in (400, 422), (b, r.text)
    r = await client.put(f"{A}/{SLUG}", json={"greetings": {"en": "<b>Happy</b> Timkat\u202e!", "am": " ሰላም "}}, headers=ah)
    g = r.json()["greetings"]
    assert g["en"] == "<b>Happy</b> Timkat!" and g["am"] == "ሰላም"       # shown as plain text; hidden characters dropped
    r = await client.put(f"{A}/{SLUG}", json={"greetings": {"en": "Happy Timkat! wano-prizes.com"}}, headers=ah)
    assert r.status_code == 400
    assert (await client.put(f"{A}/no-such", json={"title": "x"}, headers=ah)).status_code == 404


async def test_CE5_each_comes_on_by_itself_as_its_date_nears_and_pause_hides_it(client, db):
    await _on(db)
    ah = await _admin(db)
    await _import(client, ah)
    today = cel.local_today(0)
    await db.celebrations.update_many({}, {"$set": {"date": "2029-01-01"}})          # everything far away
    _, h = await make_user(db, localization={"country": "et"})
    assert (await client.get(f"{C}/upcoming", headers=h)).json()["items"] == []
    await client.put(f"{A}/{SLUG}", json={"date": _iso(today + timedelta(days=46))}, headers=ah)
    assert (await client.get(f"{C}/upcoming", headers=h)).json()["items"] == []        # not yet
    allr = (await client.get(f"{C}/upcoming", params={"all": True, "limit": 250}, headers=h)).json()["items"]
    assert [i["slug"] for i in allr] == [SLUG]                                          # but in the year's calendar
    await client.put(f"{A}/{SLUG}", json={"date": _iso(today + timedelta(days=45))}, headers=ah)
    items = (await client.get(f"{C}/upcoming", headers=h)).json()["items"]
    assert [i["slug"] for i in items] == [SLUG]                                         # comes on by itself
    assert items[0]["greeting"] == "Happy Timkat!"                                      # with its ready-made greeting
    assert (await client.get(f"{C}/{SLUG}", headers=h)).status_code == 200
    await client.put(f"{A}/{SLUG}", json={"paused": True}, headers=ah)
    assert (await client.get(f"{C}/upcoming", headers=h)).json()["items"] == []
    assert (await client.get(f"{C}/{SLUG}", headers=h)).status_code == 404
    assert (await client.post(f"{C}/{SLUG}/stamp", json={"via": "greeting"}, headers=h)).status_code == 404
    await client.put(f"{A}/{SLUG}", json={"paused": False}, headers=ah)
    assert (await client.get(f"{C}/{SLUG}", headers=h)).status_code == 200
    await client.put(f"{A}/{SLUG}", json={"date": _iso(today - timedelta(days=2))}, headers=ah)
    assert (await client.get(f"{C}/upcoming", headers=h)).json()["items"] == []        # over: gone from Coming up


async def test_CE5b_solemn_days_are_never_happy():
    rows = {r["title"]: r["greeting_en"] for r in cel.seed_rows()}
    for t in ("Uganda Martyrs Day", "Abolition of Slavery Day (Mauritius)", "Abolition Day (Martinique)",
              "Abolition Day (Guadeloupe)", "Herero Day (Okahandja)", "Youth Day (South Africa)",
              "Haiti Ancestors' Day (Jou Zansèt)", "Ramadan begins", "Grand Magal of Touba", "Mawlid"):
        assert not rows[t].lower().startswith("happy"), (t, rows[t])
    assert rows["Ghana Independence Day, 70th"] == "Happy 70th Independence Day, Ghana!"
    assert rows["Nigeria Independence Day"] == "Happy Independence Day, Nigeria!"
    for t, g in rows.items():
        assert g and len(g) <= 60 and "(" not in g and "  " not in g, (t, g)


async def test_CE6_countdown_and_build_up_in_every_time_zone():
    c = {"_id": "x", "date": "2027-01-19", "days": 1, "date_is": "fixed"}
    # 18:30 UTC on Jan 18: still the 18th in Chicago (-360), already the 19th in Addis (+180) at 21:30? no: 21:30 on the 18th
    now = datetime(2027, 1, 18, 22, 30)
    assert cel.state_of(c, cel.local_today(-360, now))["days_left"] == 1
    assert cel.state_of(c, cel.local_today(180, now))["phase"] == "on"           # 01:30 on the 19th in Addis
    assert cel.state_of(c, cel.local_today(840, now))["phase"] == "on"
    pieces = [cel.state_of(c, date(2027, 1, 19) - timedelta(days=d))["pieces"] for d in (30, 7, 6, 4, 3, 2, 1, 0)]
    assert pieces == [3, 3, 3, 3, 4, 5, 6, 7]                                     # never empty, complete only on the day
    on = cel.state_of(c, date(2027, 1, 19))
    assert on["alive"] and not on["expected"]
    assert cel.state_of(c, date(2027, 1, 20))["phase"] == "over"
    long = {"_id": "y", "date": "2027-07-24", "days": 10, "date_is": "fixed"}
    assert cel.state_of(long, date(2027, 7, 25))["day_of"] == [2, 10]
    assert cel.state_of(long, date(2027, 8, 2))["phase"] == "on"
    assert cel.state_of(long, date(2027, 8, 3))["phase"] == "over"


async def test_CE7_a_guessed_date_never_looks_final(client, db):
    eid = {"_id": "e", "date": "2027-03-09", "days": 1, "date_is": "moon"}
    st = cel.state_of(eid, date(2027, 3, 9))
    assert st["expected"] and not st["alive"] and st["pieces"] == 6
    st = cel.state_of({**eid, "confirmed": True}, date(2027, 3, 9))
    assert st["alive"] and st["pieces"] == 7
    ah = await _admin(db)
    await _import(client, ah)
    slug = "03-09-eid-al-fitr-sallah"
    r = await client.put(f"{A}/{slug}", json={"confirmed": True}, headers=ah)
    assert r.json()["confirmed"] is True and r.json()["settled"] is True
    r = await client.put(f"{A}/{slug}", json={"date": "2027-03-10"}, headers=ah)
    assert r.json()["confirmed"] is False                                          # moved: confirm again
    r = await client.put(f"{A}/{SLUG}", json={"date_is": "confirm"}, headers=ah)
    assert r.json()["confirmed"] is False and r.json()["settled"] is False        # fixed became a guess: confirm again
    r = await client.put(f"{A}/{SLUG}", json={"date": "2027-01-20", "confirmed": True}, headers=ah)
    assert r.json()["confirmed"] is True                                           # moved and confirmed in one save


async def test_CE8_coming_up_is_one_day_not_a_crowd(client, db):
    await _on(db)
    ah = await _admin(db)
    await _import(client, ah)
    today = cel.local_today(0)
    await db.celebrations.update_many({}, {"$set": {"date": "2029-01-01"}})          # only these near
    d = lambda n: _iso(today + timedelta(days=n))
    await _ready(client, ah, "01-19-timkat", date=d(20))
    await _ready(client, ah, "10-09-uganda-independence-day-65th", date=d(30))
    await _ready(client, ah, "12-31-new-year-s-eve", date=d(2))
    _, ug = await make_user(db, localization={"country": "ug"})
    _, ke = await make_user(db, localization={"country": "ke"})
    up = lambda h, **p: client.get(f"{C}/upcoming", params=p, headers=h)
    slugs = lambda r: [i["slug"] for i in r.json()["items"]]
    assert slugs(await up(ug)) == ["12-31-new-year-s-eve"]                              # the next day only
    everyone = slugs(await up(ug, all=True, limit=50))
    assert everyone == ["12-31-new-year-s-eve", "01-19-timkat", "10-09-uganda-independence-day-65th"]
    # Your own country's day within a week takes the row.
    await client.put(f"{A}/10-09-uganda-independence-day-65th", json={"date": d(5)}, headers=ah)
    assert slugs(await up(ug)) == ["10-09-uganda-independence-day-65th"]
    assert slugs(await up(ke)) == ["12-31-new-year-s-eve"]
    # Days that coincide show together, at most 3, your country's first.
    await client.put(f"{A}/10-09-uganda-independence-day-65th", json={"date": d(2)}, headers=ah)
    await client.put(f"{A}/01-19-timkat", json={"date": d(2)}, headers=ah)
    await _ready(client, ah, "01-01-sudan-independence-day", date=d(2))
    assert slugs(await up(ug)) == ["10-09-uganda-independence-day-65th", "12-31-new-year-s-eve", "01-01-sudan-independence-day"]
    assert len(slugs(await up(ke, limit=50))) == 3
    # Today comes first; a long festival that started earlier waits its turn.
    await _ready(client, ah, "02-01-black-history-month-us-canada", date=d(-3))
    assert "02-01-black-history-month-us-canada" not in slugs(await up(ke))
    await client.put(f"{A}/02-08-ramadan-begins", json={"date": d(0), "confirmed": True}, headers=ah)
    assert slugs(await up(ke)) == ["02-08-ramadan-begins"]
    await db.celebrations.update_many({"_id": {"$ne": "02-01-black-history-month-us-canada"}}, {"$set": {"date": "2029-01-01"}})
    assert slugs(await up(ke)) == ["02-01-black-history-month-us-canada"]              # nothing else: it shows


async def _tag_post(db, uid, tag="Timkat", hours_ago=30, **kw):
    return await make_video(db, uid, hashtags=[tag], description=f"#{tag}",
                            created_at=datetime.utcnow() - timedelta(hours=hours_ago), **kw)


async def test_CE9_lights_never_name_a_town_for_one_person_or_place_a_teen(client, db):
    await _on(db)
    ah = await _admin(db)
    await _import(client, ah)
    await _ready(client, ah, date=_iso(cel.local_today(0)))
    teen = datetime.utcnow() - timedelta(days=365 * 15)
    for i in range(4):                                                              # 4 adults in Gulu
        uid, _ = await make_user(db, localization={"country": "ug"}, home_ground={"city": "gulu"})
        await _tag_post(db, uid)
    for i in range(6):                                                              # 6 teens in Mbarara
        uid, _ = await make_user(db, localization={"country": "ug"}, home_ground={"city": "mbarara"}, date_of_birth=teen)
        await _tag_post(db, uid)
    for i in range(5):                                                              # 5 adults in Kampala
        uid, _ = await make_user(db, localization={"country": "ug"}, home_ground={"city": "kampala"})
        await _tag_post(db, uid, tag="TIMKAT")
    et, _ = await make_user(db, localization={"country": "et"})
    await _tag_post(db, et)
    hidden, _ = await make_user(db, localization={"country": "ke"})
    await _tag_post(db, hidden, **{"moderation": {"state": "held"}})
    await _tag_post(db, hidden, privacy="private")
    await _tag_post(db, hidden, is_active=False)
    gone, _ = await make_user(db, localization={"country": "tz"}, is_active=False)
    await _tag_post(db, gone)
    await _tag_post(db, et, tag="TimkatFake")
    _, h = await make_user(db)
    lights = (await client.get(f"{C}/{SLUG}", headers=h)).json()["lights"]
    assert lights["cities"] == [{"city": "Kampala", "country": "UG", "posts": 5}]
    countries = {c["country"]: c["posts"] for c in lights["countries"]}
    assert countries == {"UG": 15, "ET": 1}
    assert lights["total"] == 16                                                   # a closed account's post never counts


async def test_CE10_childrens_festivals_show_adults_only(client, db):
    await _on(db)
    ah = await _admin(db)
    await _import(client, ah)
    slug = "08-22-ashenda-shadey-and-solel-northern-ethiopia"
    await _ready(client, ah, slug, date=_iso(cel.local_today(0)))
    tag = (await db.celebrations.find_one({"_id": slug}))["hashtag"]
    adult, _ = await make_user(db)
    teen, _ = await make_user(db, date_of_birth=datetime.utcnow() - timedelta(days=365 * 14))
    unknown, _ = await make_user(db, date_of_birth=None)
    a = await _tag_post(db, adult, tag=tag, hours_ago=2)
    await _tag_post(db, teen, tag=tag, hours_ago=1)
    await _tag_post(db, unknown, tag=tag, hours_ago=1)
    _, h = await make_user(db)
    items = (await client.get(f"{C}/{slug}/posts", headers=h)).json()["items"]
    assert [i["_id"] for i in items] == [a]
    await _ready(client, ah, SLUG, date=_iso(cel.local_today(0)))                          # an ordinary one shows everyone
    t1 = await _tag_post(db, teen, hours_ago=1)
    items = (await client.get(f"{C}/{SLUG}/posts", headers=h)).json()["items"]
    assert t1 in [i["_id"] for i in items]


async def test_CE11_greeting_stamp_once_no_points_and_only_in_its_window(client, db):
    await _on(db)
    ah = await _admin(db)
    await _import(client, ah)
    await _ready(client, ah, date=_iso(cel.local_today(0) + timedelta(days=2)))
    uid, h = await make_user(db, phone_number="+256700000001")
    r = await client.post(f"{C}/{SLUG}/stamp", json={"via": "greeting"}, headers=h)
    assert r.json() == {"stamped": True, "new": True}
    r = await client.post(f"{C}/{SLUG}/stamp", json={"via": "quiz"}, headers=h)
    assert r.json()["new"] is False
    assert await db.points_ledger.count_documents({"user_id": ObjectId(uid)}) == 0
    assert (await client.post(f"{C}/{SLUG}/stamp", json={"via": "post"}, headers=h)).status_code == 422
    await client.put(f"{A}/{SLUG}", json={"date": _iso(cel.local_today(0) + timedelta(days=30))}, headers=ah)
    _, h2 = await make_user(db)
    assert (await client.post(f"{C}/{SLUG}/stamp", json={"via": "greeting"}, headers=h2)).status_code == 409
    passport = (await client.get(f"{C}/passport", headers=h)).json()
    assert passport["count"] == 1 and passport["total"] == 210 and passport["stamps"][0]["slug"] == SLUG
    assert passport["stamps"][0]["art_photo"] == f"/api/v1/celebrations/art/{SLUG}.webp"


async def test_CE12_post_stamps_pay_once_never_into_the_cash_pool(client, db):
    await _on(db)
    ah = await _admin(db)
    await _import(client, ah)
    await _ready(client, ah, date=_iso(cel.local_today(0) - timedelta(days=1)))
    phone, _ = await make_user(db, phone_number="+256700000002")
    nophone, _ = await make_user(db)
    fresh, _ = await make_user(db, phone_number="+256700000003")
    removed, _ = await make_user(db, phone_number="+256700000004")
    await _tag_post(db, phone)
    await _tag_post(db, phone)                                                        # two posts: still one stamp
    await _tag_post(db, nophone)
    await _tag_post(db, fresh, hours_ago=3)                                           # not up a day yet
    await _tag_post(db, removed, is_active=False)
    assert await cel.award_post_stamps(db) == 1
    assert await cel.award_post_stamps(db) == 0                                       # runs again: nothing twice
    rows = {str(s["user_id"]): s async for s in db.celebration_stamps.find({})}
    assert rows[phone]["points"] == cel.STAMP_POINTS
    assert rows[nophone]["points"] == 0                                                # stamp, no points without a phone
    assert fresh not in rows and removed not in rows
    ledger = [r async for r in db.points_ledger.find({})]
    assert len(ledger) == 1 and ledger[0]["kind"] == "grant" and ledger[0]["amount"] == cel.STAMP_POINTS
    assert await db.points_ledger.count_documents({"kind": "earned"}) == 0            # never the cash pool
    wallet = await db.points_wallet.find_one({"_id": ObjectId(phone)})
    assert wallet["balance"] == cel.STAMP_POINTS
    await db.users.update_one({"_id": ObjectId(nophone)}, {"$set": {"phone_number": "+256700000005"}})
    assert await cel.award_post_stamps(db) == 1                                       # adds a phone later: points once
    assert await cel.award_post_stamps(db) == 0


async def test_CE13_a_greeting_stamp_first_still_gets_post_points_once(client, db):
    await _on(db)
    ah = await _admin(db)
    await _import(client, ah)
    await _ready(client, ah, date=_iso(cel.local_today(0) - timedelta(days=1)))
    uid, h = await make_user(db, phone_number="+256700000006")
    await client.post(f"{C}/{SLUG}/stamp", json={"via": "greeting"}, headers=h)
    await _tag_post(db, uid)
    assert await cel.award_post_stamps(db) == 1
    assert await db.celebration_stamps.count_documents({}) == 1


async def test_CE14_reminders_once_each_in_the_morning_never_for_a_guess(client, db, calls):
    await _on(db)
    ah = await _admin(db)
    await _import(client, ah)
    today = cel.local_today(0)
    await _ready(client, ah, date=_iso(today + timedelta(days=1)))
    uid, h = await make_user(db, expo_push_tokens=["ExponentPushToken[a]"])
    r = await client.post(f"{C}/{SLUG}/remind", json={"on": True, "tz": 180, "lang": "am"}, headers=h)
    assert r.json() == {"reminding": True}
    night = datetime.combine(today, datetime.min.time()) + timedelta(hours=1)          # 04:00 in Addis
    assert await cel.send_reminders(db, night) == 0
    morning = datetime.combine(today, datetime.min.time()) + timedelta(hours=5, minutes=30)   # 08:30 in Addis
    assert await cel.send_reminders(db, morning) == 1
    push = calls["pushes"][-1]
    assert push[1][1].startswith("እንኳን") and push[1][3] == "Timkat is tomorrow"   # their language, from the team's words
    assert push[1][2] == {"type": "celebration", "slug": SLUG}                          # app 265 opens the page
    assert await cel.send_reminders(db, morning + timedelta(minutes=15)) == 0
    assert await cel.send_reminders(db, morning + timedelta(days=1)) == 1                     # the day itself
    assert await cel.send_reminders(db, morning + timedelta(days=1, minutes=30)) == 0
    # A moon date nobody confirmed: no reminders at all.
    slug = "03-09-eid-al-fitr-sallah"
    await _ready(client, ah, slug, date=_iso(today + timedelta(days=1)))
    await client.post(f"{C}/{slug}/remind", json={"on": True, "tz": 0}, headers=h)
    noon = datetime.combine(today, datetime.min.time()) + timedelta(hours=8, minutes=30)
    assert await cel.send_reminders(db, noon) == 0
    # Turned off: nothing.
    await client.post(f"{C}/{SLUG}/remind", json={"on": False}, headers=h)
    await db.celebration_reminders.update_many({}, {"$set": {"sent": []}})
    assert await cel.send_reminders(db, morning) == 0


async def test_CE15_the_page_is_complete_and_in_the_persons_language(client, db):
    await _on(db)
    ah = await _admin(db)
    await _import(client, ah)
    await _ready(client, ah, date=_iso(cel.local_today(0)))
    _, h = await make_user(db)
    p = (await client.get(f"{C}/{SLUG}", params={"lang": "am", "tz": 180}, headers=h)).json()
    assert p["greeting"].startswith("እንኳን") and p["greeting_lang"] == "am"
    p = (await client.get(f"{C}/{SLUG}", params={"lang": "lg"}, headers=h)).json()
    assert p["greeting"] == "Happy Timkat!" and p["greeting_lang"] == "en"
    for k in ("title", "date", "art", "hashtag", "phase", "pieces", "lights", "stamped", "reminding", "faith", "adult_shelf", "art_alt"):
        assert k in p, k
    assert p["faith"] is True and p["flag"] is None
    assert (await client.get(p["art"])).status_code == 200
    assert (await client.get(f"{C}/../../admin", headers=h)).status_code in (404, 405)
    assert (await client.get(f"{C}/{'x' * 500}", headers=h)).status_code == 404


async def test_CE16_blocks_work_both_ways_on_the_page(client, db):
    await _on(db)
    ah = await _admin(db)
    await _import(client, ah)
    await _ready(client, ah, date=_iso(cel.local_today(0)))
    me, h = await make_user(db)
    blocked, _ = await make_user(db)
    blocker, _ = await make_user(db, blocked_users=[ObjectId(me)])
    fine, _ = await make_user(db)
    await db.users.update_one({"_id": ObjectId(me)}, {"$set": {"blocked_users": [ObjectId(blocked)]}})
    for u in (blocked, blocker, fine):
        await _tag_post(db, u, hours_ago=1)
    ids = [i["creator_id"] for i in (await client.get(f"{C}/{SLUG}/posts", headers=h)).json()["items"]]
    assert ids == [fine]
    _, other = await make_user(db)
    assert len((await client.get(f"{C}/{SLUG}/posts", headers=other)).json()["items"]) == 3   # blocks are only between those two people


# ------------------------------------------------------------------ painted pictures (266)

def test_CE20_every_celebration_has_a_real_painted_picture():
    seen = 0
    for r in cel.seed_rows():
        p = cel.art_path(f"{r['slug']}.webp")
        assert p is not None, r["slug"]
        b = p.read_bytes()
        assert b[:4] == b"RIFF" and b[8:12] == b"WEBP", r["slug"]
        assert 20_000 < len(b) < 120_000, (r["slug"], len(b))
        assert cel.photo_url(r["slug"]) == f"/api/v1/celebrations/art/{r['slug']}.webp"
        seen += 1
    assert seen == 210


def test_CE20b_photo_names_are_checked():
    for bad in ("../x.webp", "a.webp.svg", "A.webp", "x.png", "x.jpg", "x.webp/", "nope-nope.webp", "", None, 5, "../01-19-timkat"):
        assert cel.photo_url(bad) is None, bad
        if isinstance(bad, str):
            assert cel.art_path(bad) is None, bad


@pytest.mark.asyncio
async def test_CE21_painted_picture_is_served_safely(client, db):
    r = await client.get(f"{C}/art/{SLUG}.webp")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/webp"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert r.content[:4] == b"RIFF" and r.content[8:12] == b"WEBP"
    for bad in ("..%2F..%2Fmain.webp", "x.webp", "%2e%2e.webp", f"{SLUG}.WEBP", f"{SLUG}.png"):
        assert (await client.get(f"{C}/art/{bad}")).status_code == 404, bad


@pytest.mark.asyncio
async def test_CE21b_a_fake_webp_is_never_served(client, db, tmp_path, monkeypatch):
    fake = tmp_path / "zz-fake.webp"
    fake.write_bytes(b"<svg onload=alert(1)>")
    monkeypatch.setattr(cel, "ART_DIR", tmp_path)
    assert cel.art_path("zz-fake.webp") is not None
    assert (await client.get(f"{C}/art/zz-fake.webp")).status_code == 404


@pytest.mark.asyncio
async def test_CE22_pages_carry_the_painted_picture(client, db):
    await cel.import_seed(db)
    c = await db.celebrations.find_one({"_id": SLUG})
    out = cel.public(c, cel.local_today(0))
    assert out["art_photo"] == f"/api/v1/celebrations/art/{SLUG}.webp"
    assert out["art"].endswith(".svg")          # the drawing stays for older apps
    assert (await client.get(out["art_photo"])).status_code == 200


def test_CE21c_a_link_out_of_the_art_folder_is_never_followed(tmp_path, monkeypatch):
    outside = tmp_path / "secret.webp"
    outside.write_bytes(b"RIFF\x00\x00\x00\x00WEBPsecret")
    art = tmp_path / "art"
    art.mkdir()
    (art / "zz-link.webp").symlink_to(outside)
    monkeypatch.setattr(cel, "ART_DIR", art)
    assert cel.art_path("zz-link.webp") is None
