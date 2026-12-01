"""recombee_eu_only: the EU database is the only one, so the old US one can be
deleted. Nothing goes to the US database any more, reads and writes alike."""

import pytest
from recombee_api_client.api_requests import AddDetailView, Batch, MergeUsers, RecommendItemsToUser, SetViewPortion

from tests.pressure.test_recombee_eu import Fake, _settle, _switch, two  # noqa: F401

pytestmark = pytest.mark.asyncio


async def test_EO1_eu_only_sends_nothing_to_us(db, two):
    rs, us, eu = two
    await _switch(db, recombee_eu=True, recombee_eu_only=True)
    assert (await rs.recombee_send(RecommendItemsToUser("u1", 5)))["from"] == "eu"
    await rs.recombee_send(AddDetailView("u1", "v1"))
    await rs.recombee_send(Batch([SetViewPortion("u1", "v1", 0.5)]))
    await _settle()
    assert us.sent == []
    assert len(eu.sent) == 3
    h = rs.stats()
    assert h["answering"] == "eu-west" and h["copying_to"] is None and h["eu_only"] is True


async def test_EO2_eu_only_a_failed_read_is_not_asked_of_us(db, two):
    rs, us, eu = two
    eu.fail = True
    await _switch(db, recombee_eu=True, recombee_eu_only=True)
    with pytest.raises(RuntimeError):
        await rs.recombee_send(RecommendItemsToUser("u1", 5))
    assert us.sent == []


async def test_EO3_eu_only_needs_recombee_eu(db, two):
    """On its own (EU not answering) it changes nothing: US answers, EU gets copies."""
    rs, us, eu = two
    await _switch(db, recombee_eu_only=True)
    assert (await rs.recombee_send(RecommendItemsToUser("u1", 5)))["from"] == "us"
    await rs.recombee_send(AddDetailView("u1", "v1"))
    await _settle()
    assert [type(r).__name__ for r in eu.sent] == ["AddDetailView"]
    assert rs.stats()["eu_only"] is False


async def test_EO4_turning_it_off_copies_to_us_again(db, two):
    rs, us, eu = two
    await _switch(db, recombee_eu=True, recombee_eu_only=True)
    await rs.recombee_send(AddDetailView("u1", "v1"))
    await _switch(db, recombee_eu=True)
    await rs.recombee_send(AddDetailView("u1", "v2"))
    await _settle()
    assert [r.item_id for r in us.sent] == ["v2"]
    assert rs.stats()["copying_to"] == "us-west"


async def test_EO5_cleanup_leaves_the_us_database_alone(db, two):
    from app.services import recombee_cleanup
    rs, us, eu = two
    await _switch(db, recombee_eu=True, recombee_eu_only=True)
    await rs.refresh_switch()
    assert [name for name, _ in recombee_cleanup._databases()] == ["eu"]
    await _switch(db, recombee_eu=True)
    await rs.refresh_switch()
    assert [name for name, _ in recombee_cleanup._databases()] == ["us", "eu"]


class NotFound(Exception):
    status_code = 404


async def test_EO6_merging_a_device_that_never_watched_is_not_a_failure(db, two, monkeypatch):
    rs, us, eu = two
    await _switch(db, recombee_eu=True, recombee_eu_only=True)

    def send(request):
        raise NotFound('User "anon-x" does not exist!')
    monkeypatch.setattr(eu, "send", send)
    assert await rs.recombee_send(MergeUsers("u1", "anon-x")) is None
    calls = rs.stats()["calls"]
    assert calls["MergeUsers:nothing_to_merge"]["ok"] == 1 and "MergeUsers" not in calls
    assert rs.stats()["last_errors"] == [] or all(e["kind"] != "MergeUsers" for e in rs.stats()["last_errors"])


async def test_EO7_other_404s_still_fail(db, two, monkeypatch):
    rs, us, eu = two
    await _switch(db, recombee_eu=True, recombee_eu_only=True)

    def send(request):
        raise NotFound("Item does not exist")
    monkeypatch.setattr(eu, "send", send)
    with pytest.raises(NotFound):
        await rs.recombee_send(AddDetailView("u1", "gone"))
