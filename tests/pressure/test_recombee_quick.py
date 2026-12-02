"""recombee_quick: For You waits at most 2 s for Recombee (not 5), and a slow
next page isn't asked twice. With the switch off nothing changes."""

import pytest
from recombee_api_client.exceptions import ApiTimeoutException

from app.services import for_you, recombee_service
from tests.pressure.test_recombee_eu import _switch

pytestmark = pytest.mark.asyncio


@pytest.fixture
def sent(monkeypatch):
    calls = []

    async def fake_send(req):
        calls.append(req)
        fail = getattr(req, "_fail", None)
        if fail is ApiTimeoutException:
            raise ApiTimeoutException(req)
        if fail:
            raise fail
        return {"recomms": [{"id": "6b0f12f07529bcced7603c2a"}], "recommId": "r-new"}

    monkeypatch.setattr(for_you, "recombee_send", fake_send)
    return calls


async def test_RQ1_switch_off_waits_5s_as_before(db, sent):
    await _switch(db)
    ids, rid = await for_you._personal("u1", "for-you", 10, None, [])
    assert sent[0].timeout == 5000 and rid == "r-new"
    assert recombee_service.stats()["quick"] is False


async def test_RQ2_switch_on_waits_2s(db, sent):
    await _switch(db, recombee_quick=True)
    await for_you._personal("u1", "for-you", 10, None, [])
    assert sent[0].timeout == 2000
    await for_you._personal("u1", "for-you", 10, "old-chain", [])
    assert sent[1].timeout == 2000                       # the next page too
    assert recombee_service.stats()["quick"] is True


def _slow_chain(monkeypatch, sent, exc):
    real = for_you.RecommendNextItems

    def chain(rid, count):
        r = real(rid, count)
        r._fail = exc
        return r
    monkeypatch.setattr(for_you, "RecommendNextItems", chain)


async def test_RQ3_slow_next_page_is_not_asked_twice(db, sent, monkeypatch):
    await _switch(db, recombee_quick=True)
    _slow_chain(monkeypatch, sent, ApiTimeoutException)
    ids, rid = await for_you._personal("u1", "for-you", 10, "chain-1", [])
    assert (ids, rid) == ([], None) and len(sent) == 1   # Wano's own picks fill the page


async def test_RQ4_switch_off_slow_next_page_still_starts_fresh(db, sent, monkeypatch):
    await _switch(db)
    _slow_chain(monkeypatch, sent, ApiTimeoutException)
    ids, rid = await for_you._personal("u1", "for-you", 10, "chain-1", [])
    assert rid == "r-new" and len(sent) == 2             # exactly today's behaviour


async def test_RQ5_a_forgotten_chain_still_starts_fresh_with_switch_on(db, sent, monkeypatch):
    """Only slowness skips the retry: an old chain id (region move, >30 min) still gets fresh picks."""
    await _switch(db, recombee_quick=True)
    _slow_chain(monkeypatch, sent, RuntimeError("404 recommId not found"))
    ids, rid = await for_you._personal("u1", "for-you", 10, "chain-old", [])
    assert rid == "r-new" and len(sent) == 2


async def test_RQ6_a_slow_fresh_request_falls_back_cleanly(db, monkeypatch):
    await _switch(db, recombee_quick=True)

    async def slow(req):
        raise ApiTimeoutException(req)
    monkeypatch.setattr(for_you, "recombee_send", slow)
    assert await for_you._personal("u1", "for-you", 10, None, []) == ([], None)
