"""photo_clean and share_photo_small. Attacks: a photo with a GPS position,
an iPhone HEIC photo named .jpg, a sideways phone photo (EXIF turn), a huge
photo, a sticker with see-through parts, an animated GIF, a broken file, the
switch off (stored exactly as sent), and share pages: small copies only once
they exist, a preview WhatsApp can always show, never for a young person."""

import io
from datetime import datetime

import pytest

from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio

CDN = "https://wano-africadev.lon1.cdn.digitaloceanspaces.com/wanoafrica-dospaces-key"


def _photo(w=1200, h=900, fmt="JPEG", gps=False, turn=None, color=(200, 60, 40), mode="RGB", **kw):
    from PIL import Image
    im = Image.new(mode, (w, h), color if mode == "RGB" else color + (255,))
    if mode == "RGBA":
        im.putpixel((0, 0), (0, 0, 0, 0))             # one see-through pixel
    exif = Image.Exif()
    if gps:
        exif[0x8825] = {1: "N", 2: (0.0, 20.0, 0.0), 3: "E", 4: (32.0, 35.0, 0.0)}
        exif[0x0110] = "Phone X"
    if turn:
        exif[0x0112] = turn
    buf = io.BytesIO()
    if fmt == "HEIF":
        import pillow_heif
        pillow_heif.register_heif_opener()
    args = {"exif": exif.tobytes()} if (gps or turn) and fmt in ("JPEG", "HEIF") else {}
    im.save(buf, fmt, **args, **kw)
    return buf.getvalue()


@pytest.fixture
def stored(monkeypatch):
    """What /video/upload put on the CDN: (bytes, filename)."""
    import app.routes.upload_video as uv
    out = []

    async def fake(path, filename, isAudio=False, isImage=False):
        out.append((open(path, "rb").read(), filename))
        return True, f"{CDN}/images/x_{filename}", f"images/x_{filename}"
    monkeypatch.setattr(uv, "upload_path_to_spaces", fake)
    return out


async def _switch(db, **on):
    await db.config.update_one({}, {"$set": {f"features.{k}": v for k, v in on.items()}}, upsert=True)
    from app.services import features
    if hasattr(features, "clear_cache"):
        features.clear_cache()


async def _upload(client, h, data, name="photo-1.jpg", ctype="image/jpg"):
    r = await client.post("/video/upload?isImage=true", headers=h, files={"video": (name, data, ctype)})
    assert r.status_code == 200, r.text
    return r.json()


def _open(b):
    from PIL import Image
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except Exception:
        pass
    return Image.open(io.BytesIO(b))


async def test_PC1_switch_off_stores_exactly_what_was_sent(client, db, stored):
    _, h = await make_user(db)
    raw = _photo(gps=True)
    await _upload(client, h, raw)
    assert stored[0] == (raw, "photo-1.jpg")


async def test_PC2_gps_and_camera_data_removed(client, db, stored):
    await _switch(db, photo_clean=True)
    _, h = await make_user(db)
    raw = _photo(gps=True)
    assert len(_open(raw).getexif()) > 0
    out = await _upload(client, h, raw)
    data, name = stored[0]
    im = _open(data)
    assert im.format == "JPEG" and name == "photo-1.jpg" and out["filename"] == "photo-1.jpg"
    assert len(im.getexif()) == 0 and b"Phone X" not in data
    assert im.size == (1200, 900)


async def test_PC3_sideways_phone_photo_stored_upright(client, db, stored):
    await _switch(db, photo_clean=True)
    _, h = await make_user(db)
    await _upload(client, h, _photo(w=1200, h=900, turn=6))   # 6 = "turn 90° to show"
    im = _open(stored[0][0])
    assert im.size == (900, 1200) and len(im.getexif()) == 0


async def test_PC4_heic_named_jpg_becomes_a_real_jpeg(client, db, stored):
    pytest.importorskip("pillow_heif")
    await _switch(db, photo_clean=True)
    _, h = await make_user(db)
    raw = _photo(fmt="HEIF", gps=True)
    assert _open(raw).format in ("HEIF", "HEIC")
    await _upload(client, h, raw, name="photo-2.jpg")
    data, name = stored[0]
    assert data[:2] == b"\xff\xd8" and name == "photo-2.jpg"
    assert len(_open(data).getexif()) == 0


async def test_PC5_huge_photo_made_smaller_png_photo_becomes_jpeg(client, db, stored):
    await _switch(db, photo_clean=True)
    _, h = await make_user(db)
    await _upload(client, h, _photo(w=4032, h=3024))
    assert max(_open(stored[0][0]).size) == 2160
    await _upload(client, h, _photo(w=1080, h=1350, fmt="PNG"), name="shot.png", ctype="image/png")
    data, name = stored[1]
    assert name == "shot.jpg" and data[:2] == b"\xff\xd8"


async def test_PC6_left_alone_small_clean_jpeg_sticker_gif_and_broken_files(client, db, stored):
    await _switch(db, photo_clean=True)
    _, h = await make_user(db)
    clean = _photo(w=800, h=600)
    sticker = _photo(w=400, h=400, fmt="PNG", mode="RGBA")
    from PIL import Image
    frames = [Image.new("RGB", (50, 50), c) for c in ((255, 0, 0), (0, 255, 0))]
    gif = io.BytesIO()
    frames[0].save(gif, "GIF", save_all=True, append_images=frames[1:])
    broken = b"\xff\xd8\xff\xe0not really a photo"
    for data, name in ((clean, "a.jpg"), (sticker, "b.png"), (gif.getvalue(), "c.gif"), (broken, "d.jpg")):
        await _upload(client, h, data, name=name)
    assert [s for s in stored] == [(clean, "a.jpg"), (sticker, "b.png"), (gif.getvalue(), "c.gif"), (broken, "d.jpg")]


async def test_PC7_videos_never_touched(client, db, stored):
    await _switch(db, photo_clean=True)
    _, h = await make_user(db)
    r = await client.post("/video/upload", headers=h, files={"video": ("a.mp4", b"\x00\x00\x00\x18ftypmp42", "video/mp4")})
    assert r.status_code == 200
    assert stored[0] == (b"\x00\x00\x00\x18ftypmp42", "a.mp4")


# ------------------------------------------------------------------ share pages

@pytest.fixture
def fetched(monkeypatch):
    from app.services import og_image
    og_image._cache.clear()
    urls = []

    async def fake(url):
        urls.append(url)
        return _photo(w=1080, h=1350, gps=True)
    monkeypatch.setattr(og_image, "_fetch", fake)
    from app.routes import share
    share._BRAND["at"] = 0.0
    yield urls
    share._BRAND["at"] = 0.0
    share._SMALLPHOTO["on"] = share._PLAY["on"] = False


async def _photo_post(db, owner, n=2):
    urls = [f"{CDN}/images/p{i}_photo-{i}.jpg" for i in range(n)]
    vid = await make_video(db, owner, media_type="photo", images=urls, remoteUrl_CF=None)
    return vid, urls


async def test_SS1_off_page_and_preview_as_before(client, db, fetched):
    owner, _ = await make_user(db)
    vid, urls = await _photo_post(db, owner)
    page = (await client.get(f"/v/{vid}")).text
    assert urls[0] in page and "/small/" not in page and f"/og/{vid}.jpg" not in page
    assert (await client.get(f"/og/{vid}.jpg")).status_code == 404


async def test_SS2_small_copies_only_once_made_and_a_small_preview(client, db, fetched):
    await _switch(db, share_photo_small=True)
    owner, _ = await make_user(db)
    vid, urls = await _photo_post(db, owner)
    await db.image_variants.insert_one({"_id": "images/p0_photo-0.jpg", "state": "done"})
    await db.image_variants.insert_one({"_id": "images/p1_photo-1.jpg", "state": "working"})
    page = (await client.get(f"/v/{vid}")).text
    assert f"{CDN}/small/w1080/images/p0_photo-0.webp" in page     # made: the small copy
    assert urls[1] in page                                          # not yet: the original
    assert f"/og/{vid}.jpg" in page                                 # og:image
    r = await client.get(f"/og/{vid}.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    im = _open(r.content)
    assert max(im.size) <= 720 and len(im.getexif()) == 0
    assert im.getpixel((im.size[0] // 2, im.size[1] // 2))[0] > 150  # the photo, no play button drawn
    assert fetched == [f"{CDN}/small/w1080/images/p0_photo-0.webp"]


async def test_SS3_never_for_a_young_person_or_private_post(client, db, fetched):
    await _switch(db, share_photo_small=True)
    teen, _ = await make_user(db, date_of_birth=datetime(datetime.utcnow().year - 14, 1, 1))
    adult, _ = await make_user(db)
    tv, _ = await _photo_post(db, teen)
    pv = await make_video(db, adult, media_type="photo", images=[f"{CDN}/images/q.jpg"], privacy="private")
    assert (await client.get(f"/og/{tv}.jpg")).status_code == 404
    assert (await client.get(f"/og/{pv}.jpg")).status_code == 404
    assert fetched == []


async def test_SS4_videos_unchanged_by_the_photo_switch(client, db, fetched):
    await _switch(db, share_photo_small=True)
    owner, _ = await make_user(db)
    vid = await make_video(db, owner)
    assert (await client.get(f"/og/{vid}.jpg")).status_code == 404   # share_play still off
    assert f"/og/{vid}.jpg" not in (await client.get(f"/v/{vid}")).text
