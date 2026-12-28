"""Admin "For You report" page (Dec 2026): the For You A/B numbers
(GET /api/v1/metrics/for-you) readable in Admin, not only as raw data."""

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user

pytestmark = pytest.mark.asyncio

JS = Path(__file__).resolve().parents[2] / "app" / "static" / "admin" / "app.js"


def test_page_is_in_the_menu_and_reads_the_report():
    s = JS.read_text()
    assert '["foryou", "For You report"]' in s
    assert "async foryou(main, days = 7)" in s
    assert 'api("GET", `/metrics/for-you?days=${days}`)' in s
    # Page text comes from the server's numbers only, set as text (never as HTML).
    page = s[s.index("async foryou(main"):s.index("async groups(main)")]
    assert "innerHTML" not in page


async def test_report_only_for_admins_and_has_what_the_page_shows(client, db):
    _, user_h = await make_user(db)
    _, admin_h = await make_user(db, user_type="admin")
    now = datetime.utcnow()
    rows = []
    for variant, portions in (("mix", [0.95, 0.5, 0.1, None]), ("control", [0.3, 0.05, None, None])):
        for p in portions:
            d = {"variant": variant, "source": "personal", "video_id": ObjectId(), "at": now - timedelta(hours=1)}
            if p is not None:
                d["portion"] = p
            rows.append(d)
    await db.feed_impressions.insert_many(rows)
    url = "/api/v1/metrics/for-you?days=7"
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=user_h)).status_code == 403
    r = (await client.get(url, headers=admin_h)).json()
    mix, control = r["variants"]["mix"], r["variants"]["control"]
    for v in (mix, control):
        for k in ("impressions", "watch_rate", "avg_portion", "completion_rate", "skip_rate", "by_source"):
            assert k in v
    assert mix["impressions"] == 4 and mix["watch_rate"] == 0.75
    assert control["watch_rate"] == 0.5
    assert "personal" in mix["by_source"]


async def test_mix_goes_to_everyone_and_the_report_says_so(client, db):
    from app.services import for_you
    _, admin_h = await make_user(db, user_type="admin")
    assert for_you.mix_rollout() == 100
    assert {for_you.variant_for(str(ObjectId())) for _ in range(300)} <= set(for_you.MIX_VARIANTS)
    r = (await client.get("/api/v1/metrics/for-you?days=7", headers=admin_h)).json()
    assert r["mix_rollout"] == 100
