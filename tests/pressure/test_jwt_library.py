"""python-jose -> PyJWT: tokens already on phones and in the admin page keep
working, and nothing that was refused before gets in now."""
import time

import jwt as pyjwt
import pytest

from app.core.config import settings
from app.core.security import create_access_token, decode_access_token
from tests.pressure.conftest import make_user

pytestmark = pytest.mark.asyncio

K, A = settings.SECRET_KEY, settings.ALGORITHM


def _tok(claims, key=K):
    return pyjwt.encode(claims, key, algorithm=A)


async def test_old_tokens_without_iat_still_sign_in(client, db):
    uid, _ = await make_user(db)
    r = await client.get("/api/v1/users/me/profile", headers={"Authorization": "Bearer " + _tok({"sub": str(uid)})})
    assert r.status_code == 200, r.text


async def test_token_stamped_seconds_ahead_is_accepted(client, db):
    uid, _ = await make_user(db)
    t = _tok({"sub": str(uid), "iat": int(time.time()) + 20})   # another server's clock a bit ahead
    r = await client.get("/api/v1/users/me/profile", headers={"Authorization": f"Bearer {t}"})
    assert r.status_code == 200, r.text


async def test_refused_tokens_stay_refused(client, db):
    uid, _ = await make_user(db)
    bad = [
        _tok({"sub": str(uid)}, key="not-the-server-key-" * 3),
        "eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0." + pyjwt.utils.base64url_encode(f'{{"sub":"{uid}"}}'.encode()).decode() + ".",
        _tok({"sub": str(uid), "exp": int(time.time()) - 3600}),
        "garbage",
    ]
    for t in bad:
        r = await client.get("/api/v1/users/me/profile", headers={"Authorization": f"Bearer {t}"})
        assert r.status_code == 401, (t, r.status_code)
        assert decode_access_token(t) is None


async def test_new_tokens_are_plain_strings_with_iat():
    t = create_access_token({"sub": "abc"})
    assert isinstance(t, str)
    assert set(pyjwt.decode(t, K, algorithms=[A])) == {"sub", "iat"}
