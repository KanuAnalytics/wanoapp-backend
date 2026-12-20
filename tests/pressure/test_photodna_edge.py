"""PhotoDNA with Edge Hashes (Dec 2026): the server makes the hash with
Microsoft's library and sends only the hash to MatchHash; answers in any of
the shapes Microsoft uses are read, anything else fails closed; the Admin
check reports key, library and the test hash. Microsoft's library itself is
never loaded in these tests (a stand-in makes the hashes)."""

import io

import pytest
from PIL import Image

from app.services import abuse_hash as ah
from tests.pressure.conftest import make_user

pytestmark = pytest.mark.asyncio


class _Opt(int):
    def __or__(self, o):
        return _Opt(int(self) | int(o))


class _E:
    class PhotoDnaOptions:
        Rgb, Rgba, HashFormatEdgeV2Base64 = _Opt(0), _Opt(0x100), _Opt(0x90)

    class HashSize:
        class EdgeV2Base64:
            value = 1232


class _Gen:
    def __init__(self):
        self.calls = []

    def PhotoDnaEdgeHash(self, pixels, out, w, h, stride, opts):
        self.calls.append((len(pixels), w, h, int(opts)))
        out.value = b"HASH" + str(w).encode()
        return 0


def _jpeg(w=40, h=30, mode="RGB"):
    b = io.BytesIO()
    Image.new(mode, (w, h), (10, 20, 30) if mode == "RGB" else (10, 20, 30, 255)).save(b, "PNG" if mode == "RGBA" else "JPEG")
    return b.getvalue()


@pytest.fixture
def gen(monkeypatch):
    g = _Gen()
    monkeypatch.setattr(ah, "_generator", lambda: (g, _E))
    return g


async def test_PD1_hash_made_on_server_from_pixels(gen):
    assert ah.edge_hash(_jpeg(40, 30)) == "HASH40"
    n, w, h, opts = gen.calls[0]
    assert (n, w, h) == (40 * 30 * 3, 40, 30) and opts == 0x90
    ah.edge_hash(_jpeg(8, 8, "RGBA"))
    assert gen.calls[1][0] == 8 * 8 * 4 and gen.calls[1][3] == 0x190
    assert ah.edge_hash(b"not a picture") is None


async def test_PD2_only_the_hash_is_sent(gen, monkeypatch):
    monkeypatch.setenv("PHOTODNA_KEY", "k")
    sent = []

    async def send(hashes):
        sent.append(hashes)
        return 200, [{"IsMatch": False, "Status": {"Code": 3000}}]
    monkeypatch.setattr(ah, "_send", send)
    data = _jpeg()
    assert await ah._match(data) is False
    assert sent == [["HASH40"]]
    assert ah.ENDPOINT.endswith("/photodna/v1.0/MatchHash")


async def test_PD3_answers_read_and_unknown_fails_closed(gen, monkeypatch):
    monkeypatch.setenv("PHOTODNA_KEY", "k")
    cases = [([{"IsMatch": True}], True), ({"IsMatch": False}, False),
             ({"MatchResults": [{"IsMatch": False}, {"IsMatch": True}]}, True),
             ({"Status": {"Code": 3000}}, None), ([], None), ("x", None), (None, None),
             ([{"IsMatch": "yes"}], None),
             # the live answer's shape (Admin check, 19 Dec)
             ({"MatchResults": [{"IsMatch": False, "Status": {"Code": 3000, "Description": "OK"}}], "TrackingId": "t"}, False),
             ({"MatchResults": [{"IsMatch": True, "Status": {"Code": 3000}}]}, True),
             # an error for that hash: refused, never "not a match"
             ({"MatchResults": [{"IsMatch": False, "Status": {"Code": 3208, "Description": "Invalid hash"}}]}, None),
             ([{"IsMatch": False, "Status": "bad"}], None)]
    for body, want in cases:
        async def send(hashes, body=body):
            return 200, body
        monkeypatch.setattr(ah, "_send", send)
        assert await ah._match(_jpeg()) is want, body

    async def bad(hashes):
        return 401, {"message": "Access denied"}
    monkeypatch.setattr(ah, "_send", bad)
    assert await ah._match(_jpeg()) is None


async def test_PD4_no_library_means_not_ready_and_staff_only(monkeypatch):
    monkeypatch.setenv("PHOTODNA_KEY", "k")
    monkeypatch.setattr(ah, "_generator", lambda: None)
    ah._state["on"] = True
    try:
        assert ah.ready() is False and ah.edge_hash(_jpeg()) is None
        assert await ah._match(_jpeg()) is None
    finally:
        ah._state["on"] = False


async def test_PD5_admin_check(client, db, gen, monkeypatch):
    _, ah_hdr = await make_user(db, user_type="admin")
    _, uh = await make_user(db)
    assert (await client.get("/api/v1/admin/photodna/check", headers=uh)).status_code == 403
    monkeypatch.setenv("PHOTODNA_KEY", "SECRET-KEY-123")
    seen = []

    async def send(hashes):
        seen.append(hashes)
        return 200, [{"IsMatch": True, "MatchDetails": {"MatchFlags": [{"Source": "Test"}]}}]
    monkeypatch.setattr(ah, "_send", send)
    r = (await client.get("/api/v1/admin/photodna/check", headers=ah_hdr)).json()
    assert r["key_set"] and r["library"] and r["hash_made"] and r["test_hash_matched"] is True
    assert seen == [[ah.TEST_HASH]] and "SECRET-KEY-123" not in str(r)
