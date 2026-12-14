"""share_more_videos: a shared video's page shows six more Wano videos and keeps
its button on screen. Attacks: young / no-birthday creators in the grid, the
shared video itself repeated, one creator filling the grid, photos, HTML
injection through titles, and the switch off. Also the 16+ rule on the page itself."""
from datetime import datetime

import pytest

from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
X = '"><script>alert(1)</script>'
ANDROID = {"user-agent": "Mozilla/5.0 (Linux; Android 13; Tecno) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"}


@pytest.fixture(autouse=True)
def reset():
    from app.routes import share
    from app.services import guest_safe
    share._BRAND["at"] = 0.0
    share._MORE_CACHE.update(at=0.0, items=[])
    guest_safe.forget()
    yield
    share._BRAND["at"] = 0.0
    share._MORE["on"] = False
    share._MORE_CACHE.update(at=0.0, items=[])


async def _on(db, on=True):
    await db.config.insert_one({"features": {"share_more_videos": on}})


def _thumb(n):
    return {"urls": {"thumbnail": f"https://cdn.example.com/t{n}.jpg"}}


async def test_SM1_grid_of_more_videos_opens_the_app(client, db):
    await _on(db)
    shared_by, _ = await make_user(db)
    vid = await make_video(db, shared_by, title="market day")
    others = []
    for n in range(8):
        c, _ = await make_user(db)
        others.append(await make_video(db, c, title=f"post {n}", views_count=100 - n, **_thumb(n)))
    page = (await client.get(f"/v/{vid}", headers=ANDROID)).text
    assert "More on Wano" in page and 'class="stick"' in page
    shown = [o for o in others if f"intent://v/{o}#Intent" in page]
    assert len(shown) == 6 and shown == others[:6]          # most watched first
    assert f"intent://v/{vid}#Intent" in page              # its own button only


async def test_SM2_grid_leaves_out_young_unknown_photos_and_repeats(client, db):
    await _on(db)
    adult, _ = await make_user(db, date_of_birth=datetime(1990, 1, 1))
    young, _ = await make_user(db, date_of_birth=datetime(datetime.utcnow().year - 14, 1, 1))
    nobday, _ = await make_user(db, date_of_birth=None)
    a1 = await make_video(db, adult, title="adult one", views_count=50, **_thumb(1))
    a2 = await make_video(db, adult, title="adult two", views_count=49, **_thumb(2))
    y = await make_video(db, young, title="young", views_count=999, **_thumb(3))
    u = await make_video(db, nobday, title="nobday", views_count=998, **_thumb(4))
    p = await make_video(db, adult, title="photo", views_count=997, media_type="photo",
                         images=["https://cdn.example.com/p.jpg"], **_thumb(5))
    other, _ = await make_user(db)
    vid = await make_video(db, other, title="shared")
    page = (await client.get(f"/v/{vid}")).text
    assert a1 in page and a2 not in page                    # one post per creator
    for gone in (y, u, p):
        assert gone not in page


async def test_SM3_titles_escaped_and_switch_off(client, db):
    await _on(db)
    c, _ = await make_user(db)
    await make_video(db, c, title=X, views_count=10, **_thumb(1))
    owner, _ = await make_user(db)
    vid = await make_video(db, owner, title="shared")
    page = (await client.get(f"/v/{vid}")).text
    assert "<script>alert" not in page and "More on Wano" in page
    await db.config.update_many({}, {"$set": {"features.share_more_videos": False}})
    from app.routes import share
    share._BRAND["at"] = 0.0
    page = (await client.get(f"/v/{vid}")).text
    assert "More on Wano" not in page and 'class="stick"' not in page


async def test_SM4_page_of_under_16_or_no_birthday_only_points_to_the_app(client, db):
    for dob in (datetime(datetime.utcnow().year - 15, 1, 1), None):
        c, _ = await make_user(db, display_name="Kid Name", date_of_birth=dob)
        vid = await make_video(db, c, title="secret title")
        page = (await client.get(f"/v/{vid}")).text
        assert "Kid Name" not in page and "secret title" not in page and "Open this post in Wano" in page
    c, _ = await make_user(db, display_name="Seventeen", date_of_birth=datetime(datetime.utcnow().year - 17, 1, 1))
    vid = await make_video(db, c, title="seventeen title")
    page = (await client.get(f"/v/{vid}")).text
    assert "seventeen title" in page
