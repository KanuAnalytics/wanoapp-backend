"""Chats that feel like the big apps (switch "chat_look", Dec 2026, app 2.3.82).

Attacks: switch off; a scam link dressed up as YouTube (look-alike host, @-trick,
http to an internal address); the server being made to visit a stranger's URL;
a provider returning junk or an http picture; hammering previews; "here now"
leaking who is around, or counting people who left or were banned."""

from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from tests.pressure.conftest import make_user
from tests.pressure.test_groups import G, _join, _make
from app.services import link_preview as lp

pytestmark = pytest.mark.asyncio
LP = "/api/v1/link-preview"


async def _on(db, *keys):
    await db.config.insert_one({"features": {k: True for k in keys}})


async def test_l1_off_404(client, db):
    _, h = await make_user(db)
    r = await client.get(LP, params={"url": "https://youtu.be/zQWqtPO9ZSY"}, headers=h)
    assert r.status_code == 404


async def test_l2_lookalikes_get_plain_card_and_no_fetch(db):
    await _on(db, "chat_look")
    uid, _ = await make_user(db)
    calls = []

    async def fetch(endpoint, url):
        calls.append(url)
        return {"title": "Fake", "thumbnail_url": "https://i.ytimg.com/x.jpg"}

    for u in ["https://youtube.com.evil.io/watch?v=1", "https://y0utube.com/watch?v=1", "https://notyoutube.com/x",
              "https://example.org/a", "http://169.254.169.254/latest/meta-data", "http://localhost:8000/admin"]:
        try:
            card = await lp.preview(db, uid, u, fetch=fetch)
        except HTTPException as e:   # "localhost" isn't even a web address
            assert e.status_code == 422, u
            continue
        assert card["kind"] == "plain" and card["title"] is None and card["thumb"] is None, u
    assert calls == []   # the server never visited any of them


async def test_l3_at_trick_warns(db):
    await _on(db, "chat_look")
    uid, _ = await make_user(db)
    card = await lp.preview(db, uid, "https://www.youtube.com@evil.io/watch", fetch=None)
    assert card["kind"] == "plain" and card["warn"] and card["host"] == "evil.io"


async def test_l4_real_youtube_rich_and_cached(db):
    await _on(db, "chat_look")
    uid, _ = await make_user(db)
    calls = []

    async def fetch(endpoint, url):
        calls.append(endpoint)
        return {"title": "She Loving It ft Cindy Sanyu", "author_name": "Silver Star", "thumbnail_url": "https://i.ytimg.com/vi/z/hq.jpg"}

    u = "https://youtu.be/zQWqtPO9ZSY?is=ZXGpJnrcPpwxdjGN"
    a = await lp.preview(db, uid, u, fetch=fetch)
    b = await lp.preview(db, uid, u, fetch=fetch)
    assert a == b and a["kind"] == "rich" and a["site"] == "YouTube" and a["by"] == "Silver Star"
    assert calls == ["https://www.youtube.com/oembed?format=json&url="]   # asked YouTube once


async def test_l5_junk_from_provider(db):
    await _on(db, "chat_look")
    uid, _ = await make_user(db)

    async def fetch(endpoint, url):
        return {"title": "x" * 999, "thumbnail_url": "http://insecure/x.jpg", "author_name": 5}

    card = await lp.preview(db, uid, "https://www.tiktok.com/@a/video/1", fetch=fetch)
    assert len(card["title"]) == 120 and card["thumb"] is None and card["by"] is None


async def test_l6_failed_provider_still_a_card(db):
    await _on(db, "chat_look")
    uid, _ = await make_user(db)

    async def fetch(endpoint, url):
        return None

    card = await lp.preview(db, uid, "https://open.spotify.com/track/1", fetch=fetch)
    assert card["site"] == "Spotify" and card["title"] is None


async def test_l7_hammering_is_capped(db):
    await _on(db, "chat_look")
    uid, _ = await make_user(db)
    calls = []

    async def fetch(endpoint, url):
        calls.append(url)
        return {"title": "t"}

    for i in range(lp.PER_MINUTE + 10):
        await lp.preview(db, uid, f"https://vimeo.com/{i}", fetch=fetch)
    assert len(calls) <= lp.PER_MINUTE


async def test_l8_not_a_link(client, db):
    await _on(db, "chat_look")
    _, h = await make_user(db)
    for u in ["javascript:alert(1)", "ftp://x.com/a", "https://", "https://exa mple.com"]:
        r = await client.get(LP, params={"url": u + "        "}, headers=h)
        assert r.status_code == 422, u


async def test_l9_here_now_count_only(client, db):
    await _on(db, "chat_look", "groups")
    adult = datetime.utcnow() - timedelta(days=365 * 25)
    owner, ho = await make_user(db, date_of_birth=adult)
    g = await _make(client, ho)
    assert (await client.get(f"{G}/{g['id']}", headers=ho)).json()["here_now"] is None   # alone: nothing shown
    _, hb = await make_user(db, date_of_birth=adult)
    await _join(client, hb, g["id"])
    await client.get(f"{G}/{g['id']}/messages", headers=hb)
    out = (await client.get(f"{G}/{g['id']}", headers=ho)).json()
    assert out["here_now"] == 2 and "here" not in str(out.get("members_list", ""))
    # someone who opened it an hour ago isn't "here now"
    await db.group_members.update_many({}, {"$set": {"last_read": datetime.utcnow() - timedelta(hours=1)}})
    assert (await client.get(f"{G}/{g['id']}", headers=ho)).json()["here_now"] is None


async def test_l10_here_now_off(client, db):
    await _on(db, "groups")
    adult = datetime.utcnow() - timedelta(days=365 * 25)
    _, ho = await make_user(db, date_of_birth=adult)
    g = await _make(client, ho)
    assert (await client.get(f"{G}/{g['id']}", headers=ho)).json().get("here_now") is None
