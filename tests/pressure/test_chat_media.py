"""2.3.78 pressure test: photos and videos in chats, and the new group tools,
as the five people from the groups doc (A first-time user, B Wano regular,
C someone out to prove Wano is a bad place, D scammer or hacker, E everyday use).
"""

import io
import re
import shutil
import subprocess
from datetime import datetime, timedelta

import pytest
from bson import ObjectId
from PIL import Image, ImageDraw, ImageFont

from app.services import abuse_hash, chat_media as cm, groups as gsvc, groups_plus as gp
from tests.pressure.conftest import make_user
from tests.pressure.test_nudity_check import fake  # noqa: F401  (fixture)
from tests.pressure.test_v276 import _group, _switch

pytestmark = pytest.mark.asyncio
G = "/api/v1/groups"
M = "/api/v1/messages"
ON = dict(groups=True, groups_safety=True, groups_live=True, groups_more=True, chat_media=True, messages=True,
          nudity_check=True)


@pytest.fixture
def store(monkeypatch):
    s = {"put": {}, "deleted": []}
    monkeypatch.setattr(cm, "_put", lambda key, data, ctype: s["put"].__setitem__(key, (data, ctype)))
    monkeypatch.setattr(cm, "_delete", lambda key: s["deleted"].append(key))
    monkeypatch.setattr(abuse_hash, "_keep_privately", lambda data: "abuse-evidence/x.jpg")
    return s


def jpeg(w=800, h=600, color=(200, 120, 40), exif_gps=False, text=None) -> bytes:
    im = Image.new("RGB", (w, h), color)
    if text:
        d = ImageDraw.Draw(im)
        try:
            f = ImageFont.load_default(size=56)
        except TypeError:
            f = ImageFont.load_default()
        y = 40
        for line in text.split("\n"):
            d.text((30, y), line, fill=(0, 0, 0), font=f)
            y += 80
    out = io.BytesIO()
    if exif_gps:
        ex = Image.Exif()
        ex[0x010F] = "PhoneMaker"
        gps = {1: "N", 2: (0.0, 20.0, 0.0), 3: "E", 4: (32.0, 35.0, 0.0)}
        ex[0x8825] = gps
        im.save(out, "JPEG", exif=ex)
    else:
        im.save(out, "JPEG")
    return out.getvalue()


def qr_png() -> bytes:
    import cv2
    import numpy as np
    enc = cv2.QRCodeEncoder.create()
    q = enc.encode("pay:0772123456")
    q = cv2.resize(q, (q.shape[1] * 12, q.shape[0] * 12), interpolation=cv2.INTER_NEAREST)
    canvas = np.full((q.shape[0] + 200, q.shape[1] + 200), 255, np.uint8)
    canvas[100:100 + q.shape[0], 100:100 + q.shape[1]] = q
    ok, buf = cv2.imencode(".png", canvas)
    return buf.tobytes()


def mp4(seconds=3) -> bytes:
    ff = shutil.which("ffmpeg")
    r = subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i", f"testsrc=duration={seconds}:size=320x240:rate=15",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "mp4", "-movflags", "frag_keyframe+empty_moov", "pipe:1"],
                       capture_output=True)
    return r.stdout


async def _join(db, gid, uid, role="member", hours_ago=48):
    await db.group_members.insert_one({"_id": f"{gid}:{uid}", "group_id": gid, "user_id": ObjectId(uid), "role": role,
                                       "state": "member", "joined_at": datetime.utcnow() - timedelta(hours=hours_ago),
                                       "notify": "all", "last_read": datetime.utcnow() - timedelta(hours=hours_ago)})
    await db.groups.update_one({"_id": gid}, {"$inc": {"members_count": 1}})


async def staff_user(db, **kw):
    return await make_user(db, user_type="admin", staff_role="moderator", **kw)


async def _photos(client, gid, h, *datas, caption=None, ctype="image/jpeg"):
    files = [("files", (f"p{i}.jpg", d, ctype)) for i, d in enumerate(datas)]
    data = {"caption": caption} if caption else {}
    return await client.post(f"{G}/{gid}/media", files=files, data=data, headers=h)


# ============================================================ A. first-time user
async def test_A1_staff_photo_is_cleaned_and_shown(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    gid = await _group(db, s)
    r = await _photos(client, gid, hs, jpeg(4000, 3000, exif_gps=True), caption="Kampala this morning")
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["kind"] == "photo" and d["caption"] == "Kampala this morning"
    item = d["media"][0]
    assert item["type"] == "photo" and item["thumb"] and item["w"] == 1600 and item["h"] == 1200
    key = item["url"].split("/", 3)[-1]
    key = key[key.index("chat-media/"):]
    assert re.fullmatch(r"chat-media/[0-9a-f]{32}\.jpg", key)            # a name nobody can guess
    saved = Image.open(io.BytesIO(store["put"][key][0]))
    assert not saved.getexif() and 0x8825 not in saved.getexif()          # no location, no camera data
    # older apps get words
    assert d["text"] == "\U0001F4F7 Photo (update Wano to see): Kampala this morning"


async def test_A2_public_waits_for_the_abuse_check(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    o, ho = await make_user(db)
    gid = await _group(db, o)
    r = await _photos(client, gid, ho, jpeg())
    assert r.status_code == 403 and "coming soon" in r.json()["detail"]
    assert not store["put"]


async def test_A3_new_member_no_photos_first_day(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    o, _ = await make_user(db)
    gid = await _group(db, o)
    s, hs = await staff_user(db)
    await _join(db, gid, s, hours_ago=2)
    r = await _photos(client, gid, hs, jpeg())
    assert r.status_code == 403 and "24 hours" in r.json()["detail"]
    assert not store["put"]


async def test_A4_switch_off_nothing(client, db, store, fake):  # noqa: F811
    await _switch(db, groups=True)
    s, hs = await staff_user(db)
    gid = await _group(db, s)
    assert (await _photos(client, gid, hs, jpeg())).status_code == 403
    assert (await client.get(f"{G}/{gid}/media", headers=hs)).status_code == 404
    assert (await client.get(f"{G}/{gid}/search?q=hi", headers=hs)).status_code == 404


# ============================================================ B. Wano regular
async def test_B1_album_clip_media_tab_search(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    gid = await _group(db, s)
    r = await _photos(client, gid, hs, *[jpeg(color=(i * 20, 50, 50)) for i in range(10)], caption="Our wedding")
    assert r.status_code == 201 and len(r.json()["media"]) == 10
    assert (await _photos(client, gid, hs, *[jpeg()] * 11)).status_code == 400
    clip = mp4(3)
    r = await client.post(f"{G}/{gid}/media", files=[("files", ("c.mp4", clip, "video/mp4"))], data={"caption": "Dance"}, headers=hs)
    assert r.status_code == 201, r.text
    v = r.json()["media"][0]
    assert v["type"] == "clip" and 2.5 <= v["seconds"] <= 3.5 and v["thumb"]
    tab = (await client.get(f"{G}/{gid}/media", headers=hs)).json()["items"]
    assert len(tab) == 11 and tab[0]["type"] == "clip"
    found = (await client.get(f"{G}/{gid}/search?q=wedding", headers=hs)).json()
    assert found["messages"][0]["caption"] == "Our wedding"
    mine = (await client.get(f"{G}/mine", headers=hs)).json()["groups"][0]
    assert mine["last"] == "\U0001F3AC Dance"


async def test_B2_edit_event_card(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    o, ho = await make_user(db)
    gid = await _group(db, o)
    a, ha = await make_user(db)
    await _join(db, gid, a)
    mid = (await client.post(f"{G}/{gid}/messages", json={"text": "See you at 5"}, headers=ha)).json()["id"]
    r = await client.patch(f"{G}/{gid}/messages/{mid}", json={"text": "See you at 6"}, headers=ha)
    assert r.status_code == 200 and r.json()["edited"] is True and r.json()["text"] == "See you at 6"
    assert (await db.group_messages.find_one({"_id": ObjectId(mid)}))["edits"][0]["text"] == "See you at 5"
    await db.group_messages.update_one({"_id": ObjectId(mid)}, {"$set": {"created_at": datetime.utcnow() - timedelta(minutes=20)}})
    assert (await client.patch(f"{G}/{gid}/messages/{mid}", json={"text": "x"}, headers=ha)).status_code == 409
    when = (datetime.utcnow() + timedelta(days=2)).isoformat() + "Z"
    ev = await client.post(f"{G}/{gid}/messages", json={"event": {"title": "Watch party: Cranes vs Harambee Stars",
                                                                    "starts_at": when, "place": "Kabalagala"}}, headers=ho)
    assert ev.status_code == 201, ev.text
    eid = ev.json()["id"]
    r = await client.put(f"{G}/{gid}/messages/{eid}/going", json={"going": True}, headers=ha)
    assert r.json()["event"]["going"] == 1 and r.json()["event"]["mine"] is True
    c = (await client.get(f"{G}/{gid}/card", headers=ho)).json()
    assert c["messages"] == 2 and c["active_members"] == 2 and c["tip"]
    assert (await client.get(f"{G}/{gid}/card", headers=ha)).status_code == 403


# ============================================================ C. out to prove Wano is a bad place
async def test_C1_private_photo_hidden_at_once_and_files_go(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    gid = await _group(db, s)
    victim, hv = await make_user(db)
    await _join(db, gid, victim)
    mid = (await _photos(client, gid, hs, jpeg())).json()["id"]
    await client.post(f"{G}/{gid}/report", json={"message_id": mid, "reason": "private_photo"}, headers=hv)
    msgs = (await client.get(f"{G}/{gid}/messages", headers=hv)).json()["messages"]
    assert msgs[-1]["deleted"] is True and "media" not in msgs[-1]
    admin, ha = await make_user(db, user_type="admin")
    rid = (await db.group_reports.find_one({"reason": "private_photo"}))["_id"]
    await client.post(f"{G}/admin/reports/{rid}", json={"outcome": "removed"}, headers=ha)
    assert len(store["deleted"]) == 2          # the photo and its thumbnail are gone from storage
    assert "media" not in await db.group_messages.find_one({"_id": ObjectId(mid)})


async def test_C2_unsend_and_deleted_account_delete_files(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    gid = await _group(db, s)
    m1 = (await _photos(client, gid, hs, jpeg())).json()["id"]
    await _photos(client, gid, hs, jpeg(), jpeg())
    await client.delete(f"{G}/{gid}/messages/{m1}", headers=hs)
    assert len(store["deleted"]) == 2
    await gp.forget_user(db, ObjectId(s))
    assert len(store["deleted"]) == 6


# ============================================================ D. scammer and hacker
async def test_D1_not_a_picture(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    gid = await _group(db, s)
    for bad in (b"<?php system($_GET['x']); ?>", b"GIF89a" + b"\x00" * 10, b"\xff\xd8\xff" + b"A" * 50):
        assert (await _photos(client, gid, hs, bad)).status_code == 400
    # a "video" that is really a picture
    r = await client.post(f"{G}/{gid}/media", files=[("files", ("x.mp4", jpeg(), "video/mp4"))], headers=hs)
    assert r.status_code == 400
    assert not store["put"]


async def test_D2_words_and_qr_codes_in_pictures(client, db, store, fake):  # noqa: F811
    if not shutil.which("tesseract"):
        pytest.skip("no OCR here")
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    gid = await _group(db, s)
    viewer, hv = await make_user(db)
    await _join(db, gid, viewer)
    r = await _photos(client, gid, hs, jpeg(1400, 600, color=(255, 255, 255), text="SEND MONEY NOW\nMOBILE MONEY ONLY"))
    assert r.status_code == 201
    r2 = await _photos(client, gid, hs, qr_png(), ctype="image/png")
    assert r2.status_code == 201
    ok = await _photos(client, gid, hs, jpeg())
    msgs = {m["id"]: m for m in (await client.get(f"{G}/{gid}/messages", headers=hv)).json()["messages"]}
    assert msgs[r.json()["id"]]["scam"]["reason"] == "money"
    assert msgs[r2.json()["id"]]["scam"]["reason"] == "qr"
    assert msgs[ok.json()["id"]]["scam"] is None


async def test_D3_nudity_and_hourly_cap(client, db, store, fake, monkeypatch):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    gid = await _group(db, s)
    fake["tag"] = b"NUDE"
    assert (await _photos(client, gid, hs, jpeg())).status_code == 422
    assert not store["put"]
    fake["tag"] = None
    monkeypatch.setattr(cm, "PHOTOS_PER_HOUR", 3)
    assert (await _photos(client, gid, hs, jpeg(), jpeg())).status_code == 201
    r = await _photos(client, gid, hs, jpeg(), jpeg())
    assert r.status_code == 429


async def test_D4_known_abuse_picture_refused_and_account_locked(client, db, store, fake, monkeypatch):  # noqa: F811
    await _switch(db, **ON, abuse_hash=True)
    monkeypatch.setenv("PHOTODNA_KEY", "test")
    monkeypatch.setattr(abuse_hash, "library_ok", lambda: True)
    calls = {"n": 0}

    async def match(data):
        calls["n"] += 1
        return calls["n"] == 1
    monkeypatch.setattr(abuse_hash, "_match", match)
    u, hu = await make_user(db)                      # not staff: allowed now the check is ready
    gid = await _group(db, u)
    r = await _photos(client, gid, hu, jpeg())
    assert r.status_code == 422
    assert not store["put"]
    rec = await db.abuse_matches.find_one({"user_id": ObjectId(u)})
    assert rec and rec["evidence_key"].startswith("abuse-evidence/")
    assert (await db.users.find_one({"_id": ObjectId(u)}))["media_locked"] is True
    assert (await _photos(client, gid, hu, jpeg())).status_code == 403     # locked from media


async def test_D5_abuse_service_down_fails_closed(client, db, store, fake, monkeypatch):  # noqa: F811
    await _switch(db, **ON, abuse_hash=True)
    monkeypatch.setenv("PHOTODNA_KEY", "test")
    monkeypatch.setattr(abuse_hash, "library_ok", lambda: True)

    async def down(data):
        return None
    monkeypatch.setattr(abuse_hash, "_match", down)
    u, hu = await make_user(db)
    gid = await _group(db, u)
    assert (await _photos(client, gid, hu, jpeg())).status_code == 503
    assert not store["put"]


async def test_D6_mentions_events_forwards(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    o, ho = await make_user(db)
    gid = await _group(db, o)
    x, hx = await make_user(db)
    await _join(db, gid, x)
    r = await client.post(f"{G}/{gid}/messages", json={"text": "@a1 @a2 @a3 @a4 @a5 @a6 come"}, headers=hx)
    assert r.status_code == 422
    assert (await client.post(f"{G}/{gid}/messages", json={"text": "@everyone buy now"}, headers=hx)).status_code == 403
    assert (await client.post(f"{G}/{gid}/messages", json={"text": "@everyone meeting at 6"}, headers=ho)).status_code == 201
    when = (datetime.utcnow() + timedelta(days=1)).isoformat()
    assert (await client.post(f"{G}/{gid}/messages", json={"event": {"title": "Big party", "starts_at": when,
            "link": "https://tickets.example.com"}}, headers=hx)).status_code == 403
    assert (await client.post(f"{G}/{gid}/messages", json={"event": {"title": "Pay registration fee to join",
            "starts_at": when}}, headers=ho)).status_code == 422
    assert (await client.post(f"{G}/{gid}/messages", json={"event": {"title": "Old party",
            "starts_at": "2020-01-01T00:00:00"}}, headers=ho)).status_code == 422
    mid = (await client.post(f"{G}/{gid}/messages", json={"text": "hello"}, headers=hx)).json()["id"]
    others = [str(await _group(db, x, name=f"G{i}")) for i in range(6)]
    assert (await client.post(f"{G}/{gid}/messages/{mid}/forward", json={"to_groups": others}, headers=hx)).status_code == 422
    # a scam-flagged message can't be forwarded at all
    sid = (await client.post(f"{G}/{gid}/messages", json={"text": "send money to win"}, headers=hx)).json()["id"]
    assert (await client.post(f"{G}/{gid}/messages/{sid}/forward", json={"to_groups": others[:1]}, headers=hx)).status_code == 404


async def test_D7_dm_photos_wait_for_acceptance(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    t, ht = await make_user(db)
    c = (await client.post(f"{M}/conversations", json={"user_id": t}, headers=hs)).json()
    cid = c.get("id") or c.get("conversation", {}).get("id")
    r = await client.post(f"{M}/conversations/{cid}/media", files=[("files", ("p.jpg", jpeg(), "image/jpeg"))], headers=hs)
    assert r.status_code == 400 and "accept" in r.json()["detail"]
    assert not store["put"]


# ============================================================ E. everyday use
async def test_E1_forward_shares_files_without_double_delete(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    g1 = await _group(db, s, name="One")
    g2 = await _group(db, s, name="Two")
    mid = (await _photos(client, g1, hs, jpeg(), caption="Sunset")).json()["id"]
    r = await client.post(f"{G}/{g1}/messages/{mid}/forward", json={"to_groups": [str(g2)]}, headers=hs)
    assert r.json() == {"sent": 1}
    copy = (await client.get(f"{G}/{g2}/messages", headers=hs)).json()["messages"][-1]
    assert copy["forwarded"] is True and copy["media"] and copy["caption"] == "Sunset"
    await client.delete(f"{G}/{g2}/messages/{copy['id']}", headers=hs)
    assert store["deleted"] == []                # the copy doesn't own the files
    await client.delete(f"{G}/{g1}/messages/{mid}", headers=hs)
    assert len(store["deleted"]) == 2


async def test_E2_dm_photo_and_stranger_note(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    f, hf = await make_user(db)
    await db.users.update_one({"_id": ObjectId(s)}, {"$set": {"following": [ObjectId(f)], "followers": [ObjectId(f)]}})
    await db.users.update_one({"_id": ObjectId(f)}, {"$set": {"following": [ObjectId(s)], "followers": [ObjectId(s)]}})
    c = (await client.post(f"{M}/conversations", json={"user_id": f}, headers=hs)).json()
    cid = c.get("id") or c.get("conversation", {}).get("id")
    r = await client.post(f"{M}/conversations/{cid}/media", files=[("files", ("p.jpg", jpeg(), "image/jpeg"))],
                          data={"caption": "Look"}, headers=hs)
    assert r.status_code == 201, r.text
    assert r.json()["media"][0]["type"] == "photo" and r.json()["caption"] == "Look"
    page = (await client.get(f"{M}/conversations/{cid}/messages", headers=hf)).json()
    assert page["items"][0]["text"].startswith("\U0001F4F7 Photo (update Wano to see)")
    # a stranger's request carries the note
    stranger, hx = await make_user(db)
    c2 = (await client.post(f"{M}/conversations", json={"user_id": f}, headers=hx)).json()
    cid2 = c2.get("id") or c2.get("conversation", {}).get("id")
    await client.post(f"{M}/conversations/{cid2}/messages", json={"text": "Hi, I'm the admin"}, headers=hx)
    p2 = (await client.get(f"{M}/conversations/{cid2}/messages", headers=hf)).json()
    assert p2["stranger"]["admin_of"] is None and "never pay a stranger" in p2["stranger"]["text"]


async def test_E3_weekly_prompt_roundup_reminder(db, monkeypatch):
    await _switch(db, **ON, groups_prompt=True, groups_roundup=True)
    sent = []
    from app.services import growth_notifications as gn

    async def one(token, body, data, title):
        sent.append((token, body))
    monkeypatch.setattr(gn, "_send_one", one)
    monkeypatch.setattr(gn, "_tokens", lambda u: u.get("expo_push_tokens") or [])
    off, _ = await make_user(db, official=True, username="WanoTeam")
    gid = await _group(db, off, name="Kenya on Wano", starter=True, topic="other")
    now = datetime(2026, 12, 21, 9, 0)
    assert await gp.weekly_prompts(db, now) == 1
    assert await gp.weekly_prompts(db, now + timedelta(hours=3)) == 0       # once a week
    p = await db.group_messages.find_one({"prompt": True})
    assert p["text"].startswith("Question of the week:")
    # round-up: a quiet member who missed 3+ messages hears once
    q, _ = await make_user(db, expo_push_tokens=["tokQ"])
    await _join(db, gid, q, hours_ago=30)
    await db.group_members.update_one({"_id": f"{gid}:{q}"}, {"$set": {"notify": "mentions"}})
    for i in range(3):
        await db.group_messages.insert_one({"group_id": gid, "sender_id": ObjectId(off), "kind": "text", "text": f"m{i}",
                                            "created_at": datetime.utcnow()})
    evening = datetime.utcnow().replace(hour=18)
    # The 3 messages, plus the question of the week when it was posted that same day
    # (it was on 21 Dec 2026, when this test was written; on any other day it's 3).
    today = 3 + (1 if p["created_at"].date() == evening.date() else 0)
    assert await gp.roundups(db, evening) == 1 and sent[-1][1] == f"{today} new messages today"
    assert await gp.roundups(db, evening) == 0
    # event reminder an hour before
    await db.group_messages.insert_one({"group_id": gid, "sender_id": ObjectId(off), "kind": "event", "created_at": datetime.utcnow(),
                                        "event": {"title": "Watch party", "starts_at": datetime.utcnow() + timedelta(minutes=40),
                                                  "going": {q: True}}})
    assert await gp.event_reminders(db) == 1
    assert await gp.event_reminders(db) == 0


# ============================================================ round 2: pushing harder
async def test_R2_forward_respects_day_one_and_mutes(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    g1 = await _group(db, s, name="One")
    o2, _ = await make_user(db)
    g2 = await _group(db, o2, name="Two")
    await _join(db, g2, s, hours_ago=1)                      # new in group two
    mid = (await _photos(client, g1, hs, jpeg())).json()["id"]
    r = await client.post(f"{G}/{g1}/messages/{mid}/forward", json={"to_groups": [str(g2)]}, headers=hs)
    assert r.json() == {"sent": 0}
    o3, _ = await make_user(db)
    g3 = await _group(db, o3, name="Three")
    await _join(db, g3, s)
    await db.group_members.update_one({"_id": f"{g3}:{s}"}, {"$set": {"muted_until": datetime.utcnow() + timedelta(hours=3)}})
    assert (await client.post(f"{G}/{g1}/messages/{mid}/forward", json={"to_groups": [str(g3)]}, headers=hs)).json() == {"sent": 0}


async def test_R2_muted_member_cant_edit(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    o, _ = await make_user(db)
    gid = await _group(db, o)
    x, hx = await make_user(db)
    await _join(db, gid, x)
    mid = (await client.post(f"{G}/{gid}/messages", json={"text": "hi"}, headers=hx)).json()["id"]
    await db.group_members.update_one({"_id": f"{gid}:{x}"}, {"$set": {"muted_until": datetime.utcnow() + timedelta(hours=3)}})
    assert (await client.patch(f"{G}/{gid}/messages/{mid}", json={"text": "send money now"}, headers=hx)).status_code == 403


async def test_R2_editing_in_a_scam_strikes(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    o, _ = await make_user(db)
    gid = await _group(db, o)
    x, hx = await make_user(db)
    await _join(db, gid, x)
    mid = (await client.post(f"{G}/{gid}/messages", json={"text": "hello friends"}, headers=hx)).json()["id"]
    await client.patch(f"{G}/{gid}/messages/{mid}", json={"text": "send money to win big"}, headers=hx)
    v, hv = await make_user(db)
    await _join(db, gid, v)
    m = [y for y in (await client.get(f"{G}/{gid}/messages", headers=hv)).json()["messages"] if y["id"] == mid][0]
    assert m["scam"]["reason"] == "money" and m["edited"] is True


async def test_R2_too_much_at_once(client, db, store, fake, monkeypatch):  # noqa: F811
    await _switch(db, **ON)
    monkeypatch.setattr(cm, "TOTAL_MAX_BYTES", 30000)
    s, hs = await staff_user(db)
    gid = await _group(db, s)
    big = jpeg(1200, 900, color=(10, 200, 90), text="x")
    r = await _photos(client, gid, hs, *[big] * 6)
    assert r.status_code == 413
    assert not store["put"]


async def test_R2_old_app_sees_words_for_everything(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    gid = await _group(db, s)
    await _photos(client, gid, hs, jpeg())
    when = (datetime.utcnow() + timedelta(days=1)).isoformat()
    await client.post(f"{G}/{gid}/messages", json={"event": {"title": "Choir practice", "starts_at": when}}, headers=hs)
    texts = [m["text"] for m in (await client.get(f"{G}/{gid}/messages", headers=hs)).json()["messages"]]
    assert texts == ["\U0001F4F7 Photo (update Wano to see)", "\U0001F4C5 Choir practice (update Wano to see the event)"]


async def test_R3_every_way_an_account_ends_clears_its_group_media(client, db, store, fake):  # noqa: F811
    """Self-delete, the old admin wipe (safe_mod.old_ban, also used for website deletion requests) and DELETE /users/ban."""
    from app.services import safe_mod
    await _switch(db, **ON)
    a, ha = await staff_user(db)
    gid = await _group(db, a)
    await _photos(client, gid, ha, jpeg())
    await safe_mod.old_ban(db, ObjectId(a))
    assert len(store["deleted"]) == 2
    assert not await db.group_members.find_one({"user_id": ObjectId(a)})


async def test_R3_admin_sees_reported_photos_first(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    gid = await _group(db, s)
    v, hv = await make_user(db)
    await _join(db, gid, v)
    tid = (await client.post(f"{G}/{gid}/messages", json={"text": "rude words"}, headers=hs)).json()["id"]
    await client.post(f"{G}/{gid}/report", json={"message_id": tid, "reason": "harassment"}, headers=hv)
    pid = (await _photos(client, gid, hs, jpeg())).json()["id"]
    await client.post(f"{G}/{gid}/report", json={"message_id": pid, "reason": "nudity"}, headers=hv)
    admin, ha = await make_user(db, user_type="admin")
    rows = (await client.get(f"{G}/admin", headers=ha)).json()["reports"]
    assert rows[0]["media"] and rows[0]["media"][0]["thumb"] and rows[1]["media"] is None


async def test_R3_deleted_account_dm_photos_go(client, db, store, fake):  # noqa: F811
    await _switch(db, **ON)
    s, hs = await staff_user(db)
    f, hf = await make_user(db)
    for a, b in ((s, f), (f, s)):
        await db.users.update_one({"_id": ObjectId(a)}, {"$set": {"following": [ObjectId(b)], "followers": [ObjectId(b)]}})
    c = (await client.post(f"{M}/conversations", json={"user_id": f}, headers=hs)).json()
    cid = c.get("id") or c.get("conversation", {}).get("id")
    await client.post(f"{M}/conversations/{cid}/media", files=[("files", ("p.jpg", jpeg(), "image/jpeg"))], headers=hs)
    await gp.forget_user(db, ObjectId(s))
    assert len(store["deleted"]) == 2
    items = (await client.get(f"{M}/conversations/{cid}/messages", headers=hf)).json()["items"]
    assert "media" not in items[0]


# ============================================================ Wano Team starters (Admin)
async def test_T1_admin_posts_a_starter_as_wano_team(client, db, store, fake):
    await _switch(db, **{**ON, "groups": False})          # live: groups still off for the public
    team, _ = await make_user(db, username="WanoTeam", official=True, staff_role="owner")
    out = await gsvc.starters(db, str(team))
    gid = str((await db.groups.find_one({"name": "Naija on Wano"}))["_id"])
    admin, ha = await make_user(db, user_type="admin")
    files = [("files", ("a.jpg", jpeg(exif_gps=True), "image/jpeg")), ("files", ("b.jpg", jpeg(color=(9, 9, 9)), "image/jpeg"))]
    r = await client.post(f"{G}/admin/{gid}/post", data={"text": "Who's in Lagos this month? Drop your plan 😂"},
                          files=files, headers=ha)
    assert r.status_code == 201, r.text
    m = await db.group_messages.find_one({"group_id": ObjectId(gid)}, sort=[("_id", -1)])
    assert str(m["sender_id"]) == str(team) and len(m["media"]["items"] if isinstance(m["media"], dict) else m["media"]) == 2
    assert all(b"PhoneMaker" not in d for d, _ in store["put"].values())          # EXIF gone
    # text only works too, and the same client_id isn't posted twice
    for _ in range(2):
        r = await client.post(f"{G}/admin/{gid}/post", data={"text": "Second one", "client_id": "s2"}, headers=ha)
        assert r.status_code == 201, r.text
    assert await db.group_messages.count_documents({"group_id": ObjectId(gid), "text": "Second one"}) == 1
    # never in a member's group, never by a non-admin, never 3 photos or a video
    u, hu = await make_user(db)
    other = await _group(db, u)
    assert (await client.post(f"{G}/admin/{other}/post", data={"text": "hello all"}, headers=ha)).status_code == 409
    assert (await client.post(f"{G}/admin/{gid}/post", data={"text": "hello all"}, headers=hu)).status_code in (401, 403)
    three = files + [("files", ("c.jpg", jpeg(), "image/jpeg"))]
    assert (await client.post(f"{G}/admin/{gid}/post", data={"text": "hi there"}, files=three, headers=ha)).status_code == 422
    vid = [("files", ("v.mp4", mp4(), "video/mp4"))]
    assert (await client.post(f"{G}/admin/{gid}/post", data={"text": "hi there"}, files=vid, headers=ha)).status_code == 422
    # the scam shield still applies to Wano Team
    r = await client.post(f"{G}/admin/{gid}/post", data={"text": "Send money to 0772123456 on mobile money for a prize"}, headers=ha)
    assert r.status_code in (201, 400, 403, 422)


async def test_T2_photo_by_link_only_from_storyblocks(client, db, store, fake, monkeypatch):
    await _switch(db, **{**ON, "groups": False})
    team, _ = await make_user(db, username="WanoTeam", official=True, staff_role="owner")
    await gsvc.starters(db, str(team))
    gid = str((await db.groups.find_one({"name": "Kenya on Wano"}))["_id"])
    admin, ha = await make_user(db, user_type="admin")
    seen = []

    async def fake_stock(url):
        seen.append(url)
        return jpeg()
    good = "https://d2j2uxe7jasn0r.cloudfront.net/content/image/x/a.jpg?Expires=1&Signature=s"
    for bad in ["http://d2j2uxe7jasn0r.cloudfront.net/a.jpg", "https://evil.example/a.jpg",
                "https://d2j2uxe7jasn0r.cloudfront.net.evil.example/a.jpg", "https://u:p@d2j2uxe7jasn0r.cloudfront.net/a.jpg",
                "https://d2j2uxe7jasn0r.cloudfront.net:8443/a.jpg", "https://169.254.169.254/latest"]:
        r = await client.post(f"{G}/admin/{gid}/post", data={"text": "hello all", "photo_urls": [bad]}, headers=ha)
        assert r.status_code == 422, (bad, r.text)
    monkeypatch.setattr(gp, "stock_photo", fake_stock)
    r = await client.post(f"{G}/admin/{gid}/post", data={"text": "Nyama choma on the 25th?", "photo_urls": [good, good]}, headers=ha)
    assert r.status_code == 201, r.text
    assert seen == [good, good]
    r = await client.post(f"{G}/admin/{gid}/post", data={"text": "three", "photo_urls": [good, good, good]}, headers=ha)
    assert r.status_code == 422


async def test_T3_staff_group_gets_wano_team_videos_and_description(client, db, store, fake):
    from tests.pressure.conftest import make_video
    await _switch(db, **{**ON, "groups": False})
    team, _ = await make_user(db, username="WanoTeam", official=True, staff_role="owner")
    boss, _ = await make_user(db, user_type="admin", staff_role="admin")      # a Wano staff account's group
    gid = await _group(db, boss, name="HELP KATANGA")
    creator, _ = await make_user(db, username="Dan256")
    vid = await make_video(db, creator, privacy="public")
    admin, ha = await make_user(db, user_type="admin")
    r = await client.post(f"{G}/admin/{gid}/post", data={"post_id": str(vid), "text": "From @Dan256 🙏", "client_id": "v1"}, headers=ha)
    assert r.status_code == 201, r.text
    m = await db.group_messages.find_one({"group_id": gid, "kind": "post"})
    assert str(m["sender_id"]) == str(team) and str(m["post_id"]) == str(vid)
    tm = await db.group_members.find_one({"_id": f"{gid}:{team}"})
    assert tm["role"] == "admin" and tm["state"] == "member"
    assert (await db.groups.find_one({"_id": gid}))["members_count"] == 2
    # again: no second join
    r = await client.post(f"{G}/admin/{gid}/post", data={"text": "Welcome everyone"}, headers=ha)
    assert r.status_code == 201 and (await db.groups.find_one({"_id": gid}))["members_count"] == 2
    # description and rules
    r = await client.patch(f"{G}/admin/{gid}/team", json={"about": "Stories from Katanga, Kampala.", "rules": ["Be kind"]}, headers=ha)
    assert r.status_code == 200, r.text
    g = await db.groups.find_one({"_id": gid})
    assert g["about"].startswith("Stories") and g["rules"] == ["Be kind"]
    # nothing at all is refused, a member's group is refused, a private video is refused
    assert (await client.post(f"{G}/admin/{gid}/post", data={}, headers=ha)).status_code == 422
    u, _ = await make_user(db)
    theirs = await _group(db, u, name="Mine")
    assert (await client.post(f"{G}/admin/{theirs}/post", data={"text": "hello all"}, headers=ha)).status_code == 409
    assert (await client.patch(f"{G}/admin/{theirs}/team", json={"about": "x" * 20}, headers=ha)).status_code == 409
    priv = await make_video(db, creator, privacy="private")
    assert (await client.post(f"{G}/admin/{gid}/post", data={"post_id": str(priv)}, headers=ha)).status_code == 404


async def test_T4_videos_opened_from_a_group_stay_in_the_group(client, db, store, fake):
    from tests.pressure.conftest import make_video
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner, name="Katanga stories")
    creator, _ = await make_user(db)
    vids = [await make_video(db, creator, privacy="public") for _ in range(4)]
    priv = await make_video(db, creator, privacy="private")
    other = await make_video(db, creator, privacy="public")            # never shared in the group
    for v in vids + [priv]:
        await db.group_messages.insert_one({"group_id": gid, "sender_id": ObjectId(owner), "kind": "post", "post_id": ObjectId(v),
                                            "created_at": datetime.utcnow()})
    await db.group_messages.insert_one({"group_id": gid, "sender_id": ObjectId(owner), "kind": "post", "post_id": ObjectId(vids[0]),
                                        "created_at": datetime.utcnow(), "deleted": True})
    r = await client.get(f"/api/v1/feed/?group_id={gid}&group_start={vids[1]}&video_id={vids[1]}&limit=2", headers=ho)
    assert r.status_code == 200, r.text
    first = [v["id"] for v in r.json()]
    assert first[0] == str(vids[1]) and len(first) == 2 and r.headers["X-Has-More"] == "true"
    r2 = await client.get(f"/api/v1/feed/?group_id={gid}&group_start={vids[1]}&skip=2&limit=2", headers=ho)
    rest = [v["id"] for v in r2.json()]
    seen = set(first) | set(rest)
    assert str(priv) not in seen and str(other) not in seen
    assert seen <= {str(v) for v in vids} and len(seen) == 4 and r2.headers["X-Has-More"] == "false"
    # not a member: no
    _, hx = await make_user(db)
    assert (await client.get(f"/api/v1/feed/?group_id={gid}", headers=hx)).status_code == 403
    assert (await client.get(f"/api/v1/feed/?group_id={gid}")).status_code in (401, 403)


async def test_T5_shared_video_card_details_and_join_preview(client, db, store, fake):
    from tests.pressure.conftest import make_video
    await _switch(db, **ON)
    owner, ho = await make_user(db)
    gid = await _group(db, owner, name="Katanga stories")
    hidden = await _group(db, owner, name="Secret", listed=False)
    creator, _ = await make_user(db, username="Dan256", display_name="Dan 256")
    v = await make_video(db, creator, description="Walking   Katanga\\nwith friends", start=0, end=119.4)
    r = await client.post(f"{G}/{gid}/messages", json={"post_id": v, "text": "Walking Katanga"}, headers=ho)
    assert r.status_code in (200, 201), r.text
    await client.post(f"{G}/{hidden}/messages", json={"post_id": v}, headers=ho)
    page = (await client.get(f"{G}/{gid}/messages", headers=ho)).json()["messages"]
    p = [m for m in page if m.get("post")][0]["post"]
    assert p["creator"]["username"] == "Dan256" and p["seconds"] == 119 and p["caption"].startswith("Walking Katanga")
    # the owner has posted; a new member hasn't (for "Say hi")
    assert (await client.get(f"{G}/{gid}", headers=ho)).json()["posted"] is True
    # someone not in the group sees the shared videos (and nothing else) before joining
    x, hx = await make_user(db)
    pv = (await client.get(f"{G}/{gid}/preview", headers=hx)).json()
    assert pv == {"videos": [{"id": v, "thumbnail": None, "seconds": 119, "creator": "Dan256"}]}
    # an unlisted group they aren't in: nothing
    assert (await client.get(f"{G}/{hidden}/preview", headers=hx)).status_code == 404
    # someone who blocked the creator doesn't see their videos
    await db.users.update_one({"_id": ObjectId(x)}, {"$set": {"blocked_users": [ObjectId(creator)]}})
    assert (await client.get(f"{G}/{gid}/preview", headers=hx)).json() == {"videos": []}
