"""App error reports: off sends nothing; on keeps the error without secrets or people."""
import pytest
from tests.pressure.conftest import make_user
from tests.pressure.test_chat_media import _switch

pytestmark = pytest.mark.asyncio
E = "/api/v1/client-errors"


async def test_CE1_off_is_404(client, db):
    await _switch(db, error_reports=False)
    assert (await client.post(E, json={"message": "x"})).status_code == 404
    assert await db.client_errors.count_documents({}) == 0


async def test_CE2_on_keeps_the_error_scrubbed_and_grouped(client, db):
    await _switch(db, error_reports=True)
    stack = "TypeError: undefined is not an object\n    at render (app/pages/v2/wano-tv/details/index.tsx:120:5)\n    at node_modules/react/x.js:1:1"
    for i in range(3):
        r = await client.post(E, json={"message": f"Cannot read property 'id' of undefined ({i}) Bearer abc.def token=XYZ grace@mail.com +256 772 123456",
                                       "stack": stack, "fatal": i == 0, "where": "wano-tv/details", "version": "2.3.78",
                                       "build": "239", "platform": "android", "os": "8.0", "device": "HONOR HWDLI-Q",
                                       "user_id": "should be ignored"})
        assert r.status_code == 200 and r.json()["ok"] is True
    d = await db.client_errors.find_one({})
    for bad in ("abc.def", "XYZ", "grace@mail.com", "772 123456", "should be ignored"):
        assert bad not in str(d), bad
    assert "user_id" not in d
    _, ha = await make_user(db, user_type="admin")
    s = (await client.get(f"{E}/admin?days=7", headers=ha)).json()
    assert s["total"] == 3 and len(s["errors"]) == 1 and s["errors"][0]["fatal"] == 1
    assert s["errors"][0]["where"] == "wano-tv/details" and s["errors"][0]["versions"] == ["2.3.78"]
    _, hu = await make_user(db)
    assert (await client.get(f"{E}/admin", headers=hu)).status_code in (401, 403)


async def test_CE3_flood_is_capped(client, db):
    await _switch(db, error_reports=True)
    for _ in range(35):
        await client.post(E, json={"message": "boom", "stack": ""})
    assert await db.client_errors.count_documents({}) == 30
