"""Dec 2026: every share page's "Open in Wano" button opens somewhere the app
knows (Facebook's iPhone browser only follows wano:// links with a host), and
pages without their own picture still get a link-preview picture."""
import pytest
from bson import ObjectId
from app.routes.share import _in_app, DEFAULT_OG_IMAGE
from tests.pressure.conftest import make_user
from tests.pressure.test_chat_media import _switch, ON, _group

pytestmark = pytest.mark.asyncio
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 [FBAN/FBIOS]"
OID = "6b23a9f73e4001b4dc889d20"


async def test_O1_every_path_opens_somewhere_the_app_knows():
    assert _in_app(f"v/{OID}") == f"v/{OID}" and _in_app(f"u/{OID}") == f"u/{OID}" and _in_app(f"tv/{OID}") == f"tv/{OID}"
    assert _in_app("g/abc123xyz") == "app/app?g=abc123xyz"
    assert _in_app(f"ask/{OID}") == f"app/app?ask={OID}"
    for p in (None, "", "app", "invite/zxsqxt24", "g/BAD!", "g/x", f"v/{OID}/x", "ask/notanid", "javascript:alert(1)"):
        assert _in_app(p) == "app/app", p
    # every result has a host after wano:// (iPhone ignores wano:// and wano:///...)
    for p in (None, "g/abc123xyz", f"v/{OID}"):
        assert not _in_app(p).startswith("/")


async def test_O2_group_page_has_a_picture_and_opens_the_group_in_new_apps(client, db):
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner, name="Katanga stories")
    r = await client.post(f"/api/v1/groups/{gid}/invite", headers=ho)
    g = await db.groups.find_one({"_id": gid})
    if not g.get("invite_on"):
        await db.groups.update_one({"_id": gid}, {"$set": {"invite_on": True, "invite_code": "katanga123"}})
        g = await db.groups.find_one({"_id": gid})
    code = g["invite_code"]
    p = await client.get(f"/g/{code}", headers={"user-agent": IPHONE})
    assert p.status_code == 200
    assert f'<meta property="og:image" content="{DEFAULT_OG_IMAGE}">' in p.text
    assert f'href="wano://app/app?g={code}"' in p.text and f"wano://g/" not in p.text
    a = await client.get(f"/g/{code}", headers={"user-agent": "Mozilla/5.0 (Linux; Android 14)"})
    assert f"intent://app/app?g={code}#Intent;scheme=wano" in a.text


async def test_O3_pages_without_a_picture_get_wanos(client, db):
    await _switch(db, **ON, find_friends=True)
    inviter, ih = await make_user(db, display_name="Grace")
    code = (await client.get("/api/v1/find-friends/invite", headers=ih)).json()["code"]
    for path in ("/app", f"/invite/{code}"):
        r = await client.get(path, headers={"user-agent": IPHONE})
        assert r.status_code == 200 and f'<meta property="og:image" content="{DEFAULT_OG_IMAGE}">' in r.text, path


async def test_O4_safari_banner_opens_the_app_somewhere_it_knows(client, db):
    await _switch(db, **ON, find_friends=True)
    inviter, ih = await make_user(db, display_name="Grace")
    code = (await client.get("/api/v1/find-friends/invite", headers=ih)).json()["code"]
    r = await client.get(f"/invite/{code}", headers={"user-agent": IPHONE})
    assert "app-argument=wano://app/app" in r.text and f"app-argument=https" not in r.text
    a = await client.get("/app", headers={"user-agent": IPHONE})
    assert "app-argument=wano://app/app" in a.text
