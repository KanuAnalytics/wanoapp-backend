"""language_hop (app 2.3.84): feeds by spoken language and the language of a post.

Pressure points:
- switch off: every endpoint 404, the feed refuses ?language, and a post sent with a
  language posts normally with nothing stored (an early app can't break posting);
- testers-only reaches testers only;
- a troll: can't set the language of someone else's post, can't flip a post's language
  more than three times, made-up codes and injection refused, held/private/political
  posts stay out of language feeds, a creator's own "spoken" beats a stray hashtag;
- a first-timer: only languages with a full feed are listed (one account posting 30
  times doesn't make a feed), English is never listed;
- the whole thing holds up over 100 random rounds.
"""

import random
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import language_hop as svc
from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
L = "/api/v1/language-hop"
POST = "/api/v1/videos/post"
OURS = "https://wano-africadev.lon1.cdn.digitaloceanspaces.com/wanoafrica-dospaces-key/photos/{}.webp"


async def _switch(db, on=True, testers=None):
    svc.reset_cache()
    await db.config.delete_many({})
    doc = {"features": {svc.SWITCH: bool(on and testers is None)}}
    if testers is not None:
        doc["features_testers_only"] = {svc.SWITCH: True}
        doc["feature_testers"] = testers
    await db.config.insert_one(doc)


async def _person(db, **kw):
    return await make_user(db, created_at=datetime.now(timezone.utc) - timedelta(days=30), **kw)


def _ids(r):
    return {v.get("id") or v.get("_id") for v in r.json()}


def _photo(**more):
    return {"media_type": "photo", "images": [OURS.format(i) for i in range(2)], "description": "hi", **more}


async def test_off_is_404_everywhere_and_posts_still_work(client, db):
    await _switch(db, on=False)
    uid, h = await _person(db)
    assert (await client.get(f"{L}/languages")).status_code == 404
    assert (await client.get(f"{L}/feeds")).status_code == 404
    assert (await client.get("/api/v1/feed/?language=lg", headers=h)).status_code == 404
    vid = await make_video(db, uid)
    assert (await client.put(f"{L}/videos/{vid}", headers=h, json={"spoken": "lg"})).status_code == 404
    r = await client.post(POST, headers=h, json=_photo(spoken="lg"))
    assert r.status_code == 201, r.text
    d = await db.videos.find_one({"_id": ObjectId(r.json()["video_id"])})
    assert "spoken" not in d


async def test_post_with_spoken_language_and_bad_codes(client, db):
    await _switch(db)
    _, h = await _person(db)
    r = await client.post(POST, headers=h, json=_photo(spoken=" LG "))
    assert r.status_code == 201, r.text
    assert (await db.videos.find_one({"_id": ObjectId(r.json()["video_id"])}))["spoken"] == "lg"
    for bad in ["xx", "$ne", "klingon"]:
        r = await client.post(POST, headers=h, json=_photo(spoken=bad))
        assert r.status_code == 400, (bad, r.text)
    langs = (await client.get(f"{L}/languages")).json()["languages"]
    names = {x["code"]: x["name"] for x in langs}
    assert names["lg"] == "Luganda" and names["en"] == "English"
    # The big African languages are all there.
    for code in ("sw", "yo", "ha", "ig", "am", "om", "zu", "xh", "sn", "ff", "wo", "ln", "rw", "so", "tw", "ber"):
        assert code in names, code
    assert len(langs) == len(set(names)) == len(svc.LANGUAGES)
    # A Ugandan account sees Uganda's languages first; signed out, the plain order.
    signed_in = (await client.get(f"{L}/languages", headers=h)).json()["languages"]
    assert [x["code"] for x in signed_in[:6]] == ["lg", "sw", "nyn", "xog", "teo", "ach"]
    assert all(x["local"] for x in signed_in[:7]) and not signed_in[7]["local"]
    assert langs[0]["code"] == "sw" and not any(x["local"] for x in langs)


async def test_only_the_creator_sets_it_and_only_three_times(client, db):
    await _switch(db)
    me, h = await _person(db)
    _, other = await _person(db)
    vid = await make_video(db, me)
    assert (await client.put(f"{L}/videos/{vid}", headers=other, json={"spoken": "sw"})).status_code == 403
    assert (await client.put(f"{L}/videos/{ObjectId()}", headers=h, json={"spoken": "sw"})).status_code == 404
    assert (await client.put(f"{L}/videos/nope", headers=h, json={"spoken": "sw"})).status_code == 400
    assert (await client.put(f"{L}/videos/{vid}", headers=h, json={"spoken": "zz"})).status_code == 400
    assert (await client.put(f"{L}/videos/{vid}", headers=h, json={"spoken": {"$gt": ""}})).status_code in (400, 422)
    r = await client.put(f"{L}/videos/{vid}", headers=h, json={"spoken": "sw"})
    assert r.json() == {"spoken": "sw", "changes_left": 2}
    # The same value again costs nothing.
    assert (await client.put(f"{L}/videos/{vid}", headers=h, json={"spoken": "sw"})).json()["changes_left"] == 2
    assert (await client.put(f"{L}/videos/{vid}", headers=h, json={"spoken": "lg"})).json()["changes_left"] == 1
    assert (await client.put(f"{L}/videos/{vid}", headers=h, json={"spoken": None})).json() == {"spoken": None, "changes_left": 0}
    assert "spoken" not in await db.videos.find_one({"_id": ObjectId(vid)})
    assert (await client.put(f"{L}/videos/{vid}", headers=h, json={"spoken": "yo"})).status_code == 429
    signed_out = await client.put(f"{L}/videos/{vid}", json={"spoken": "yo"})
    assert signed_out.status_code == 401


async def test_language_feed_membership(client, db):
    await _switch(db)
    _, h = await _person(db)

    async def c_():
        # A creator each: the New feed holds back a creator's posts past their daily cap.
        return (await _person(db))[0]
    said = await make_video(db, await c_(), spoken="lg", isReadyToStream=True)
    tagged = await make_video(db, await c_(), hashtags=["Luganda"], isReadyToStream=True)
    written = await make_video(db, await c_(), writing={"language": "luganda"}, isReadyToStream=True)
    # The creator said Swahili: a #luganda tag doesn't pull it into Luganda.
    other = await make_video(db, await c_(), spoken="sw", hashtags=["luganda"], isReadyToStream=True)
    plain = await make_video(db, await c_(), isReadyToStream=True)
    held = await make_video(db, await c_(), spoken="lg", reach_limited=True, isReadyToStream=True)
    private = await make_video(db, await c_(), spoken="lg", privacy="private", isReadyToStream=True)
    political = await make_video(db, await c_(), spoken="lg", political=True, isReadyToStream=True)
    gone = await make_video(db, await c_(), spoken="lg", is_active=False, isReadyToStream=True)
    r = await client.get("/api/v1/feed/?language=lg&limit=50", headers=h)
    assert r.status_code == 200, r.text
    assert _ids(r) == {said, tagged, written}
    r = await client.get("/api/v1/feed/?language=sw&limit=50", headers=h)
    assert _ids(r) == {other}
    assert (await client.get("/api/v1/feed/?language=xx", headers=h)).status_code == 400
    assert (await client.get("/api/v1/feed/?language=$ne", headers=h)).status_code == 400
    assert {plain, held, private, political, gone}.isdisjoint(_ids(r))


async def test_feeds_list_only_full_languages_and_never_english(client, db):
    await _switch(db)
    # Swahili: 4 creators x 3 posts -> 12 posts from 4 creators: listed.
    for _ in range(4):
        c, _ = await _person(db)
        for _ in range(3):
            await make_video(db, c, spoken="sw", isReadyToStream=True)
    # Yoruba: one account posting 30 times counts as 5: not listed.
    y, _ = await _person(db)
    for _ in range(30):
        await make_video(db, y, hashtags=["yoruba"], isReadyToStream=True)
    # English: plenty, never listed.
    for _ in range(4):
        c, _ = await _person(db)
        for _ in range(5):
            await make_video(db, c, spoken="en", isReadyToStream=True)
    # Old Luganda posts don't count.
    old = datetime.utcnow() - timedelta(days=60)
    for _ in range(5):
        c, _ = await _person(db)
        for _ in range(4):
            await make_video(db, c, spoken="lg", created_at=old, isReadyToStream=True)
    got = (await client.get(f"{L}/feeds")).json()["languages"]
    assert [x["code"] for x in got] == ["sw"] and got[0]["name"] == "Swahili" and got[0]["posts"] == 12


async def test_testers_only(client, db):
    t, th = await _person(db)
    _, h = await _person(db)
    await _switch(db, testers=[t])
    assert (await client.get("/api/v1/feed/?language=lg", headers=h)).status_code == 404
    assert (await client.get("/api/v1/feed/?language=lg", headers=th)).status_code == 200
    vid = await make_video(db, t)
    assert (await client.put(f"{L}/videos/{vid}", headers=th, json={"spoken": "lg"})).status_code == 200


async def test_100_random_rounds(client, db):
    await _switch(db)
    rnd = random.Random(84)
    _, h = await _person(db)
    creators = [(await _person(db))[0] for _ in range(6)]
    codes = [c for c, _, _ in svc.LANGUAGES]
    expected = {c: set() for c in codes}
    now = datetime.utcnow()
    for i in range(100):
        c = rnd.choice(creators)
        # Spread over days past the New feed's flood window, so its daily cap doesn't hide any.
        at = now - timedelta(days=8 + i % 20, minutes=i)
        kind = rnd.random()
        lang = rnd.choice(codes)
        if kind < 0.4:
            vid = await make_video(db, c, spoken=lang, isReadyToStream=True, created_at=at)
            expected[lang].add(vid)
        elif kind < 0.7 and svc.WORDS[lang]:
            vid = await make_video(db, c, hashtags=[rnd.choice(svc.WORDS[lang]).upper()], isReadyToStream=True, created_at=at)
            expected[lang].add(vid)
        elif kind < 0.85:
            await make_video(db, c, spoken=lang, privacy="private", isReadyToStream=True, created_at=at)
        else:
            await make_video(db, c, isReadyToStream=True, created_at=at)
    for code in rnd.sample(codes, 6):
        r = await client.get(f"/api/v1/feed/?language={code}&limit=50", headers=h)
        assert r.status_code == 200
        assert _ids(r) == expected[code], code
