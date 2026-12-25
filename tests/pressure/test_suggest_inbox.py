"""Suggested searches + system notifications (app 2.3.82, Dec 2026).

Attacks and first-timers:
- one person (or two) spamming their own tag can't make it trend; 3 creators can
- political and rude tags never trend; held/private/political posts don't count
- under-16 or unknown-birthday creators are never suggested; nor someone I follow,
  blocked, or myself
- a guest gets suggestions too; switch off -> 404
- system list: only my own notices; an undone warning never shows; a warning
  before its undo window passes doesn't show; someone else's notice never shows
- a brand-new account sees a welcome note, not an empty list; unread counts
  drop to 0 after opening
"""

from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video
from app.services import search_suggest

pytestmark = pytest.mark.asyncio
SS = "/api/v1/search/suggestions"
SYS = "/api/v1/notifications/system"


async def _on(db, *keys):
    await db.config.delete_many({})
    await db.config.insert_one({"features": {k: True for k in keys}})
    search_suggest.clear_cache()


async def _creator(db, n, **kw):
    uid, h = await make_user(db, username=f"maker{n}", **kw)
    return uid, h


async def test_s1_trending_needs_three_creators(client, db):
    await _on(db, "search_suggest")
    a, _ = await _creator(db, 1)
    b, _ = await _creator(db, 2)
    c, _ = await _creator(db, 3)
    for _ in range(30):                                      # one spammer, 30 posts
        await make_video(db, a, hashtags=["buymystuff"], views_count=1000)
    for uid in (a, b):
        await make_video(db, uid, hashtags=["twoonly"], views_count=500)
    for uid in (a, b, c):
        await make_video(db, uid, hashtags=["KampalaNights"], views_count=100)
    r = await client.get(SS)
    assert r.status_code == 200, r.text
    tags = [t["tag"] for t in r.json()["trending"]]
    assert "KampalaNights" in tags
    assert "buymystuff" not in tags and "twoonly" not in tags


async def test_s2_political_rude_hidden_posts_dont_trend(client, db):
    await _on(db, "search_suggest")
    ids = [(await _creator(db, i))[0] for i in range(4)]
    for uid in ids[:3]:
        await make_video(db, uid, hashtags=["election2026"])
        await make_video(db, uid, hashtags=["shit_talk"])
        await make_video(db, uid, hashtags=["secretparty"], privacy="private")
        await make_video(db, uid, hashtags=["heldtag"], moderation={"state": "held"})
        await make_video(db, uid, hashtags=["polpost"], political=True)
    tags = [t["tag"] for t in (await client.get(SS)).json()["trending"]]
    for bad in ("election2026", "shit_talk", "secretparty", "heldtag", "polpost"):
        assert bad not in tags


async def test_s3_creators_safe_and_personal(client, db):
    await _on(db, "search_suggest")
    me, hme = await make_user(db, username="viewer")
    good, _ = await _creator(db, 1)
    teen, _ = await _creator(db, 2, date_of_birth=datetime.utcnow() - timedelta(days=365 * 14))
    nobday, _ = await _creator(db, 3, date_of_birth=None)
    followed, _ = await _creator(db, 4)
    blocker, _ = await _creator(db, 5, blocked_users=[ObjectId(me)])
    for uid in (good, teen, nobday, followed, blocker, me):
        for _ in range(2):
            await make_video(db, uid, views_count=100)
    await db.users.update_one({"_id": ObjectId(me)}, {"$set": {"following": [ObjectId(followed)]}})
    names = [c["username"] for c in (await client.get(SS, headers=hme)).json()["creators"]]
    assert names == ["maker1"]
    # a guest sees the followed one too, never the teen or no-birthday account
    guest = {c["username"] for c in (await client.get(SS)).json()["creators"]}
    assert "maker2" not in guest and "maker3" not in guest and "maker4" in guest


async def test_s4_off_is_404(client, db):
    await _on(db)
    _, h = await make_user(db)
    assert (await client.get(SS)).status_code == 404
    assert (await client.get(SYS, headers=h)).status_code == 404


async def test_n1_welcome_for_new_user_and_unread(client, db):
    await _on(db, "system_inbox")
    _, h = await make_user(db)
    j = (await client.get(SYS, headers=h)).json()
    assert [i["id"] for i in j["items"]] == ["welcome"] and j["unread"] == 1
    assert (await client.post(f"{SYS}/seen", headers=h)).status_code == 200
    assert (await client.get(SYS, headers=h)).json()["unread"] == 0


async def test_n2_only_my_standing_notices(client, db):
    await _on(db, "system_inbox")
    me, h = await make_user(db)
    other, _ = await make_user(db)
    now = datetime.utcnow()
    done = (await db.mod_actions.insert_one({"kind": "warn", "target_user": ObjectId(me), "state": "done",
                                             "at": now - timedelta(days=1)})).inserted_id
    undone = (await db.mod_actions.insert_one({"kind": "warn", "target_user": ObjectId(me), "state": "undone",
                                               "at": now - timedelta(days=1)})).inserted_id
    await db.warnings.insert_one({"user": ObjectId(me), "action": done, "title": "Be kind", "text": "t",
                                  "at": now - timedelta(days=1), "visible_after": now - timedelta(hours=1)})
    await db.warnings.insert_one({"user": ObjectId(me), "action": undone, "title": "Oops", "text": "t",
                                  "at": now - timedelta(days=1), "visible_after": now - timedelta(hours=1)})
    await db.warnings.insert_one({"user": ObjectId(me), "action": done, "title": "Not yet", "text": "t",
                                  "at": now, "visible_after": now + timedelta(hours=1)})
    await db.warnings.insert_one({"user": ObjectId(other), "action": done, "title": "Theirs", "text": "t",
                                  "at": now, "visible_after": now - timedelta(hours=1)})
    await db.mod_actions.insert_one({"kind": "hide_post", "target_user": ObjectId(me), "state": "done",
                                     "reason": "spam", "at": now - timedelta(hours=3),
                                     "undo_until": now - timedelta(hours=2)})
    await db.mod_actions.insert_one({"kind": "hide_post", "target_user": ObjectId(me), "state": "done",
                                     "at": now, "undo_until": now + timedelta(minutes=10)})   # still undoable
    await db.notifications.insert_one({"recipient_id": ObjectId(me), "type": "video_failed", "date": now})
    titles = [i["title"] for i in (await client.get(SYS, headers=h)).json()["items"]]
    assert "Be kind" in titles and "We removed one of your posts" in titles
    assert titles.count("We removed one of your posts") == 1
    assert "A video didn't finish uploading" in titles
    for bad in ("Oops", "Not yet", "Theirs"):
        assert bad not in titles


async def test_n3_appeal_answer_shows(client, db):
    await _on(db, "system_inbox")
    me, h = await make_user(db)
    await db.appeals.insert_one({"user": ObjectId(me), "status": "reversed", "decided_at": datetime.utcnow()})
    titles = [i["title"] for i in (await client.get(SYS, headers=h)).json()["items"]]
    assert "Your appeal: you were right" in titles
