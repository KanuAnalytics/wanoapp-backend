"""A song the server can't find must not cost a creator their post.

Only a song the catalog says was taken down (is_active False) is refused.
Unknown ids (old app caches) and database hiccups post without the song, as
before the 23 Nov sounds hardening.
"""
import pytest
from bson import ObjectId

from app.services import songs
from tests.pressure.conftest import make_user, make_video
from tests.pressure.test_replies_hashtags import _stitch_body, stream_not_ready  # noqa: F401
from tests.pressure.test_sounds_hardening import CDN, track

pytestmark = pytest.mark.asyncio


def _photo(sound_id):
    return {'media_type': 'photo', 'images': [f'{CDN}/photos/test.webp'], 'sound_id': sound_id,
            'title': 'Photo', 'description': ''}


async def test_photo_with_unknown_song_id_posts_without_song(client, db):
    await track(db, 'a')
    _, h = await make_user(db)
    r = await client.post('/api/v1/videos/post', headers=h, json=_photo('gone-from-cache'))
    assert r.status_code == 201, r.text
    post = await db.videos.find_one({'_id': ObjectId(r.json()['video_id'])})
    assert not post.get('sound')


async def test_photo_posts_when_song_lookup_hits_a_database_error(client, db, monkeypatch):
    await track(db, 'a')
    _, h = await make_user(db)

    async def boom(_):
        raise RuntimeError('database hiccup')
    monkeypatch.setattr(songs, 'find_song', boom)
    r = await client.post('/api/v1/videos/post', headers=h, json=_photo('a'))
    assert r.status_code == 201, r.text


async def test_photo_with_retired_song_is_still_refused(client, db):
    await track(db, 'a', is_active=False)
    _, h = await make_user(db)
    r = await client.post('/api/v1/videos/post', headers=h, json=_photo('a'))
    assert r.status_code == 400
    assert await db.videos.count_documents({}) == 0


async def test_video_with_unknown_song_id_keeps_allowed_audio(client, db, stream_not_ready):
    a = await track(db, 'a')
    _, h = await make_user(db)
    r = await client.post('/api/v1/videos/stitch', headers=h,
                          json=_stitch_body(audio={'id': 'old-id-from-cache', 'uri': a['uri']}))
    assert r.status_code == 202, r.text
    job = await db.pending_videos.find_one({'_id': ObjectId(r.json()['job_id'])})
    assert job['audio_url'] == a['uri']


async def test_is_retired_never_raises(monkeypatch):
    class Broken:
        class songs:
            @staticmethod
            async def find_one(*a, **k):
                raise RuntimeError('down')
    monkeypatch.setattr(songs, 'get_database', lambda: Broken)
    assert await songs.is_retired('a') is False


async def test_creator_self_delete_is_not_in_admin_log(client, db):
    owner, h = await make_user(db)
    vid = await make_video(db, owner)
    assert (await client.delete(f'/api/v1/videos/{vid}', headers=h)).status_code == 204
    assert (await db.videos.find_one({'_id': ObjectId(vid)}))['deletion']['source'] == 'creator'
    assert await db.admin_log.count_documents({'action': 'phone_post_delete'}) == 0
