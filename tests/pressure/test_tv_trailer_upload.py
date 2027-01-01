"""tv_trailer_upload: a title's trailer straight to Cloudflare from Admin. Attacks first."""

import base64

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user
from tests.pressure.test_tv_protect import _title, spaces  # noqa: F401
from tests.pressure.test_for_you import rb  # noqa: F401
from tests.pressure.test_tv_round3 import A, UID2, _on, admin, cf  # noqa: F401

pytestmark = pytest.mark.asyncio


def _meta(cf):
    post = [c for c in cf.calls if c[0] == "POST" and c[1].startswith("?direct_user")][-1]
    return post[2]["headers"]["Upload-Metadata"]


async def test_off_by_default_and_admin_only(client, db, cf, spaces, rb):
    tid = await _title(db, "she-ran", trailer={})
    h = await admin(db)
    body = {"filename": "trailer.mp4", "size": 10 ** 7}
    assert (await client.post(f"{A}/titles/{tid}/trailer", json=body, headers=h)).status_code == 404
    await _on(db, "tv_trailer_upload")
    _, viewer = await make_user(db)
    assert (await client.post(f"{A}/titles/{tid}/trailer", json=body, headers=viewer)).status_code in (401, 403)
    assert (await client.post(f"{A}/titles/{tid}/trailer", json=body)).status_code in (401, 403)


async def test_trailer_is_public_and_only_replaces_once_ready(client, db, cf, spaces, rb):
    await _on(db, "tv_trailer_upload")
    old = {"thumbnail": "https://cdn.test/t.jpg", "video_url": "https://cdn.test/old/trailer/master.m3u8", "duration_seconds": 40}
    tid = await _title(db, "she-ran", trailer=old)
    h = await admin(db)
    up = await client.post(f"{A}/titles/{tid}/trailer", json={"filename": "SHE RAN trailer.mp4", "size": 10 ** 7}, headers=h)
    assert up.status_code == 200, up.text
    assert up.json()["uid"] == UID2
    assert "requiresignedurls" not in _meta(cf)            # trailers stay public
    secs = [p for p in _meta(cf).split(",") if p.startswith("maxdurationseconds")][0].split(" ")[1]
    assert int(base64.b64decode(secs)) == 600
    doc = await db.tv_titles.find_one({"_id": ObjectId(tid)})
    assert doc["trailer"]["video_url"] == old["video_url"]  # not swapped while processing
    cf.ready = False
    r = (await client.post(f"{A}/titles/{tid}/trailer/check", headers=h)).json()
    assert r["ready"] is False
    assert (await db.tv_titles.find_one({"_id": ObjectId(tid)}))["trailer"]["video_url"] == old["video_url"]
    cf.ready = True
    r = (await client.post(f"{A}/titles/{tid}/trailer/check", headers=h)).json()
    assert r["ready"] is True and r["duration_seconds"] == 1500
    doc = await db.tv_titles.find_one({"_id": ObjectId(tid)})
    assert doc["trailer"]["video_url"] == f"https://videodelivery.net/{UID2}/manifest/video.m3u8"
    assert doc["trailer"]["duration_seconds"] == 1500
    assert doc["trailer"]["thumbnail"] == old["thumbnail"]  # the trailer picture is kept
    assert "trailer_cf_uid" not in doc
    assert (await client.post(f"{A}/titles/{tid}/trailer/check", headers=h)).status_code == 400


async def test_film_uploads_stay_private(client, db, cf, spaces, rb):
    tid = await _title(db, "geniuses", is_active=False, status="hidden")
    h = await admin(db)
    assert (await client.post(f"{A}/titles/{tid}/film", json={"filename": "f.mp4", "size": 10 ** 8}, headers=h)).status_code == 200
    assert "requiresignedurls" in _meta(cf)


async def test_size_limit_and_list_flags(client, db, cf, spaces, rb):
    await _on(db, "tv_trailer_upload")
    tid = await _title(db, "big", trailer={})
    h = await admin(db)
    assert (await client.post(f"{A}/titles/{tid}/trailer", json={"filename": "t.mp4", "size": 5 * 1024 ** 3}, headers=h)).status_code == 502
    rows = {r["slug"]: r for r in (await client.get(f"{A}/titles", headers=h)).json()["items"]}
    assert rows["big"]["has_trailer"] is False and rows["big"]["trailer_pending"] is False
