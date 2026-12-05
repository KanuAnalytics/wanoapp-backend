"""post_wait (app 2.3.70): tapped Post -> can leave the screen, counted like the
other timings; a batch from an older app is unchanged; junk is still refused."""

import pytest

from tests.pressure.conftest import make_user

pytestmark = pytest.mark.asyncio


async def test_PW1_post_wait_counted_and_shown(client, db):
    await db.config.insert_one({"features": {"perf": True}})
    body = {"events": [{"name": "post_wait", "ms": 4200}, {"name": "feed_load", "ms": 800}],
            "tz": "Africa/Kampala", "net": "cellular"}
    r = await client.post("/api/v1/perf", json=body)
    assert r.status_code == 200, r.text
    _, ah = await make_user(db, user_type="admin")
    out = (await client.get("/api/v1/admin/perf", headers=ah)).json()
    metrics = {row["metric"] for row in out.get("rows", [])}
    assert "post_wait" in metrics and "feed_load" in metrics
    bad = {"events": [{"name": "post_waits", "ms": 1}], "tz": "Africa/Kampala", "net": "wifi"}
    assert (await client.post("/api/v1/perf", json=bad)).status_code == 422
