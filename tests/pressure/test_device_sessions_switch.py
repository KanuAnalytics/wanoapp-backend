"""device_sessions switch: OFF means sign-in works exactly as before."""
import pytest
from bson import ObjectId
from fastapi import Request
from jose import jwt

from app.core.config import settings
from app.core.security import create_access_token
from app.services import device_sessions
from tests.pressure.conftest import make_user

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def quiet_signin(monkeypatch):
    from app.api.v1 import auth
    async def noop(*args, **kwargs):
        return None
    monkeypatch.setattr(auth.recommendations, "merge_device_into_user", noop)
    device_sessions.forget()
    yield
    device_sessions.forget()


def _switch(monkeypatch, value):
    async def state():
        return value
    monkeypatch.setattr(device_sessions, "enabled", state)


def _req(device=None):
    headers = [(b"x-device-id", device.encode())] if device else []
    return Request({"type": "http", "headers": headers, "client": ("127.0.0.1", 1)})


async def _sign_in(db, uid, device=None):
    from app.api.v1.auth import _signed_in
    user = await db.users.find_one({"_id": ObjectId(uid)})
    return (await _signed_in(user, _req(device)))["access_token"]


async def test_switch_is_off_by_default(db):
    assert await device_sessions.enabled() is False


async def test_off_gives_plain_token_and_no_session_rows(client, db, monkeypatch):
    _switch(monkeypatch, False)
    uid, _ = await make_user(db)
    token = await _sign_in(db, uid, "phone-1")
    claims = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    assert claims["sub"] == str(uid) and "sid" not in claims and "sg" not in claims
    r = await client.get("/api/v1/users/me/profile", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    assert await db.device_sessions.count_documents({}) == 0
    assert await db.security_login_alerts.count_documents({}) == 0


async def test_off_hides_signed_in_devices_api(client, db, monkeypatch):
    _switch(monkeypatch, False)
    uid, h = await make_user(db)
    assert (await client.get("/api/v1/auth/sessions", headers=h)).status_code == 404


async def test_off_push_token_still_saved(client, db, monkeypatch):
    _switch(monkeypatch, False)
    uid, h = await make_user(db)
    r = await client.post("/api/v1/users/me/push-token", headers=h,
                          json={"expo_push_token": "ExponentPushToken[abc]"})
    assert r.status_code in (200, 201), r.text
    user = await db.users.find_one({"_id": ObjectId(uid)})
    assert "ExponentPushToken[abc]" in user.get("expo_push_tokens", [])


async def test_on_no_alert_when_sign_in_names_no_device(db, monkeypatch):
    _switch(monkeypatch, True)
    uid, _ = await make_user(db)
    await _sign_in(db, uid, "phone-1")
    await _sign_in(db, uid)            # website / older app: no device id
    assert await db.security_login_alerts.count_documents({}) == 0
    await _sign_in(db, uid, "phone-2")  # a real new phone
    assert await db.security_login_alerts.count_documents({}) == 1


async def test_on_scoped_admin_tokens_are_not_tracked(db, monkeypatch):
    _switch(monkeypatch, True)
    uid, _ = await make_user(db)
    token = create_access_token({"sub": str(uid), "scope": "admin_web", "exp": 9999999999})
    payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    assert await device_sessions.validate(token, payload) is None
    assert await db.device_sessions.count_documents({}) == 0


async def _headers(db, uid, device):
    return {"Authorization": "Bearer " + await _sign_in(db, uid, device), "X-Device-Id": device}


async def test_sign_out_others_still_holds_after_switch_off(client, db, monkeypatch):
    _switch(monkeypatch, True)
    uid, _ = await make_user(db)
    old = {"Authorization": "Bearer " + create_access_token({"sub": str(uid)})}   # an older phone
    assert (await client.get("/api/v1/users/me/profile", headers=old)).status_code == 200
    me = await _headers(db, uid, "phone-1")
    assert (await client.post("/api/v1/auth/sessions/revoke-others", headers=me)).status_code == 200
    assert (await client.get("/api/v1/users/me/profile", headers=old)).status_code == 401
    _switch(monkeypatch, False)
    assert (await client.get("/api/v1/users/me/profile", headers=old)).status_code == 401
    assert (await client.get("/api/v1/users/me/profile", headers=me)).status_code == 200


async def test_revoked_device_stays_out_after_switch_off(client, db, monkeypatch):
    _switch(monkeypatch, True)
    uid, _ = await make_user(db)
    a = await _headers(db, uid, "phone-1")
    b = await _headers(db, uid, "phone-2")
    rows = (await client.get("/api/v1/auth/sessions", headers=a)).json()["sessions"]
    other = next(r for r in rows if not r["is_current"])
    assert (await client.delete("/api/v1/auth/sessions/" + other["id"], headers=a)).status_code == 200
    _switch(monkeypatch, False)
    assert (await client.get("/api/v1/users/me/profile", headers=b)).status_code == 401
    assert (await client.get("/api/v1/users/me/profile", headers=a)).status_code == 200


async def test_live_comments_check_is_free_while_off(monkeypatch):
    from app.graphql import subscriptions
    _switch(monkeypatch, False)
    called = []
    async def spy(token):
        called.append(token)
        return "x"
    import sys
    monkeypatch.setattr(sys.modules["app.graphql.schema"], "_authenticated_user_id", spy)
    class Conn:
        headers = {"Authorization": "Bearer t"}
    info = type("I", (), {"context": {"request": Conn(), "user_id": "u"}})()
    for _ in range(5):
        await subscriptions._check_live_session(info)
    assert called == []
    _switch(monkeypatch, True)
    for _ in range(5):
        await subscriptions._check_live_session(info)
    assert len(called) == 1   # at most once a minute per connection


async def test_new_sign_in_works_after_sign_out_others_then_switch_off(client, db, monkeypatch):
    _switch(monkeypatch, True)
    uid, _ = await make_user(db)
    me = await _headers(db, uid, "phone-1")
    assert (await client.post("/api/v1/auth/sessions/revoke-others", headers=me)).status_code == 200
    _switch(monkeypatch, False)
    fresh = {"Authorization": "Bearer " + await _sign_in(db, uid, "phone-2")}
    assert (await client.get("/api/v1/users/me/profile", headers=fresh)).status_code == 200
    _switch(monkeypatch, True)   # and back on: the plain token migrates instead of being refused
    assert (await client.get("/api/v1/users/me/profile", headers=fresh)).status_code == 200


async def test_admin_web_login_survives_sign_out_others(client, db, monkeypatch):
    _switch(monkeypatch, True)
    uid, _ = await make_user(db)
    me = await _headers(db, uid, "phone-1")
    assert (await client.post("/api/v1/auth/sessions/revoke-others", headers=me)).status_code == 200
    admin_web = create_access_token({"sub": str(uid), "scope": "admin_web", "exp": 9999999999})
    for on in (True, False):
        _switch(monkeypatch, on)
        r = await client.get("/api/v1/users/me/profile", headers={"Authorization": f"Bearer {admin_web}"})
        assert r.status_code == 200, (on, r.text)
