"""Automatic nudity check (app/services/nudity_check.py). The detector is
replaced by a fake that answers from the picture's bytes, except NC12, which
runs the real one on ordinary pictures. Attacks: other hosts (SSRF), redirects,
huge files and decompression bombs, a post a person already restored, two
servers at once, switches off, and an older app's empty fields."""
import io
from datetime import datetime, timedelta

import pytest

from tests.pressure.conftest import make_user, make_video
from tests.pressure.test_for_you import rb  # noqa: F401

pytestmark = pytest.mark.asyncio
CDN = "https://wano-africadev.lon1.cdn.digitaloceanspaces.com/wanoafrica-dospaces-key/"
STREAM = "https://customer-abc.cloudflarestream.com/0123456789abcdef0123456789abcdef/manifest/video.m3u8"


def _jpeg(tag: bytes = b"") -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (120, 90, 60)).save(buf, "JPEG")
    return buf.getvalue() + tag          # trailing bytes: still a valid JPEG, and the fake reads them


@pytest.fixture
def fake(monkeypatch):
    """Pictures whose bytes end with b'NUDE' are 'strong', b'MAYBE' 'possible'."""
    from app.services import nudity_check
    seen = {"urls": []}

    async def fetch(url):
        seen["urls"].append(url)
        if not nudity_check.allowed(url):
            return None
        return seen.get(url, _jpeg())

    class Det:
        def detect(self, arr):
            tag = seen.get("tag")
            if tag == b"NUDE":
                return [{"class": "FEMALE_GENITALIA_EXPOSED", "score": 0.91}]
            if tag == b"MAYBE":
                return [{"class": "BUTTOCKS_EXPOSED", "score": 0.6}]
            return [{"class": "FACE_FEMALE", "score": 0.8}]

    monkeypatch.setattr(nudity_check, "_fetch", fetch)
    monkeypatch.setattr(nudity_check, "_detector", Det())
    return seen


async def _switches(db, check=True, hold=False):
    await db.config.insert_one({"features": {"nudity_check": check, "nudity_hold": hold}})


async def _post(db, **extra):
    c, _ = await make_user(db)
    return await make_video(db, c, remoteUrl_CF=STREAM, isReadyToStream=True, duration=20,
                            urls={"thumbnail": CDN + "thumbs/a.jpg"}, **extra)


async def test_NC1_verdict_rules():
    from app.services.nudity_check import verdict
    g = lambda sc: [{"class": "MALE_GENITALIA_EXPOSED", "score": sc}]
    b = lambda sc: [{"class": "FEMALE_BREAST_EXPOSED", "score": sc}]
    # v2 (17 Dec): the weak single stills that flooded the list are clean now
    assert verdict([g(0.43)])[0] == "clean" and verdict([b(0.45)])[0] == "clean"
    assert verdict([g(0.6)])[0] == "possible"                                    # one still: only listed
    assert verdict([g(0.7)])[0] == "possible"
    assert verdict([g(0.7), g(0.68)])[0] == "strong"                             # two stills
    assert verdict([g(0.9)])[0] == "strong"                                      # very sure, once
    assert verdict([b(0.72), b(0.75)])[0] == "possible"
    assert verdict([b(0.72), b(0.75), [{"class": "BUTTOCKS_EXPOSED", "score": 0.8}]])[0] == "strong"   # three stills
    assert verdict([[{"class": "FACE_FEMALE", "score": 0.99}, {"class": "BELLY_EXPOSED", "score": 0.9}]])[0] == "clean"
    assert verdict([[{"class": "ANUS_EXPOSED", "score": 0.3}]])[0] == "clean"
    assert verdict([])[0] == "clean"


async def test_NC2_frames_from_stream_and_photos_only_from_our_hosts():
    from app.services.nudity_check import frame_urls
    v = {"remoteUrl_CF": STREAM, "duration": 40, "urls": {"thumbnail": CDN + "t.jpg"},
         "images": [CDN + "p1.jpg", "https://evil.example.com/p.jpg", "http://" + CDN[8:] + "x.jpg",
                    "https://user:pw@customer-abc.cloudflarestream.com/x.jpg", 5]}
    urls = frame_urls(v)
    assert CDN + "p1.jpg" in urls and CDN + "t.jpg" in urls
    times = [u for u in urls if "thumbnails/thumbnail.jpg?time=" in u]
    assert len(times) == 10 and "time=2s" in times[0] and "time=38s" in times[-1]     # every 4 s of 40 s
    long = frame_urls({"remoteUrl_CF": STREAM, "duration": 600})
    assert len(long) == 15                                              # capped
    assert len(frame_urls({"remoteUrl_CF": STREAM, "duration": 2})) == 1
    assert not any("evil" in u or u.startswith("http://") or "@" in u for u in urls)
    assert frame_urls({"remoteUrl_CF": STREAM})                       # no duration: early frames
    assert frame_urls({}) == []


async def test_NC3_switch_off_does_nothing(db, fake):
    from app.services import nudity_check
    await _post(db)
    assert (await nudity_check.sweep(db)).get("off") is True
    assert await db.nudity_checks.count_documents({}) == 0


async def test_NC4_look_only_lists_but_hides_nothing(client, db, fake, rb):
    from app.services import nudity_check
    await _switches(db, check=True, hold=False)
    fake["tag"] = b"NUDE"
    vid = await _post(db)
    r = await nudity_check.sweep(db)
    assert r["strong"] == 1
    v = await db.videos.find_one({"_id": __import__("bson").ObjectId(vid)})
    assert v["privacy"] == "public" and v["moderation"]["auto"]["verdict"] == "strong"
    _, ah = await make_user(db, user_type="admin")
    q = (await client.get("/api/v1/reports/admin/queue", headers=ah)).json()
    item = next(i for i in q if i["id"] == vid)
    assert item["auto"]["verdict"] == "strong" and item["state"] != "held"


async def test_NC5_hold_hides_strong_and_restore_sticks(client, db, fake, rb):
    from bson import ObjectId
    from app.services import nudity_check
    await _switches(db, check=True, hold=True)
    fake["tag"] = b"NUDE"
    vid = await _post(db)
    await nudity_check.sweep(db)
    v = await db.videos.find_one({"_id": ObjectId(vid)})
    assert v["privacy"] == "private" and v["moderation"]["state"] == "held" and v["moderation"]["held_by"] == "nudity_check"
    assert v["moderation"]["prev_privacy"] == "public"
    _, ah = await make_user(db, user_type="admin")
    r = await client.post(f"/api/v1/reports/admin/videos/{vid}/decision", headers=ah, json={"action": "restore"})
    assert r.status_code == 200 and r.json()["privacy"] == "public"
    await nudity_check.sweep(db)                                     # never held again
    v = await db.videos.find_one({"_id": ObjectId(vid)})
    assert v["privacy"] == "public" and v["moderation"]["state"] == "cleared"
    q = (await client.get("/api/v1/reports/admin/queue", headers=ah)).json()
    assert vid not in [i["id"] for i in q]


async def test_NC6_possible_is_listed_not_hidden(db, fake, rb):
    from bson import ObjectId
    from app.services import nudity_check
    await _switches(db, check=True, hold=True)
    fake["tag"] = b"MAYBE"
    vid = await _post(db)
    r = await nudity_check.sweep(db)
    assert r["possible"] == 1
    v = await db.videos.find_one({"_id": ObjectId(vid)})
    assert v["privacy"] == "public" and v["moderation"]["auto"]["verdict"] == "possible"


async def test_NC7_clean_posts_untouched_and_checked_once(db, fake, rb):
    from bson import ObjectId
    from app.services import nudity_check
    await _switches(db)
    vid = await _post(db)
    assert (await nudity_check.sweep(db))["clean"] >= 1
    n = len(fake["urls"])
    await nudity_check.sweep(db)
    assert not any(vid in u for u in fake["urls"][n:])                # not fetched again
    v = await db.videos.find_one({"_id": ObjectId(vid)})
    assert v["privacy"] == "public" and v["moderation"]["auto"]["verdict"] == "clean"


async def test_NC8_unreadable_and_bomb_pictures_fail_quietly(db, fake, rb):
    from app.services import nudity_check
    await _switches(db)
    c, _ = await make_user(db)
    vid = await make_video(db, c, images=[CDN + "bad.jpg"], urls={}, remoteUrl_CF=None, media_type="photo")
    fake[CDN + "bad.jpg"] = b"not a picture"
    r = await nudity_check.sweep(db)
    assert r["failed"] >= 1
    row = await db.nudity_checks.find_one({"_id": f"v:{vid}"})
    assert row["state"] == "failed"
    # A decompression bomb: tiny file, huge declared size.
    from PIL import Image
    buf = io.BytesIO()
    Image.new("1", (9000, 9000)).save(buf, "PNG")
    assert nudity_check._decode(buf.getvalue()) is None
    assert nudity_check._decode(b"") is None


async def test_NC9_two_servers_never_check_the_same_post(db):
    from app.services import nudity_check
    assert await nudity_check.claim(db, "v:abc") is True
    assert await nudity_check.claim(db, "v:abc") is False
    await db.nudity_checks.update_one({"_id": "v:abc"}, {"$set": {"at": datetime.utcnow() - timedelta(minutes=30)}})
    assert await nudity_check.claim(db, "v:abc") is True             # a crashed one is taken back


async def test_NC10_profile_picture_hidden_and_restored(client, db, fake):
    from bson import ObjectId
    from app.services import nudity_check
    await _switches(db, check=True, hold=True)
    fake["tag"] = b"NUDE"
    uid, _ = await make_user(db, profile_picture=CDN + "profile-pictures/me.jpg", updated_at=datetime.utcnow())
    r = await nudity_check.sweep(db)
    assert r["strong"] >= 1
    u = await db.users.find_one({"_id": ObjectId(uid)})
    assert u["profile_picture"] is None and u["profile_picture_held"].endswith("me.jpg")
    _, ah = await make_user(db, user_type="admin")
    s = (await client.get("/api/v1/admin/nudity-check", headers=ah)).json()
    assert any(a["user_id"] == uid and a["hidden"] for a in s["avatars"])
    r = await client.post(f"/api/v1/admin/nudity-check/avatars/{uid}", headers=ah, json={"action": "restore"})
    assert r.status_code == 200
    u = await db.users.find_one({"_id": ObjectId(uid)})
    assert u["profile_picture"].endswith("me.jpg") and "profile_picture_held" not in u
    _, uh = await make_user(db)
    assert (await client.get("/api/v1/admin/nudity-check", headers=uh)).status_code in (401, 403)


async def test_NC11_fetch_refuses_other_hosts_and_redirects(monkeypatch):
    from app.services import nudity_check
    for bad in ("https://169.254.169.254/latest/meta-data", "http://customer-abc.cloudflarestream.com/x.jpg",
                "https://customer-abc.cloudflarestream.com:8443/x.jpg", "https://evil.com/?x=cloudflarestream.com",
                "https://cloudflarestream.com.evil.com/x.jpg", "file:///etc/passwd", None, 5):
        assert nudity_check.allowed(bad) is False, bad
        assert await nudity_check._fetch(bad) is None


async def test_NC12_real_detector_on_ordinary_pictures():
    pytest.importorskip("nudenet")
    from app.services import nudity_check
    from PIL import Image, ImageDraw
    pics = []
    for colour in ((200, 30, 30), (20, 120, 200), (240, 240, 240)):
        im = Image.new("RGB", (480, 854), colour)
        ImageDraw.Draw(im).ellipse((140, 200, 340, 460), fill=(90, 60, 40))
        buf = io.BytesIO()
        im.save(buf, "JPEG")
        pics.append(buf.getvalue())
    found = nudity_check._detect_many(pics)
    assert found is not None and nudity_check.verdict(found)[0] == "clean"


async def test_NC13_porn_words_found_however_written():
    from app.services.nudity_check import text_verdict
    for t in ("Watch my nudes", "P.o.r.n time", "p o r n", "p\u043ern", "p0rn", "visit pornhub . com",
              "x-videos", "sex_tape leaked", "porno\u200bgraphy", "onlyfans link in bio"):
        assert text_verdict([t])[0] == "strong", t
    for t in ("escort service Kampala", "18+ videos dm", "call-girls"):
        assert text_verdict([t])[0] == "possible", t
    for t in ("Sex education class at Kumi", "Essex trip", "Sussex", "xxxtentacion fan", "I am a b c",
              "N.B.A finals", "therapist", "grandparents porch", ""):
        assert text_verdict([t])[0] == "clean", t
    assert text_verdict(["kuzina obuzina"], {"strong": ["obuzina"]})[0] == "strong"      # admin's own words


async def test_NC14_porn_caption_held_even_with_clean_pictures(db, fake, rb):
    from bson import ObjectId
    from app.services import nudity_check
    await _switches(db, check=True, hold=True)
    vid = await _post(db, title="full sex tape link in bio", hashtags=["fyp"])
    await nudity_check.sweep(db)
    v = await db.videos.find_one({"_id": ObjectId(vid)})
    assert v["moderation"]["state"] == "held" and any(f.get("term") == "sex tape" for f in v["moderation"]["auto"]["found"])


async def test_NC15_bio_hidden_and_restored(client, db, fake):
    from bson import ObjectId
    from app.services import nudity_check
    await _switches(db, check=True, hold=True)
    uid, _ = await make_user(db, bio="DM for nudes, onlyfans in bio", updated_at=datetime.utcnow())
    await nudity_check.sweep(db)
    u = await db.users.find_one({"_id": ObjectId(uid)})
    assert u["bio"] == "" and "nudes" in u["bio_held"]
    _, ah = await make_user(db, user_type="admin")
    s = (await client.get("/api/v1/admin/nudity-check", headers=ah)).json()
    assert any(a["user_id"] == uid and a["kind"] == "bio" for a in s["avatars"])
    await client.post(f"/api/v1/admin/nudity-check/avatars/{uid}", headers=ah, json={"action": "restore"})
    u = await db.users.find_one({"_id": ObjectId(uid)})
    assert "nudes" in u["bio"]


async def test_NC16_repeat_poster_paused_then_lifted(client, db, fake, rb):
    from bson import ObjectId
    from app.services import nudity_check
    await _switches(db, check=True, hold=True)
    fake["tag"] = b"NUDE"
    c, ch = await make_user(db)
    for _ in range(2):
        await make_video(db, c, remoteUrl_CF=STREAM, duration=8)
    await nudity_check.sweep(db)
    u = await db.users.find_one({"_id": ObjectId(c)})
    assert u["mod_state"]["state"] == "limited" and u["mod_state"]["by"] == "nudity_check"
    from app.services import safe_mod
    with pytest.raises(Exception):
        await safe_mod.ensure_can(db, c, "post")
    _, ah = await make_user(db, user_type="admin")
    await client.post(f"/api/v1/admin/nudity-check/avatars/{c}", headers=ah, json={"action": "restore"})
    u = await db.users.find_one({"_id": ObjectId(c)})
    assert "mod_state" not in u
    # A person's own limit is never touched by the checker.
    d, _ = await make_user(db, mod_state={"state": "limited", "reason": "spam", "until": datetime.utcnow() + timedelta(days=3)})
    assert await nudity_check._maybe_limit(db, ObjectId(d)) is False


async def test_nc17_admin_queue_lets_staff_watch_hidden_posts(client, db):
    from tests.pressure.conftest import make_user, make_video
    from bson import ObjectId
    owner, _ = await make_user(db)
    vid = await make_video(db, owner, privacy="private", moderation={"state": "held", "flags": 3},
                           remoteUrl_CF="https://customer-abc123.cloudflarestream.com/0123456789abcdef0123456789abcdef/manifest/video.m3u8",
                           duration=20)
    photo = await make_video(db, owner, moderation={"state": "held"}, remoteUrl_CF=None, remoteUrl=None,
                             images=["https://cdn.example.com/p1.jpg", "javascript:alert(1)"])
    mp4 = await make_video(db, owner, moderation={"state": "held"}, remoteUrl_CF=None,
                           remoteUrl="https://wano.lon1.cdn.digitaloceanspaces.com/v/a.mp4")
    _, adm = await make_user(db, user_type="admin")
    rows = {r["id"]: r for r in (await client.get("/api/v1/reports/admin/queue", headers=adm)).json()}
    m = rows[vid]["media"]
    assert m["watch"] == "https://customer-abc123.cloudflarestream.com/0123456789abcdef0123456789abcdef/iframe"
    assert m["frames"] and all("/thumbnails/" in u for u in m["frames"])
    assert rows[photo]["media"]["images"] == ["https://cdn.example.com/p1.jpg"]
    assert rows[mp4]["media"]["mp4"].endswith("a.mp4")
    _, nobody = await make_user(db)
    assert (await client.get("/api/v1/reports/admin/queue", headers=nobody)).status_code == 403



async def test_nc18_staff_and_wano_accounts_listed_never_hidden_or_paused(db, fake, rb):
    from bson import ObjectId
    from app.services import nudity_check, safe_mod
    await _switches(db, check=True, hold=True)
    fake["tag"] = b"NUDE"
    team, _ = await make_user(db, user_type="admin", username="WanoTeam")
    vids = [await make_video(db, team, remoteUrl_CF=STREAM, duration=8) for _ in range(2)]
    await nudity_check.sweep(db)
    for vid in vids:
        v = await db.videos.find_one({"_id": ObjectId(vid)})
        assert v["privacy"] == "public" and v["moderation"]["auto"]["verdict"] == "strong"
        assert v["moderation"].get("state") != "held"
    assert "mod_state" not in await db.users.find_one({"_id": ObjectId(team)})
    await safe_mod.ensure_can(db, team, "post")


async def test_nc19_old_weak_flags_rejudged_once(db):
    from bson import ObjectId
    from app.services import nudity_check
    owner, _ = await make_user(db)
    weak = await make_video(db, owner, moderation={"auto": {"verdict": "possible", "found": [
        {"label": "MALE_GENITALIA_EXPOSED", "score": 0.43, "picture": 1}]}})
    sure = await make_video(db, owner, moderation={"auto": {"verdict": "strong", "found": [
        {"label": "FEMALE_GENITALIA_EXPOSED", "score": 0.92, "picture": 0}]}})
    old_strong = await make_video(db, owner, moderation={"auto": {"verdict": "strong", "found": [
        {"label": "MALE_GENITALIA_EXPOSED", "score": 0.52, "picture": 0}]}})
    words = await make_video(db, owner, moderation={"auto": {"verdict": "strong", "found": [
        {"label": "TEXT", "term": "pornhub", "score": 1.0}]}})
    assert await nudity_check.rescore_once(db) == 2
    got = {str(v["_id"]): v["moderation"]["auto"]["verdict"] async for v in db.videos.find({})}
    assert got[weak] == "clean" and got[sure] == "strong" and got[old_strong] == "possible" and got[words] == "strong"
    assert await nudity_check.rescore_once(db) == 0                    # once only


async def test_nc20_birthday_block_never_stops_staff(db):
    from app.services import birthday_gate
    await db.config.insert_one({"features": {"birthday_needed": True, "birthday_required": True}})
    team, _ = await make_user(db, user_type="admin", date_of_birth=None, birthday_skips=9)
    await birthday_gate.ensure(db, team)
    person, _ = await make_user(db, date_of_birth=None, birthday_skips=9)
    with pytest.raises(Exception):
        await birthday_gate.ensure(db, person)
