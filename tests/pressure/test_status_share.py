"""Post to Status (status_share switch, app 2.3.74). Attacks: switch off, a
guest, a missing / private / held / deleted / photo / too-long post, an
under-18 or unknown-age creator, a creator who turned it off (and the files
already made stop being handed out), polling while it's made (one job, not one
per poll), the same file reused for everyone, a busy server, one person asking
too often, a job that fails once (retried) and twice (stops), Status counted in
Admin > WhatsApp, and the real ffmpeg run (sound, no sound, landscape)."""

import secrets
import shutil
import subprocess
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio


async def _switch(db, key, on):
    await db.config.update_one({}, {"$set": {f"features.{key}": on}}, upsert=True)
    from app.services import features
    if hasattr(features, "_forget_cached"):
        features._forget_cached()


@pytest.fixture
def jobs(monkeypatch):
    """Records jobs instead of running ffmpeg."""
    from app.services import status_share
    started = []
    monkeypatch.setattr(status_share, "_start", lambda db, video, handle, key: started.append((str(video["_id"]), handle, key)))
    return started


async def _setup(db, **creator):
    await _switch(db, "status_share", True)
    cid, _ = await make_user(db, username=creator.pop("username", "sanyu_waves"), **creator)
    vid = await make_video(db, cid)
    me, h = await make_user(db)
    return cid, vid, me, h


async def test_SS1_switch_off_and_guest(client, db, jobs):
    cid, vid, me, h = await _setup(db)
    await _switch(db, "status_share", False)
    assert (await client.post(f"/api/v1/videos/{vid}/status-file", headers=h)).status_code == 404
    assert (await client.get("/api/v1/videos/status-share/setting", headers=h)).status_code == 404
    await _switch(db, "status_share", True)
    assert (await client.post(f"/api/v1/videos/{vid}/status-file")).status_code in (401, 403)
    assert jobs == []


async def test_SS2_made_once_then_reused(client, db, jobs):
    cid, vid, me, h = await _setup(db)
    r = await client.post(f"/api/v1/videos/{vid}/status-file", headers=h)
    assert r.status_code == 200 and r.json() == {"state": "working"}, r.text
    # polling while it's made: no second job
    for _ in range(5):
        assert (await client.get(f"/api/v1/videos/{vid}/status-file", headers=h)).json() == {"state": "working"}
    assert len(jobs) == 1 and jobs[0][1] == "sanyu_waves"
    url = "https://cdn.example/status/x.mp4"
    await db.status_files.update_one({"_id": jobs[0][2]}, {"$set": {"state": "ready", "url": url}})
    assert (await client.get(f"/api/v1/videos/{vid}/status-file", headers=h)).json() == {"state": "ready", "url": url}
    # someone else gets the same file, no new job
    _, h2 = await make_user(db)
    assert (await client.post(f"/api/v1/videos/{vid}/status-file", headers=h2)).json()["url"] == url
    assert len(jobs) == 1


async def test_SS3_minors_and_unknown_age_never(client, db, jobs):
    for dob in (datetime.utcnow() - timedelta(days=365 * 15), None):
        extra = {"date_of_birth": dob} if dob else {"date_of_birth": None}
        cid, vid, me, h = await _setup(db, username=f"c{secrets.token_hex(3)}", **extra)
        r = await client.post(f"/api/v1/videos/{vid}/status-file", headers=h)
        assert r.status_code == 403 and r.json()["detail"]["code"] == "creator_off"
    assert jobs == []


async def test_SS4_creator_turns_it_off(client, db, jobs):
    cid, vid, me, h = await _setup(db)
    ch = (await make_user(db))[1]
    # the creator's own setting
    from app.core.security import create_access_token
    chh = {"Authorization": f"Bearer {create_access_token({'sub': cid})}"}
    assert (await client.get("/api/v1/videos/status-share/setting", headers=chh)).json() == {"on": True, "eligible": True}
    await client.post(f"/api/v1/videos/{vid}/status-file", headers=h)
    await db.status_files.update_one({"_id": jobs[0][2]}, {"$set": {"state": "ready", "url": "https://cdn.example/a.mp4"}})
    r = await client.put("/api/v1/videos/status-share/setting", headers=chh, json={"on": False})
    assert r.json()["on"] is False
    assert await db.status_files.count_documents({"video_id": vid}) == 0
    r = await client.post(f"/api/v1/videos/{vid}/status-file", headers=ch)
    assert r.status_code == 403
    assert (await client.put("/api/v1/videos/status-share/setting", headers=chh, json={"on": "no"})).status_code == 422
    await client.put("/api/v1/videos/status-share/setting", headers=chh, json={"on": True})
    assert (await client.post(f"/api/v1/videos/{vid}/status-file", headers=ch)).json()["state"] == "working"


async def test_SS5_only_live_public_videos(client, db, jobs):
    cid, vid, me, h = await _setup(db)
    photo = await make_video(db, cid, media_type="photo", images=["https://x/a.jpg"])
    long = await make_video(db, cid, metadata={"duration": 700})
    private = await make_video(db, cid, privacy="private")
    held = await make_video(db, cid, moderation={"state": "held"})
    gone = await make_video(db, cid, is_active=False)
    nofile = await make_video(db, cid, remoteUrl_CF="https://example.com/x.m3u8")
    assert (await client.post(f"/api/v1/videos/{photo}/status-file", headers=h)).json()["detail"]["code"] == "not_video"
    assert (await client.post(f"/api/v1/videos/{long}/status-file", headers=h)).json()["detail"]["code"] == "too_long"
    assert (await client.post(f"/api/v1/videos/{nofile}/status-file", headers=h)).json()["detail"]["code"] == "not_video"
    for v in (private, held, gone, str(ObjectId()), "nonsense"):
        assert (await client.post(f"/api/v1/videos/{v}/status-file", headers=h)).status_code == 404
    assert jobs == []


async def test_SS6_busy_and_per_person_limit(client, db, jobs):
    from app.services import status_share
    cid, _, me, h = await _setup(db)
    vids = [await make_video(db, cid) for _ in range(status_share.MAX_WAITING + 1)]
    for v in vids[:status_share.MAX_WAITING]:
        assert (await client.post(f"/api/v1/videos/{v}/status-file", headers=h)).json()["state"] == "working"
    assert (await client.post(f"/api/v1/videos/{vids[-1]}/status-file", headers=h)).json() == {"state": "busy"}
    # one person, many asks in an hour
    await db.status_files.update_many({}, {"$set": {"state": "ready", "url": "https://cdn.example/r.mp4"}})
    for _ in range(status_share.PER_USER_HOUR):
        await db.status_asks.insert_one({"user": me, "at": datetime.utcnow(), "video": "x"})
    extra = await make_video(db, cid)
    r = await client.post(f"/api/v1/videos/{extra}/status-file", headers=h)
    assert r.status_code == 429
    # a file already made is still handed out
    assert (await client.post(f"/api/v1/videos/{vids[0]}/status-file", headers=h)).json()["state"] == "ready"


async def test_SS7_failure_retried_once_then_stops(client, db, jobs):
    cid, vid, me, h = await _setup(db)
    await client.post(f"/api/v1/videos/{vid}/status-file", headers=h)
    key = jobs[0][2]
    await db.status_files.update_one({"_id": key}, {"$set": {"state": "failed", "failed_at": datetime.utcnow()}})
    assert (await client.get(f"/api/v1/videos/{vid}/status-file", headers=h)).json()["state"] == "working"
    assert len(jobs) == 2
    await db.status_files.update_one({"_id": key}, {"$set": {"state": "failed", "failed_at": datetime.utcnow()}})
    r = await client.get(f"/api/v1/videos/{vid}/status-file", headers=h)
    assert r.status_code == 502 and r.json()["detail"]["code"] == "failed"
    assert len(jobs) == 2


async def test_SS8_job_marks_ready_or_failed(db, monkeypatch):
    from app.services import status_share
    vid = ObjectId()
    video = {"_id": vid, "remoteUrl": "https://wano.lon1.digitaloceanspaces.com/b/v.mp4"}

    async def src(v):
        return "file:///tmp/x.mp4"
    monkeypatch.setattr(status_share, "_source", src)
    monkeypatch.setattr(status_share, "make_file", lambda s, h: b"x" * 5000)
    monkeypatch.setattr(status_share, "_store", lambda v, b: "https://cdn.example/status/ok.mp4")
    await db.status_files.insert_many([{"_id": "k1", "state": "working"}, {"_id": "k2", "state": "working"}])
    await status_share._job(db, video, "sanyu", "k1")
    assert (await db.status_files.find_one({"_id": "k1"}))["state"] == "ready"

    def boom(s, h):
        raise RuntimeError("ffmpeg broke")
    monkeypatch.setattr(status_share, "make_file", boom)
    await status_share._job(db, video, "sanyu", "k2")
    doc = await db.status_files.find_one({"_id": "k2"})
    assert doc["state"] == "failed" and "ffmpeg broke" in doc["error"] and doc["failed_at"]


async def test_SS9_status_counted_in_whatsapp(client, db):
    await _switch(db, "wa_share", True)
    cid, _ = await make_user(db)
    vid = await make_video(db, cid)
    me, h = await make_user(db)
    assert (await client.post(f"/api/v1/videos/{vid}/share", headers=h, json={"to": "status"})).status_code == 200
    from app.services import wa_growth
    weeks = (await wa_growth.stats(db))["weeks"]
    assert sum(w["shared_status"] for w in weeks) == 1 and sum(w["shared_wa"] for w in weeks) == 0
    assert (await wa_growth.stats(db))["top"][0]["video_id"] == vid


async def test_SS10_new_launch_timers_accepted(client, db):
    await db.config.insert_one({"features": {"perf": True}})
    body = {"events": [{"name": n, "ms": 9000} for n in ("first_video_new", "first_video_guest", "first_video_member")],
            "tz": "Africa/Kampala", "net": "cellular"}
    assert (await client.post("/api/v1/perf", json=body)).status_code == 200
    _, ah = await make_user(db, user_type="admin")
    rows = (await client.get("/api/v1/admin/perf", headers=ah)).json()["rows"]
    assert {"first_video_new", "first_video_guest", "first_video_member"} <= {r["metric"] for r in rows}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
async def test_SS11_real_file_sound_silent_landscape(tmp_path):
    from app.services import status_share
    clips = {
        "sound": ["-f", "lavfi", "-i", "testsrc=size=1080x1920:rate=30", "-f", "lavfi", "-i", "sine=frequency=440",
                  "-t", "4", "-shortest"],
        "silent_landscape": ["-f", "lavfi", "-i", "testsrc=size=1280x720:rate=25", "-t", "3"],
    }
    for name, args in clips.items():
        src = tmp_path / f"{name}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", *args, "-c:v", "libx264", "-preset", "ultrafast", str(src)],
                       check=True, timeout=60)
        out = status_share.make_file(str(src), "sanyu_waves")
        dest = tmp_path / f"out-{name}.mp4"
        dest.write_bytes(out)
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
                                "-show_entries", "format=duration", "-of", "json", str(dest)],
                               capture_output=True, text=True, timeout=30).stdout
        import json
        info = json.loads(probe)
        kinds = {s["codec_type"] for s in info["streams"]}
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        assert kinds == {"video", "audio"} and (video["width"], video["height"]) == (720, 1280)
        # the clip plus the 2-second card
        length = {"sound": 4, "silent_landscape": 3}[name]
        assert abs(float(info["format"]["duration"]) - (length + status_share.CARD_SECONDS)) < 0.6


async def test_SS12_card_and_mark_safe_with_odd_names():
    from app.services import status_share
    assert status_share.clean_handle("<script>x</script>") == "scriptxscript"
    assert status_share.clean_handle("") == "wano"
    assert status_share.card_png("a" * 200)[:8] == b"\x89PNG\r\n\x1a\n"
    assert status_share.mark_png("Émile_✨")[:8] == b"\x89PNG\r\n\x1a\n"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
async def test_SS13_unreadable_video_refused_not_garbled(tmp_path):
    from app.services import status_share
    assert status_share.probe(str(tmp_path / "missing.mp4")) == (False, None)
    with pytest.raises(status_share.StatusError):
        status_share.make_file(str(tmp_path / "missing.mp4"), "x")


async def test_SS14_server_never_fetches_an_address_someone_chose(client, db, jobs):
    """The post's URLs come from the phone: only Wano's own Spaces bucket or
    Cloudflare Stream, https, .mp4, no tricks."""
    from app.services import status_share as s
    good = ["https://wano-africadev.lon1.cdn.digitaloceanspaces.com/wanoafrica-dospaces-key/videos/a.mp4",
            "https://wanoafrica-dospaces-key.lon1.digitaloceanspaces.com/videos/a.mp4",
            "https://lon1.digitaloceanspaces.com/wanoafrica-dospaces-key/videos/a.mp4",
            "https://videodelivery.net/tok/downloads/default.mp4"]
    bad = ["https://evil.com/.digitaloceanspaces.com/x.mp4", "https://evil.com/x.mp4?.digitaloceanspaces.com/",
           "http://wanoafrica-dospaces-key.lon1.digitaloceanspaces.com/a.mp4",
           "https://someone-else.lon1.digitaloceanspaces.com/a.mp4",
           "https://lon1.digitaloceanspaces.com/someone-else/a.mp4",
           "https://user:pw@wano-africadev.lon1.cdn.digitaloceanspaces.com/wanoafrica-dospaces-key/a.mp4",
           "https://wano-africadev.lon1.cdn.digitaloceanspaces.com:8443/wanoafrica-dospaces-key/a.mp4",
           "https://wano-africadev.lon1.cdn.digitaloceanspaces.com/wanoafrica-dospaces-key/a.m3u8",
           "file:///etc/passwd", "https://169.254.169.254/latest/meta-data.mp4", None, 5, "x" * 3000]
    assert all(s.safe_source(u) for u in good)
    assert not any(s.safe_source(u) for u in bad)
    await _switch(db, "status_share", True)
    cid, _ = await make_user(db, username="tricky")
    me, h = await make_user(db)
    vid = await make_video(db, cid, remoteUrl_CF="https://example.com/nope", stream_uid=None,
                           remoteUrl="https://evil.com/.digitaloceanspaces.com/x.mp4")
    assert (await client.post(f"/api/v1/videos/{vid}/status-file", headers=h)).json()["detail"]["code"] == "not_video"
    assert jobs == []
    # ffmpeg reads the post over https only, as an MP4 (never a playlist), and only the first 90 s
    args = s._input("https://videodelivery.net/tok/downloads/default.mp4")
    assert args[:4] == ["-protocol_whitelist", "https,tls,tcp", "-f", "mov"] and "file" not in args[1]
    assert args[args.index("-t") + 1] == str(s.CLIP_SECONDS)


async def test_SS15_two_taps_at_once_one_job(client, db, jobs):
    import asyncio
    cid, vid, me, h = await _setup(db)
    _, h2 = await make_user(db)
    rs = await asyncio.gather(*[client.post(f"/api/v1/videos/{vid}/status-file", headers=hh) for hh in (h, h2, h, h2, h)])
    assert all(r.status_code == 200 and r.json()["state"] == "working" for r in rs)
    assert len(jobs) == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
async def test_SS16_a_playlist_dressed_as_mp4_cannot_read_server_files(tmp_path):
    """A classic ffmpeg trick: an HLS playlist named .mp4 whose segments are the
    server's own files. Read as MP4 only, it's just a broken video."""
    from app.services import status_share
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET-KEY")
    evil = tmp_path / "evil.mp4"
    evil.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nfile://{secret}\n#EXT-X-ENDLIST\n")
    with pytest.raises(Exception):
        status_share.make_file(str(evil), "x")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
async def test_SS17_long_video_cut_to_status_length(tmp_path):
    from app.services import status_share
    src = tmp_path / "long.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x568:rate=10",
                    "-f", "lavfi", "-i", "sine=frequency=500", "-t", "100", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", "-shortest", str(src)], check=True, timeout=120)
    out = tmp_path / "out.mp4"
    out.write_bytes(status_share.make_file(str(src), "sanyu"))
    import json
    info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(out)],
                                     capture_output=True, text=True, timeout=30).stdout)
    assert abs(float(info["format"]["duration"]) - (status_share.CLIP_SECONDS + status_share.CARD_SECONDS)) < 0.6


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
async def test_SS18_file_is_in_a_format_whatsapp_status_accepts(tmp_path):
    """WhatsApp on iPhone said "Couldn't add" to the first copies: x264 had
    picked High @ level 6.2 on a microsecond timescale. Every copy must be
    Main @ 3.1, yuv420p, 30 fps, AAC 44.1 kHz stereo, moov at the front."""
    import json
    from app.services import status_share
    for name, args in {
        "sound": ["-f", "lavfi", "-i", "testsrc=size=1080x1920:rate=60", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                  "-t", "3", "-shortest"],
        "silent": ["-f", "lavfi", "-i", "testsrc=size=1280x720:rate=24", "-t", "3"],
    }.items():
        src = tmp_path / f"{name}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", *args, "-c:v", "libx264", "-preset", "ultrafast", "-profile:v", "high", "-pix_fmt", "yuv420p",
                        str(src)], check=True, timeout=60)
        dest = tmp_path / f"out-{name}.mp4"
        dest.write_bytes(status_share.make_file(str(src), "sanyu"))
        info = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_type,codec_name,profile,level,pix_fmt,r_frame_rate,time_base,sample_rate,channels",
             "-of", "json", str(dest)], capture_output=True, text=True, timeout=30).stdout)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        a = next(s for s in info["streams"] if s["codec_type"] == "audio")
        assert (v["codec_name"], v["profile"], v["level"], v["pix_fmt"]) == ("h264", "Main", 31, "yuv420p"), v
        assert v["r_frame_rate"] == "30/1" and v["time_base"] == "1/30000", v
        assert (a["codec_name"], a["sample_rate"], a["channels"]) == ("aac", "44100", 2), a
        head = dest.read_bytes()[:4096]
        assert b"moov" in head                                   # faststart


async def test_SS19_copies_made_the_old_way_are_made_again(client, db, jobs):
    from app.services import status_share
    assert status_share._key("v1", "Sanyu").endswith(f":r{status_share.RECIPE}") and status_share.RECIPE >= 2
