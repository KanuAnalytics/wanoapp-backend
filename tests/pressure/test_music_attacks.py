"""Pressure test of music (switch music_plus): what attackers, abusive users
and bad days would do, written before the fixes.

V  voice notes and private files as music     S  filling storage
P  previews: who can make them, how many       C  credit: impersonation, minors, renames
U  use counts: hidden posts, outages           R  the song's part: odd input, failures"""

from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from app.core.config import settings
from app.services import music_cut, stitch_jobs
from app.services.stitch_jobs import StitchValidationError, validate_audio_uri
from tests.pressure.conftest import make_user, make_video

pytestmark = pytest.mark.asyncio
A = "/api/v1/admin"


def cdn(path: str) -> str:
    return f"{settings.DO_SPACES_CDN_URL.rstrip('/')}/{settings.DO_SPACES_BUCKET_NAME}/{path}"


async def track(db, sid='a', **extra):
    d = {'id': sid, 'title': 'Jollof', 'uri': cdn(f'songs/imports/{sid}.m4a'), 'duration': '3:00',
         'duration_sec': 180, 'category': ['afrobeats'], 'is_active': True, **extra}
    await db.songs.insert_one(d)
    return d


async def _on(db, **more):
    await db.config.update_one({}, {"$set": {"features.music_plus": True, **{f"features.{k}": v for k, v in more.items()}}},
                               upsert=True)


# ---------------------------------------------------------------- V: private files as music

@pytest.mark.parametrize('path', ['chat-voice/u1/abc.m4a', 'group-voice/g1/abc.m4a', 'quick-voice/x.m4a',
                                  'chat-media/x.jpg', 'abuse-evidence/x.bin', 'tv/film/master.m3u8',
                                  'status/x.mp4', 'music-cuts/x.m4a', 'songs/../chat-voice/x.m4a',
                                  'songs/%2e%2e/chat-voice/x.m4a', 'flyers/x.mp3'])
async def test_V1_private_storage_is_not_music(db, path):
    with pytest.raises(StitchValidationError):
        await validate_audio_uri(db, cdn(path))


@pytest.mark.parametrize('path', ['songs/imports/abc.m4a', 'audio/old.mp3', 'music/x.m4a'])
async def test_V2_music_folders_still_work(db, path):
    await validate_audio_uri(db, cdn(path))


async def test_V3_a_voice_note_cannot_be_posted_as_a_sound(client, db, monkeypatch):
    from tests.pressure.test_replies_hashtags import _stitch_body
    _, h = await make_user(db)
    monkeypatch.setattr(stitch_jobs, 'get_stream_video_status', lambda uid: {'readyToStream': False})
    r = await client.post('/api/v1/videos/stitch', headers=h,
                          json=_stitch_body(audio={'uri': cdn('chat-voice/victim/note.m4a'), 'start': 3}))
    assert r.status_code == 400
    assert await db.pending_videos.count_documents({}) == 0


# ---------------------------------------------------------------- S: storage

async def test_S1_starts_share_whole_second_cuts():
    keys = {music_cut.cut_key(cdn('songs/a.m4a'), music_cut.clean_start(45 + i / 10)) for i in range(5)}
    assert len(keys) == 1          # 45.0 … 45.4 are all 45 s
    many = {music_cut.cut_key(cdn('songs/a.m4a'), music_cut.clean_start(x / 7)) for x in range(100000)}
    assert len(many) <= music_cut.MAX_START + 1


async def test_S2_cut_is_short_and_audio_only():
    args = music_cut.ffmpeg_args(cdn('songs/a.m4a'), 30.0, '/tmp/o.m4a')
    assert args[args.index('-t') + 1] == '180'
    assert args[args.index('-map') + 1] == '0:a:0'


# ---------------------------------------------------------------- P: previews

async def test_P1_preview_needs_switch_and_sign_in(client, db):
    await track(db)
    _, h = await make_user(db)
    assert (await client.get('/api/v1/music/songs/a/preview')).status_code == 401
    assert (await client.get('/api/v1/music/songs/a/preview', headers=h)).status_code == 404


async def test_P2_preview_from_chorus_or_start_only(client, db, monkeypatch):
    await _on(db)
    await track(db, hook_sec=47.5)
    _, h = await make_user(db)
    made = []
    monkeypatch.setattr(music_cut, 'preview', AsyncMock(side_effect=lambda uri, s: made.append(s) or cdn('music-previews/k.m4a')))
    r = await client.get('/api/v1/music/songs/a/preview', headers=h)
    assert r.status_code == 200 and r.json()['start'] == 47.5 and r.json()['url'].endswith('k.m4a')
    assert (await client.get('/api/v1/music/songs/a/preview?part=start', headers=h)).json()['start'] == 0.0
    assert (await client.get('/api/v1/music/songs/a/preview?part=99', headers=h)).status_code == 422
    assert made == [47.5, 0.0]


async def test_P3_retired_or_unknown_song_has_no_preview(client, db):
    await _on(db)
    await track(db, is_active=False)
    _, h = await make_user(db)
    assert (await client.get('/api/v1/music/songs/a/preview', headers=h)).status_code == 404
    assert (await client.get('/api/v1/music/songs/nope/preview', headers=h)).status_code == 404
    assert (await client.get('/api/v1/music/songs/' + 'x' * 70 + '/preview', headers=h)).status_code == 400


async def test_P4_failed_preview_tells_the_app_to_play_the_song(client, db, monkeypatch):
    await _on(db)
    await track(db)
    _, h = await make_user(db)
    monkeypatch.setattr(music_cut, '_make_preview', lambda *a: (_ for _ in ()).throw(RuntimeError('ffmpeg')))
    r = await client.get('/api/v1/music/songs/a/preview', headers=h)
    assert r.status_code == 503


async def test_P5_preview_is_small_and_https_only():
    args = music_cut.preview_args(cdn('songs/a.m4a'), 47.0, '/tmp/p.m4a')
    assert args[args.index('-protocol_whitelist') + 1] == 'https,tls,tcp,file'
    assert args[args.index('-b:a') + 1] == '64k' and args[args.index('-t') + 1] == '15'
    assert music_cut.preview_key('u', 47.0) != music_cut.cut_key('u', 47.0)


# ---------------------------------------------------------------- C: credit

async def test_C1_under_16_cannot_be_credited(client, db):
    await track(db)
    await make_user(db, username='kid', date_of_birth=datetime(datetime.utcnow().year - 13, 6, 1))
    _, ah = await make_user(db, user_type='admin')
    r = await client.put(f'{A}/music/songs/a/credit', headers=ah, json={'artist_username': 'kid'})
    assert r.status_code == 400 and 'under 16' in r.json()['detail']


async def test_C2_credit_survives_a_username_change(client, db):
    await track(db)
    uid, _ = await make_user(db, username='kofi_sings')
    _, ah = await make_user(db, user_type='admin')
    assert (await client.put(f'{A}/music/songs/a/credit', headers=ah, json={'artist_username': 'kofi_sings'})).status_code == 200
    await db.users.update_one({'_id': ObjectId(str(uid))}, {'$set': {'username': 'kofi_official'}})
    # someone grabs the old name: they must not inherit the credit
    await make_user(db, username='kofi_sings', display_name='Impostor')
    page = (await client.get('/api/v1/music/sounds/a/posts?authenticated=false')).json()
    assert page['sound']['artist_profile']['username'] == 'kofi_official'
    assert page['sound']['artist_username'] == 'kofi_official'


async def test_C3_banned_artist_disappears_from_the_song(client, db):
    await track(db)
    uid, _ = await make_user(db, username='kofi_sings')
    _, ah = await make_user(db, user_type='admin')
    await client.put(f'{A}/music/songs/a/credit', headers=ah, json={'artist_username': 'kofi_sings'})
    await db.users.update_one({'_id': ObjectId(str(uid))}, {'$set': {'is_active': False}})
    page = (await client.get('/api/v1/music/sounds/a/posts?authenticated=false')).json()
    assert page['sound']['artist_profile'] is None


async def test_C4_credit_never_leaks_the_account_id_to_admin_ui_or_app(client, db):
    await track(db)
    await make_user(db, username='kofi_sings')
    _, ah = await make_user(db, user_type='admin')
    out = (await client.put(f'{A}/music/songs/a/credit', headers=ah, json={'artist_username': 'kofi_sings'})).json()
    assert 'artist_user_id' not in out
    song = (await client.get('/api/v1/music/songs')).json()['songs'][0]
    assert 'artist_user_id' not in song


# ---------------------------------------------------------------- U: use counts

async def test_U1_counts_only_visible_posts(client, db):
    from app.api.v1 import music
    music._uses_cache.update(at=None, data={})
    await track(db)
    u, _ = await make_user(db)
    gone, _ = await make_user(db, is_active=False)
    for _ in range(3):
        await make_video(db, u, sound={'id': 'a', 'title': 'J', 'uri': 'x'})
    await make_video(db, u, sound={'id': 'a', 'title': 'J', 'uri': 'x'}, moderation={'state': 'removed'})
    data = (await client.get('/api/v1/music/songs')).json()
    assert data['uses'].get('a') == 3


async def test_U2_count_outage_never_breaks_the_list(client, db, monkeypatch):
    from app.api.v1 import music
    music._uses_cache.update(at=None, data={'a': 9})
    await track(db)

    class Boom:
        def aggregate(self, *a, **k):
            raise RuntimeError('db slow')
    real = music.get_database

    def fake():
        d = real()
        class W:
            def __getattr__(self, n):
                return Boom() if n == 'videos' else getattr(d, n)
        return W()
    monkeypatch.setattr(music, 'get_database', fake)
    r = await client.get('/api/v1/music/songs')
    assert r.status_code == 200 and r.json()['uses'] == {'a': 9}


async def test_U3_counts_dont_change_the_catalog_version(client, db):
    from app.api.v1 import music
    await track(db)
    music._uses_cache.update(at=None, data={})
    v1 = (await client.get('/api/v1/music/songs')).json()['catalog_version']
    music._uses_cache.update(at=None, data={'a': 50})
    v2 = (await client.get('/api/v1/music/songs')).json()['catalog_version']
    assert v1 == v2
