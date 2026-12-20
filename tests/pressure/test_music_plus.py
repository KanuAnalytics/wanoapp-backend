"""Music: the part of the song that plays, and artist credit (switch music_plus).

Attacks written first: a start that is junk or past the song's end, a cut that
fails, a link to a look-alike site, a credit for an account that doesn't
exist, a non-admin crediting, an under-16 named as the artist."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from app.services import music_cut, songs, stitch_jobs
from tests.pressure.conftest import make_user

pytestmark = pytest.mark.asyncio
CDN = 'https://wano-africadev.lon1.cdn.digitaloceanspaces.com/wanoafrica-dospaces-key'
A = "/api/v1/admin"


async def track(db, sid='a', **extra):
    d = {'id': sid, 'title': 'Jollof', 'uri': f'{CDN}/songs/{sid}.m4a', 'thumbnail': f'{CDN}/songs/{sid}.webp',
         'duration': '3:00', 'duration_sec': 180, 'category': ['afrobeats'], 'is_active': True, **extra}
    await db.songs.insert_one(d)
    return d


# ---------------------------------------------------------------- the start point

@pytest.mark.parametrize('raw,want', [(None, 0.0), ('x', 0.0), (-3, 0.0), (float('nan'), 0.0), (0, 0.0),
                                      (45.04, 45.0), (45.6, 46.0), (5000, 900.0)])
async def test_MP1_start_is_cleaned(raw, want):
    assert music_cut.clean_start(raw) == want


async def test_MP2_same_song_same_start_same_file():
    a = music_cut.cut_key(f'{CDN}/songs/a.m4a', 45.0)
    assert a == music_cut.cut_key(f'{CDN}/songs/a.m4a', 45.0)
    assert a != music_cut.cut_key(f'{CDN}/songs/a.m4a', 46.0)
    assert a.startswith('music-cuts/') and a.endswith('.m4a')
    assert music_cut.cut_key('https://x/y.php', 3).endswith('.m4a')


async def test_MP3_ffmpeg_only_reads_https_and_copies_audio():
    args = music_cut.ffmpeg_args(f'{CDN}/songs/a.m4a', 45.0, '/tmp/o.m4a')
    assert args[args.index('-protocol_whitelist') + 1] == 'https,tls,tcp,file'
    assert args[args.index('-ss') + 1] == '45.0'
    assert args[args.index('-c') + 1] == 'copy'


async def test_MP4_no_start_means_no_cut(monkeypatch):
    called = []
    monkeypatch.setattr(music_cut, '_make', lambda *a: called.append(a))
    assert await music_cut.from_start(f'{CDN}/songs/a.m4a', 0) is None
    assert await music_cut.from_start(None, 30) is None
    assert called == []


async def test_MP5_a_failed_cut_never_fails_the_post(monkeypatch):
    def boom(*a):
        raise RuntimeError('ffmpeg died')
    monkeypatch.setattr(music_cut, '_make', boom)
    assert await music_cut.from_start(f'{CDN}/songs/a.m4a', 30) is None


async def test_MP6_editor_gets_the_cut_song(monkeypatch):
    job = {'_id': ObjectId(), 'clips': [{'url': 'u', 'start': 0}], 'audio_url': f'{CDN}/songs/a.m4a',
           'keep_original_sound': False, 'music_volume': 0.8, 'music_start': 45.0}
    assert stitch_jobs._build_lambda_payload(job)['audio']['uri'] == f'{CDN}/songs/a.m4a'
    assert stitch_jobs._build_lambda_payload(job, f'{CDN}/music-cuts/x.m4a')['audio']['uri'] == f'{CDN}/music-cuts/x.m4a'


async def test_MP7_job_runs_with_cut_and_saves_start(client, db, monkeypatch):
    from tests.pressure.test_replies_hashtags import _stitch_body
    await track(db)
    _, h = await make_user(db)
    monkeypatch.setattr(stitch_jobs, 'get_stream_video_status', lambda uid: {'readyToStream': False})
    r = await client.post('/api/v1/videos/stitch', headers=h,
                          json=_stitch_body(audio={'id': 'a', 'uri': f'{CDN}/songs/a.m4a', 'start': 45.04}))
    assert r.status_code == 202, r.text
    job = await db.pending_videos.find_one({'_id': ObjectId(r.json()['job_id'])})
    assert job['music_start'] == 45.0

    seen = {}
    monkeypatch.setattr(music_cut, 'from_start', AsyncMock(return_value=f'{CDN}/music-cuts/k.m4a'))
    monkeypatch.setattr(stitch_jobs, '_invoke_edit_video_lambda', lambda p: seen.update(p) or (_ for _ in ()).throw(RuntimeError('stop')))
    await stitch_jobs._run_job(job)
    music_cut.from_start.assert_awaited_once_with(f'{CDN}/songs/a.m4a', 45.0)
    assert seen['audio']['uri'] == f'{CDN}/music-cuts/k.m4a'


async def test_MP8_old_apps_without_start_are_unchanged(client, db, monkeypatch):
    from tests.pressure.test_replies_hashtags import _stitch_body
    await track(db)
    _, h = await make_user(db)
    monkeypatch.setattr(stitch_jobs, 'get_stream_video_status', lambda uid: {'readyToStream': False})
    r = await client.post('/api/v1/videos/stitch', headers=h, json=_stitch_body(audio={'id': 'a', 'uri': f'{CDN}/songs/a.m4a'}))
    job = await db.pending_videos.find_one({'_id': ObjectId(r.json()['job_id'])})
    assert job['music_start'] == 0.0


@pytest.mark.parametrize('start', [-1, 901, 'soon'])
async def test_MP9_bad_start_is_refused(client, db, start):
    from tests.pressure.test_replies_hashtags import _stitch_body
    await track(db)
    _, h = await make_user(db)
    r = await client.post('/api/v1/videos/stitch', headers=h,
                          json=_stitch_body(audio={'id': 'a', 'uri': f'{CDN}/songs/a.m4a', 'start': start}))
    assert r.status_code == 422


# ---------------------------------------------------------------- artist credit

async def test_MC1_credit_needs_an_admin(client, db):
    await track(db)
    _, uh = await make_user(db)
    url = f'{A}/music/songs/a/credit'
    assert (await client.put(url, json={})).status_code == 401
    assert (await client.put(url, headers=uh, json={})).status_code == 403


async def test_MC2_admin_credits_artist_and_app_sees_it(client, db):
    await track(db)
    await make_user(db, username='kofi_sings', display_name='Kofi')
    _, ah = await make_user(db, user_type='admin')
    r = await client.put(f'{A}/music/songs/a/credit', headers=ah, json={
        'artist': 'Kofi', 'artist_username': '@kofi_sings', 'hook_sec': 47.3,
        'artist_links': {'spotify': 'https://open.spotify.com/track/1', 'audiomack': '', 'boomplay': 'https://www.boomplay.com/songs/9'}})
    assert r.status_code == 200, r.text
    song = (await client.get('/api/v1/music/songs')).json()['songs'][0]
    assert song['artist'] == 'Kofi' and song['artist_username'] == 'kofi_sings' and song['hook_sec'] == 47.3
    assert song['artist_links'] == {'spotify': 'https://open.spotify.com/track/1', 'boomplay': 'https://www.boomplay.com/songs/9'}
    page = (await client.get('/api/v1/music/sounds/a/posts?authenticated=false')).json()
    assert page['sound']['artist_profile']['username'] == 'kofi_sings'
    assert await db.admin_log.find_one({'action': 'music_credit'})


@pytest.mark.parametrize('links', [{'spotify': 'http://open.spotify.com/x'}, {'spotify': 'https://open.spotify.com.evil.io/x'},
                                   {'youtube': 'https://user:pw@youtube.com/x'}, {'tiktok': 'https://tiktok.com/x'},
                                   {'apple_music': 'javascript:alert(1)'}])
async def test_MC3_only_real_streaming_links(client, db, links):
    await track(db)
    _, ah = await make_user(db, user_type='admin')
    r = await client.put(f'{A}/music/songs/a/credit', headers=ah, json={'artist_links': links})
    assert r.status_code == 400


async def test_MC4_unknown_account_chorus_past_end_and_missing_song(client, db):
    await track(db)
    _, ah = await make_user(db, user_type='admin')
    assert (await client.put(f'{A}/music/songs/a/credit', headers=ah, json={'artist_username': 'nobody'})).status_code == 400
    assert (await client.put(f'{A}/music/songs/a/credit', headers=ah, json={'hook_sec': 200})).status_code == 400
    assert (await client.put(f'{A}/music/songs/zz/credit', headers=ah, json={})).status_code == 404
    assert (await client.put(f'{A}/music/songs/a/credit', headers=ah, json={'surprise': 1})).status_code == 422


async def test_MC5_under_16_artist_profile_never_shown(client, db):
    await track(db, artist_username='young_one')
    await make_user(db, username='young_one', date_of_birth=datetime(datetime.utcnow().year - 14, 1, 1))
    page = (await client.get('/api/v1/music/sounds/a/posts?authenticated=false')).json()
    assert page['sound']['artist_profile'] is None


async def test_MC6_stored_junk_never_reaches_the_app(client, db):
    await track(db, artist_links={'spotify': 'http://open.spotify.com/x', 'boomplay': 'https://boomplay.com/ok', 'evil': 'https://x'},
                hook_sec=999)
    song = (await client.get('/api/v1/music/songs')).json()['songs'][0]
    assert song['artist_links'] == {'boomplay': 'https://boomplay.com/ok'}
    assert song['hook_sec'] is None


async def test_MC7_post_keeps_artist_account(db):
    a = await track(db, artist='Kofi', artist_username='kofi_sings')
    assert songs.post_sound(a)['artist_username'] == 'kofi_sings'


async def test_MC8_switch_is_known_and_starts_off(client):
    feats = (await client.get('/api/v1/config/features')).json()
    assert feats.get('music_plus') is False
