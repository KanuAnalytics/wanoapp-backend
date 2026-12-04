"""Studio photo posts (studio_photos switch). Attacks: switch off, a non-admin,
photos from outside Wano's storage, too many photos, a line for a photo that
isn't there, a link in a line, over 5,000 characters, a photo with GPS
(stored clean), approving twice, a political post kept out of For You, a
scheduled post, and video drafts working exactly as before."""

import io
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user

pytestmark = pytest.mark.asyncio
S = "/api/v1/admin/studio"
CDN = "https://wano-africadev.lon1.cdn.digitaloceanspaces.com/wanoafrica-dospaces-key"


def _jpeg(gps=True):
    from PIL import Image
    im = Image.new("RGB", (1600, 1200), (30, 120, 60))
    ex = Image.Exif()
    if gps:
        ex[0x8825] = {1: "N", 2: (0.0, 20.0, 0.0), 3: "E", 4: (32.0, 35.0, 0.0)}
    b = io.BytesIO()
    im.save(b, "JPEG", exif=ex.tobytes())
    return b.getvalue()


@pytest.fixture
def stored(monkeypatch):
    import app.services.upload_DO as up
    out = []

    async def fake(path, filename, isAudio=False, isImage=False):
        out.append((open(path, "rb").read(), filename))
        return True, f"{CDN}/images/s{len(out)}_{filename}", f"images/s{len(out)}_{filename}"
    monkeypatch.setattr(up, "upload_path_to_spaces", fake)
    return out


async def _on(db, **sw):
    await db.config.update_one({}, {"$set": {f"features.{k}": v for k, v in sw.items()}}, upsert=True)
    from app.services import features
    if hasattr(features, "clear_cache"):
        features.clear_cache()


async def _setup(client, db):
    _, ah = await make_user(db, user_type="admin")
    acct, _ = await make_user(db, username="ANN", display_name="Africa News Now")
    assert (await client.post(f"{S}/accounts", json={"creator": "@ANN"}, headers=ah)).status_code == 200
    return ah, acct


async def _photo(client, ah, data=None, name="namboole.jpg"):
    return await client.post(f"{S}/photo", headers=ah, files={"photo": (name, data or _jpeg(), "image/jpeg")})


async def _draft(client, ah, acct, images, **kw):
    body = {"account_id": acct, "kind": "photo", "images": images, "title": "26 days. Will Namboole be ready?",
            "caption": "CAF wants every venue ready by 31 December.", **kw}
    return await client.post(f"{S}/drafts", json=body, headers=ah)


async def test_SP1_switch_off_nothing_new(client, db, stored):
    ah, acct = await _setup(client, db)
    assert (await _photo(client, ah)).status_code == 404
    assert (await _draft(client, ah, acct, [f"{CDN}/images/x.jpg"])).status_code == 404
    assert stored == []


async def test_SP2_only_admins(client, db, stored):
    await _on(db, studio_photos=True)
    _, h = await make_user(db)
    assert (await _photo(client, h)).status_code == 403


async def test_SP3_photo_stored_clean_and_post_made_on_approval(client, db, stored):
    await _on(db, studio_photos=True)
    ah, acct = await _setup(client, db)
    r = await _photo(client, ah)
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    from PIL import Image
    data, name = stored[0]
    assert len(Image.open(io.BytesIO(data)).getexif()) == 0 and name.endswith(".jpg")
    r = await _draft(client, ah, acct, [url], photo_lines=["Namboole today."], language="English")
    assert r.status_code == 201, r.text
    did = r.json()["id"]
    items = (await client.get(f"{S}/drafts?state=pending", headers=ah)).json()["items"]
    assert items[0]["kind"] == "photo" and items[0]["images"] == [url]
    assert items[0]["writing"] == {"lines": ["Namboole today."], "language": "English"}
    r = await client.post(f"{S}/drafts/{did}/approve", json={}, headers=ah)
    assert r.status_code == 200, r.text
    v = await db.videos.find_one({"_id": ObjectId(r.json()["post_id"])})
    assert v["media_type"] == "photo" and v["images"] == [url] and v["isReadyToStream"] is True
    assert v["writing"] == {"lines": ["Namboole today."], "language": "English"}
    assert str(v["creator_id"]) == acct and not v.get("political")
    assert (await client.post(f"{S}/drafts/{did}/approve", json={}, headers=ah)).status_code == 409


async def test_SP4_refusals(client, db, stored):
    await _on(db, studio_photos=True)
    ah, acct = await _setup(client, db)
    url = (await _photo(client, ah)).json()["url"]
    bad = [
        dict(images=[]), dict(images=[url] * 2), dict(images=["https://evil.example/x.jpg"]),
        dict(images=[f"{CDN}/images/{i}.jpg" for i in range(11)]),
        dict(images=[url], photo_lines=["one", "two"]),
        dict(images=[url], photo_lines=["see wanoafrica.com/x"]),
        dict(images=[url], caption="x" * 5001),
        dict(images=[url], title="", caption=""),
        dict(images=[url], language="<script>"),
    ]
    for b in bad:
        kw = {k: v for k, v in b.items() if k != "images"}
        r = await _draft(client, ah, acct, b["images"], **kw)
        assert r.status_code in (400, 422), (b, r.status_code)
    assert (await _photo(client, ah, b"not a photo", name="x.exe")).status_code == 415
    assert await db.studio_drafts.count_documents({}) == 0


async def test_SP5_political_kept_out_and_scheduling(client, db, stored):
    await _on(db, studio_photos=True)
    ah, acct = await _setup(client, db)
    url = (await _photo(client, ah)).json()["url"]
    later = (datetime.utcnow() + timedelta(days=1)).isoformat() + "Z"
    did = (await _draft(client, ah, acct, [url], caption="A letter to the president about bad government.",
                        scheduled_for=later)).json()["id"]
    r = await client.post(f"{S}/drafts/{did}/approve", json={}, headers=ah)
    assert r.status_code == 200 and r.json()["scheduled_for"]
    v = await db.videos.find_one({"_id": ObjectId(r.json()["post_id"])})
    assert v.get("political") is True


async def test_SP6_video_drafts_unchanged(client, db, stored, monkeypatch):
    import app.services.upload_DO as up
    monkeypatch.setattr(up, "get_stream_video_status", lambda uid: {"readyToStream": False})
    await _on(db, studio_photos=True)
    ah, acct = await _setup(client, db)
    r = await client.post(f"{S}/drafts", json={"account_id": acct, "stream_uid": "a" * 32, "title": "Video"}, headers=ah)
    assert r.status_code == 201
    items = (await client.get(f"{S}/drafts", headers=ah)).json()["items"]
    assert items[0]["kind"] == "video" and items[0]["images"] == []
    r = await client.post(f"{S}/drafts/{r.json()['id']}/approve", json={}, headers=ah)
    v = await db.videos.find_one({"_id": ObjectId(r.json()["post_id"])})
    assert v["media_type"] == "video" and v["remoteUrl_CF"].startswith("https://videodelivery.net/")


async def test_SP7_house_account_posts_show_no_home_country(client, db, stored):
    from tests.pressure.conftest import make_video
    await db.config.insert_one({"features": {"feed_fx": True, "reaction_country": True, "studio_photos": True}})
    house, _ = await make_user(db, username="ANN2", localization={"country": "ke"})
    await db.users.update_one({"_id": ObjectId(house)}, {"$set": {"house_account": True}})
    person, _ = await make_user(db, localization={"country": "ke"})
    hv, pv = await make_video(db, house), await make_video(db, person)
    _, fh = await make_user(db)
    h = (await client.get(f"/api/v1/videos/{hv}/reactions", headers=fh)).json()
    p = (await client.get(f"/api/v1/videos/{pv}/reactions", headers=fh)).json()
    assert not h.get("creator_country") and not h.get("creator_city")
    assert p["creator_country"]["name"] == "Kenya"
    await db.config.update_one({}, {"$set": {"features.studio_photos": False}})
    from app.services import features
    if hasattr(features, "clear_cache"):
        features.clear_cache()
    h = (await client.get(f"/api/v1/videos/{hv}/reactions", headers=fh)).json()
    assert h["creator_country"]["name"] == "Kenya"          # switch off: as before


async def test_SP8_rename_only_house_accounts(client, db, stored):
    await _on(db, studio_photos=True)
    ah, acct = await _setup(client, db)
    r = await client.post(f"{S}/accounts/{acct}/name", json={"display_name": "  Africa News   Now "}, headers=ah)
    assert r.status_code == 200 and r.json()["display_name"] == "Africa News Now"
    assert (await db.users.find_one({"_id": ObjectId(acct)}))["display_name"] == "Africa News Now"
    other, _ = await make_user(db, username="someone")
    assert (await client.post(f"{S}/accounts/{other}/name", json={"display_name": "Hacked"}, headers=ah)).status_code == 404
    assert (await client.post(f"{S}/accounts/{acct}/name", json={"display_name": " "}, headers=ah)).status_code == 422
    _, uh = await make_user(db)
    assert (await client.post(f"{S}/accounts/{acct}/name", json={"display_name": "X Y"}, headers=uh)).status_code == 403
