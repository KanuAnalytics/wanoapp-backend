"""Posts: writing on photo posts (app/services/post_writing.py, post_writing switch).
Lines under photos, colour cards, language, long write-ups; new accounts locked
out of long posts; politics allowed but not promoted; phone numbers off the
public web. With the switch off, photo posts behave exactly as before."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services import post_writing as pw
from app.services import public_site
from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio

POST = "/api/v1/videos/post"
OURS = "https://wano-africadev.lon1.cdn.digitaloceanspaces.com/wanoafrica-dospaces-key/photos/{}.webp"
LONG = ("My grandfather always said the River Nyamwamba remembers everything. Last May it came through our "
        "village at night. We carried the goats up to the church first, then the radio, then my little "
        "sister's school books. By morning the market was gone. But by evening every family on the hill had "
        "a plate of matooke for someone who had lost theirs.")


async def _on(db):
    await db.config.insert_one({"features": {pw.SWITCH: True}})


async def _writer(db, **extra):
    """An account old enough, with a post people watched: allowed to write."""
    uid, h = await make_user(db, created_at=datetime.now(timezone.utc) - timedelta(days=10), **extra)
    await make_video(db, uid, views_count=40)
    return uid, h


def _photo(n=2, **more):
    return {"media_type": "photo", "images": [OURS.format(i) for i in range(n)], **more}


async def _post(client, h, body):
    r = await client.post(POST, headers=h, json=body)
    return r


async def _doc(db, r):
    assert r.status_code == 201, r.text
    return await db.videos.find_one({"_id": ObjectId(r.json()["video_id"])})


# ---------------------------------------------------------------- switch off: nothing changes

async def test_switch_off_new_fields_refused_old_posts_unchanged(client, db):
    _, h = await _writer(db)
    for extra in ({"photo_lines": ["a"]}, {"card": "green"}, {"language": "Luganda"}):
        r = await _post(client, h, _photo(**extra, description="x"))
        assert r.status_code == 404, extra
    # A long caption with the switch off: posted as always, not marked, not limited.
    d = await _doc(db, await _post(client, h, _photo(description="vote vote election " + "x" * 4000)))
    assert "writing" not in d and "political" not in d


# ---------------------------------------------------------------- writing rules

async def test_lines_card_language_saved_and_cleaned(client, db):
    await _on(db)
    _, h = await _writer(db)
    d = await _doc(db, await _post(client, h, _photo(3, title="River", description=LONG,
                                                     photo_lines=["  The hill   above the river ", "", ""],
                                                     language=" Lukonzo ")))
    assert d["writing"] == {"lines": ["The hill above the river"], "language": "Lukonzo"}
    d = await _doc(db, await _post(client, h, _photo(1, title="Five things about Kampala", card="ocean")))
    assert d["writing"] == {"card": "ocean"} and d["media_type"] == "photo"


async def test_bad_writing_refused_with_a_message(client, db):
    await _on(db)
    _, h = await _writer(db)
    cases = [
        (_photo(1, photo_lines=["a", "b"]), "isn't in the post"),
        (_photo(1, photo_lines=["x" * (pw.LINE_MAX + 1)]), "up to"),
        (_photo(1, photo_lines=["order at www.shop.com"]), "Links"),
        (_photo(1, card="pink", title="t"), "card colours"),
        (_photo(1, card="green"), "title or some words"),
        (_photo(1, language="<script>"), "language"),
        (_photo(1, description="y" * (pw.TEXT_MAX + 1)), "5,000"),
        ({"media_type": "video", "remoteUrl": "https://videodelivery.net/a/manifest/video.m3u8",
          "remoteUrl_CF": "https://videodelivery.net/a/manifest/video.m3u8", "photo_lines": ["a"]}, "photo posts"),
    ]
    for body, words in cases:
        r = await _post(client, h, body)
        assert r.status_code == 400 and words in r.json()["detail"], (body, r.text)
    assert await db.videos.count_documents({"media_type": "photo"}) == 0


async def test_new_accounts_cannot_write_long_posts_or_cards(client, db):
    await _on(db)
    _, fresh = await make_user(db)                                   # brand new
    old_uid, unwatched = await make_user(db, created_at=datetime.now(timezone.utc) - timedelta(days=30))
    await make_video(db, old_uid, views_count=2)                     # old, but nobody watched
    for h in (fresh, unwatched):
        assert (await _post(client, h, _photo(description=LONG, language="Luganda"))).status_code == 403
        assert (await _post(client, h, _photo(description=LONG, photo_lines=["a"]))).status_code == 403
        assert (await _post(client, h, _photo(1, card="green", title="Hi"))).status_code == 403
        # What works today keeps working: short captions, and long captions on plain photo posts.
        assert (await _post(client, h, _photo(description="Sunday at the lake"))).status_code == 201
        assert (await _post(client, h, _photo(description=LONG))).status_code == 201
    _, ok = await _writer(db)
    assert (await _post(client, ok, _photo(description=LONG, language="Luganda"))).status_code == 201


# ---------------------------------------------------------------- politics: allowed, not promoted

@pytest.mark.parametrize("text,expected", [
    ("Say no to bad government", True),
    ("LATTER TO MR PRESIDENT...", True),
    ("My said tinubu must go", True),
    ("GO VOTE! Our ancestors fought for this election", True),
    ("Big Tiger UG is a Ugandan singer... political songs, club president", False),
    ("Governor: the government will support healthcare (a drama script)", False),
    ("Voting for the best rolex in Kampala, who wins?", False),
    ("Rwanda government provides these houses for people to live in freely", False),
    ("My mother's groundnut sauce", False),
])
def test_political_check_on_real_wano_captions(text, expected):
    assert pw.political(text) is expected


async def test_political_post_kept_out_of_discovery_but_followers_see_it(client, db):
    await _on(db)
    writer, h = await _writer(db)
    pol = await _doc(db, await _post(client, h, _photo(description="Say no to bad government")))
    plain = await _doc(db, await _post(client, h, _photo(description="Matooke for dinner")))
    assert pol["political"] is True and "political" not in plain

    from app.services import creators, for_you, trending
    found = {d["_id"] for d in await db.videos.find(for_you.discover_filter()).to_list(50)}
    assert plain["_id"] in found and pol["_id"] not in found
    assert pol["_id"] not in {d["_id"] for d in await db.videos.find(trending._showable()).to_list(50)}
    fv = {d["_id"] for d in await creators.first_viewers(db, [], None)}
    assert pol["_id"] not in fv

    # New tab: strangers don't get it; followers do; the profile always shows it.
    ids = lambda r: {v["id"] for v in r.json()}
    _, stranger = await make_user(db)
    seen = ids(await client.get("/api/v1/feed/", headers=stranger, params={"limit": 50}))
    assert str(pol["_id"]) not in seen and str(plain["_id"]) in seen
    fan_id, fan = await make_user(db, following=[writer])
    assert str(pol["_id"]) in ids(await client.get("/api/v1/feed/", headers=fan, params={"limit": 50}))
    prof = await client.get("/api/v1/feed/", headers=stranger, params={"user_id": writer, "limit": 50})
    assert str(pol["_id"]) in ids(prof)


async def test_admin_can_mark_either_way(client, db):
    await _on(db)
    _, h = await _writer(db)
    pol = await _doc(db, await _post(client, h, _photo(description="Say no to bad government")))
    _, ah = await make_user(db, user_type="admin")
    assert (await client.get("/api/v1/admin/posts/political", headers=h)).status_code == 403
    r = (await client.get("/api/v1/admin/posts/political", headers=ah)).json()
    assert r["on"] is True and [i["id"] for i in r["items"]] == [str(pol["_id"])] and r["items"][0]["by"] == "auto"
    r = await client.post(f"/api/v1/admin/posts/{pol['_id']}/political", headers=ah, json={"political": False})
    assert r.status_code == 200
    assert (await db.videos.find_one({"_id": pol["_id"]}))["political"] is False
    assert (await client.get("/api/v1/admin/posts/political", headers=ah)).json()["items"] == []
    assert await db.admin_log.count_documents({"action": "post_political"}) == 1
    bad = await client.post(f"/api/v1/admin/posts/{ObjectId()}/political", headers=ah, json={"political": True})
    assert bad.status_code == 404


# ---------------------------------------------------------------- the app gets the writing

async def test_feed_and_single_post_carry_the_writing(client, db):
    await _on(db)
    _, h = await _writer(db)
    d = await _doc(db, await _post(client, h, _photo(2, description=LONG, photo_lines=["Hill", "Pot"],
                                                     language="Lukonzo")))
    _, viewer = await make_user(db)
    feed = (await client.get("/api/v1/feed/", headers=viewer, params={"limit": 50})).json()
    item = next(v for v in feed if v["id"] == str(d["_id"]))
    assert item["writing"] == {"lines": ["Hill", "Pot"], "language": "Lukonzo"}
    one = (await client.get(f"/api/v1/videos/{d['_id']}", headers=viewer)).json()
    assert one["writing"] == {"lines": ["Hill", "Pot"], "language": "Lukonzo"}
    # Posts without writing: null, as before.
    old = await make_video(db, str(ObjectId()))
    assert (await client.get(f"/api/v1/videos/{old}", headers=viewer)).json().get("writing") is None


# ---------------------------------------------------------------- the open web

def test_phone_numbers_and_emails_hidden_links_kept():
    m = public_site.masked
    assert m("Pleasant Glow Wigs WhatsApp: 08012345678 Instagram") == "Pleasant Glow Wigs WhatsApp: ••• Instagram"
    assert m("Call me for your event decoration 0903 398 3389 kingsley") == "Call me for your event decoration ••• kingsley"
    assert m("Mobile Money: 0772123456 / 0701234567") == "Mobile Money: ••• / •••"
    assert "me@shop.ug" not in m("write to me@shop.ug")
    for keep in ("apps.apple.com/app/wano-app/id6740012345", "song?share-user-id=123456789",
                 "Kampala 1990-2000", "Tickets UGX 50,000", "Friday 27 November 2026 12:00"):
        assert m(keep) == keep


async def test_share_page_hides_numbers_and_carries_lines(client, db):
    await _on(db)
    uid, h = await _writer(db)
    d = await _doc(db, await _post(client, h, _photo(2, title="Wigs", description="New wigs! WhatsApp 0772123456",
                                                     photo_lines=["Call 0772 123 456", "Bounce curls"])))
    page = await public_site.video(db, str(d["_id"]))
    assert page["limited"] is False and "0772" not in page["description"] and "•••" in page["description"]
    assert page["writing"]["lines"] == ["Call •••", "Bounce curls"]
    # Under-18 writers: still nothing but "limited", as before.
    kid, kh = await make_user(db, date_of_birth=datetime(2012, 1, 1))
    k = await make_video(db, kid, media_type="photo", images=[OURS.format(1)], writing={"lines": ["me"]})
    assert await public_site.video(db, k) == {"_id": k, "limited": True}


# ---------------------------------------------------------------- deep pressure test (1 Dec): ways round it

async def test_longest_real_captions_still_post_with_switch_on(client, db):
    """Real Wano captions reach about 3,900 characters; they must not start failing."""
    await _on(db)
    _, h = await make_user(db)                                     # even a brand-new account
    assert (await _post(client, h, _photo(description="w" * 3916))).status_code == 201


async def test_client_cannot_set_political_or_writing_itself(client, db):
    await _on(db)
    _, h = await _writer(db)
    d = await _doc(db, await _post(client, h, _photo(description="Say no to bad government",
                                                     political=False, political_by="admin",
                                                     writing={"card": "green", "lines": ["x"]})))
    assert d["political"] is True and "political_by" not in d and "writing" not in d


async def test_editing_is_checked_like_posting(client, db):
    await _on(db)
    _, h = await _writer(db)
    d = await _doc(db, await _post(client, h, _photo(2, description="Hello")))
    put = lambda body: client.put(f"/api/v1/videos/{d['_id']}", headers=h, json=body)
    # Edit into politics: marked. Edit back: unmarked.
    assert (await put({"description": "Say no to bad government"})).status_code == 200
    assert (await db.videos.find_one({"_id": d["_id"]}))["political"] is True
    assert (await put({"description": "Matooke for dinner"})).status_code == 200
    assert (await db.videos.find_one({"_id": d["_id"]}))["political"] is False
    # Too long: refused, and nothing changed.
    r = await put({"description": "z" * (pw.TEXT_MAX + 1)})
    assert r.status_code == 400 and (await db.videos.find_one({"_id": d["_id"]}))["description"] == "Matooke for dinner"
    # Lines: set, cleaned, cleared; can't add more lines than photos.
    assert (await put({"photo_lines": [" Hill ", "Pot"]})).status_code == 200
    assert (await db.videos.find_one({"_id": d["_id"]}))["writing"]["lines"] == ["Hill", "Pot"]
    assert (await put({"photo_lines": ["a", "b", "c"]})).status_code == 400
    assert (await put({"photo_lines": []})).status_code == 200
    assert (await db.videos.find_one({"_id": d["_id"]}))["writing"]["lines"] == []


async def test_admin_decision_survives_edits_the_right_way(client, db):
    await _on(db)
    _, h = await _writer(db)
    _, ah = await make_user(db, user_type="admin")
    d = await _doc(db, await _post(client, h, _photo(description="Matooke for dinner")))
    put = lambda body: client.put(f"/api/v1/videos/{d['_id']}", headers=h, json=body)
    # Admin says political: the writer can't edit their way out of it.
    await client.post(f"/api/v1/admin/posts/{d['_id']}/political", headers=ah, json={"political": True})
    await put({"description": "Just food, honestly"})
    assert (await db.videos.find_one({"_id": d["_id"]}))["political"] is True
    # Admin says not political: new political words still count.
    await client.post(f"/api/v1/admin/posts/{d['_id']}/political", headers=ah, json={"political": False})
    await put({"description": "Say no to bad government"})
    assert (await db.videos.find_one({"_id": d["_id"]}))["political"] is True


async def test_graphql_edit_is_checked_too(client, db):
    await _on(db)
    uid, h = await _writer(db)
    d = await _doc(db, await _post(client, h, _photo(description="Hello")))
    q = 'mutation {{ updateVideo(videoId: "{}", input: {{description: "{}"}}) {{ id }} }}'
    r = await client.post("/graphql", headers=h, json={"query": q.format(d["_id"], "Say no to bad government")})
    assert r.status_code == 200 and not r.json().get("errors"), r.text
    assert (await db.videos.find_one({"_id": d["_id"]}))["political"] is True
    r = await client.post("/graphql", headers=h, json={"query": q.format(d["_id"], "z" * (pw.TEXT_MAX + 1))})
    assert "5,000" in r.text and (await db.videos.find_one({"_id": d["_id"]}))["description"] == "Say no to bad government"


async def test_switch_off_edits_unchanged(client, db):
    _, h = await make_user(db)
    vid = await make_video(db, (await db.users.find_one({}))["_id"].__str__(), media_type="photo",
                           images=[OURS.format(1)])
    uid = str((await db.users.find_one({}))["_id"])
    r = await client.put(f"/api/v1/videos/{vid}", headers=h, json={"description": "Say no to bad government"})
    v = await db.videos.find_one({"_id": ObjectId(vid)})
    assert "political" not in v
    assert (await client.put(f"/api/v1/videos/{vid}", headers=h, json={"photo_lines": ["a"]})).status_code in (403, 404)


async def test_share_page_hides_numbers_escapes_and_shows_lines(client, db):
    await _on(db)
    _, h = await _writer(db)
    d = await _doc(db, await _post(client, h, _photo(2, title="Wigs <b>sale</b>",
                                                     description="First paragraph.\n\nCall 0772 123 456 now. <script>x()</script>",
                                                     photo_lines=["<img src=x onerror=alert(1)>", "Bounce curls 0701234567"])))
    page = (await client.get(f"/v/{d['_id']}")).text
    assert "0772" not in page and "0701234567" not in page and "•••" in page
    assert "<script>x()" not in page and "<img src=x" not in page and "&lt;img src=x" in page
    assert "<p>First paragraph.</p>" in page and "Bounce curls •••" in page


def test_weird_input_is_safe():
    # Zero-width and right-to-left marks, emoji, 10,000-char lines: no crash, clear answers.
    assert pw.political("\u200bM\u200buseveni") is True                     # invisible characters don't hide it
    assert pw.political("Musévéni rally") is True and pw.political("ＭＵＳＥＶＥＮＩ") is True
    assert pw.political("MUSEVENI") is True
    assert pw.political("") is False and pw.political(None) is False
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        pw._check_lines(["x" * 10000], 1)
    assert pw._check_lines(["\u202eabc", "🙂"], 2) == ["\u202eabc", "🙂"]
