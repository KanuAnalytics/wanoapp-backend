"""Known child-abuse pictures (Dec 2026, for chat photos and clips).

Every picture sent in a chat is checked against Microsoft PhotoDNA's lists of
known child sexual abuse material before anyone sees it. A match is refused,
the account is locked from sending media, the picture is kept privately (not
public) as evidence for the report Wano must make, and Wano's owners are told
in Admin.

How (Microsoft's rules since 2025): our server makes a PhotoDNA Edge Hash of
the picture with Microsoft's library (app/vendor/photodna) and sends only that
hash to the MatchHash service; the picture itself never leaves Wano.

Ready only when all are true: the server has PHOTODNA_KEY, Microsoft's library
loads, and the "abuse_hash" switch is on. Until then chat_media lets only
Wano's staff send photos and clips.
"""

import asyncio
import io
import logging
import os
import secrets
import sys
import threading
from datetime import datetime
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)

SWITCH = "abuse_hash"
ENDPOINT = os.environ.get("PHOTODNA_ENDPOINT", "https://api.microsoftmoderator.com/photodna/v1.0/MatchHash")
EVIDENCE_FOLDER = "abuse-evidence"
_VENDOR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor", "photodna")
LIB_DIR = os.environ.get("PHOTODNA_EDGEHASHGENERATOR") or os.path.join(_VENDOR, "clientlibrary")
# Microsoft's published test hash (from the PhotoDNA welcome email): the
# service answers it with a match to the source "Test". Used by the Admin check.
TEST_HASH = (
    "UEROQQABAgAIT58oAAAAAAAAAADgAAAA4AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAw4AAAAAAAAAAAAAxv8F/3Gc/1j2zEqsPFD/JND/VcwjHf8jT8wGs88EjrgcfYYRDP8HSYUrtrj/OLwhVoYjOz6ty/9m8f//MsaXsjnFI/+SK+JEB/8DTtQiGrJXOvEMXNEdI6go/wg/X1arzlw6cPAOYP8B/54D8iYAhCc4jvJiRnEeJ4YjLKoWuJZ0///UlGlfY+6Hwf8IiEUL7rQR2ZO5KmH2XP+GywqczXp+LhT0zyz/Y+2+UUo+761nf7X1xdAo0eD6+U3k9n3LD3Hzw/zxDOt+JFAz/vNhlSz3Ru8Bv8w2zgo6/+4ifLHipIWjk82qg4z48qv+68vrUzyWM/ufh40q+sb1vCPSy5ZYYvshtwG/+S9ZCRTmC5sl/f7zCoxb6hbVAaDgS01ASP8+gnbV4PpYAyXnX7b9iv6HKNwD5zGQ+irlGHX2evgHNW/6/ufmIEfWYmCTSP832BMO/Z1vnCPs0psZHft7LxZb7njklCrqO+Yi9tEFJPyT+v7aT+XrdJQVUvu1ILOD9vQarQvxuWlNaPtLpfPD+ApA+ErxzNdvae8LW2Ak9qLMU+nbrVCt+fNziGN540wXtjXahAZJxKBlFYDX+s+4pIvnuzrrSe+RHVxj7APBDK776bhXH+cisbj2+BOw2ZfDD1o8wfRHHXih/2MOyYraBNfgGfl9osJy+67EtejZnvbwMP+EAkW27bpWddLpS1uWmfed0V3e+ynR/C/pUsrAlPEGcs2v8mDBsiTkGku1PP3+zMyJ8qgRFrHrp/DJRPwzDF7T+uDoz7Tn8ftiTfpkFfwmva6Rd/r/QWWMCPowEcR27NruceT2wl4fzPJhgZ9M4iLEoOL102+jDfm0712f6eTEFA7p2sPEIv3JUxm78i1TR9vO5BRjiv+B2mkTxbfB9xnngvKSCP+qBqpa6IDzP57+Oj3s6//WI6Cb9FAHvvT8b4eMW/XJ0BCX7Ax+ZE7jZgjywuwJOrqs9oH6nJv1uBnkxvsbOtYH+gr8nkzwFf8Odvsbj6zy984VzLnq4iyhHP1OeUll8F6mWxbsY9MVUOuZIYug0eyR1pqG5dsbqN1KDpdx7x2ac/H0MeBDavJpSoM18SkWB7TlFWm+Sutwf1+C5Y4cQarleEWGqf8qzqxS7uRNKn73GWHi1P5zfvT4"
)
_state = {"on": False}
_gen: dict = {"tried": False, "g": None, "error": None}
_gen_lock = threading.Lock()


def _key() -> str:
    return os.environ.get("PHOTODNA_KEY", "").strip()


def _generator():
    """Microsoft's Edge Hash generator, loaded once; None when the library isn't on this server."""
    with _gen_lock:
        if not _gen["tried"]:
            _gen["tried"] = True
            try:
                py = os.path.join(_VENDOR, "python")
                if py not in sys.path:
                    sys.path.append(py)
                from PhotoDna import EdgeHashGenerator  # noqa: E402  (Microsoft's wrapper)
                g = EdgeHashGenerator.PhotoDnaEdgeHashGenerator(LIB_DIR, 4)
                err = g.GetErrorNumber()
                if err:
                    raise RuntimeError(f"{err} {g.GetErrorString(err)}")
                _gen["g"] = (g, EdgeHashGenerator)
            except Exception as e:
                _gen["error"] = f"{type(e).__name__}: {e}"[:300]
                logger.error("abuse_hash: PhotoDNA library not available (%s)", _gen["error"])
        return _gen["g"]


def library_ok() -> bool:
    return _generator() is not None


def edge_hash(data: bytes) -> Optional[str]:
    """PhotoDNA Edge Hash (base64) of a picture, or None when it can't be made."""
    lib = _generator()
    if lib is None:
        return None
    g, E = lib
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        img.load()
        if img.mode == "RGBA":
            opts = E.PhotoDnaOptions.Rgba
        else:
            img, opts = (img if img.mode == "RGB" else img.convert("RGB")), E.PhotoDnaOptions.Rgb
        import ctypes
        out = ctypes.create_string_buffer(b"", size=E.HashSize.EdgeV2Base64.value)
        res = g.PhotoDnaEdgeHash(img.tobytes(), out, img.size[0], img.size[1], 0,
                                 opts | E.PhotoDnaOptions.HashFormatEdgeV2Base64)
        value = out.value.decode("ascii") if res >= 0 else ""
        return value or None
    except Exception:
        logger.exception("abuse_hash: couldn't make the hash")
        return None


def ready() -> bool:
    """The key is set, the library loads, and the switch was on at the last check."""
    return bool(_key()) and _state["on"] and library_ok()


async def refresh(db) -> bool:
    from app.services import creator_push
    _state["on"] = await creator_push.on(db, SWITCH)
    return ready()


def _is_match(body: Any) -> Optional[bool]:
    """Read MatchHash's answer for one hash: True, False, or None when it isn't understood."""
    if isinstance(body, list):
        items = body
    elif isinstance(body, dict):
        if isinstance(body.get("IsMatch"), bool):
            return body["IsMatch"]
        items = next((v for k, v in body.items() if isinstance(v, list) and k.lower() in
                      ("matchresults", "results", "items", "hashes", "value")), None)
        if items is None:
            return None
    else:
        return None
    rows = [i for i in items if isinstance(i, dict)]
    seen = [i.get("IsMatch") for i in rows]
    if not seen or not all(isinstance(x, bool) for x in seen):
        return None
    # Each answer carries Status (3000 = OK). Any other status means that hash
    # wasn't really checked: not understood, so the photo is refused (fail closed).
    for i in rows:
        code = (i.get("Status") or {}).get("Code") if isinstance(i.get("Status"), dict) else None
        if i.get("Status") is not None and code != 3000:
            return None
    return any(seen)


async def _send(hashes: list) -> tuple:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(ENDPOINT, headers={"Ocp-Apim-Subscription-Key": _key(), "Content-Type": "application/json"},
                         json=[{"DataRepresentation": "PreHashV2", "Value": h} for h in hashes])
    try:
        body = r.json()
    except Exception:
        body = None
    return r.status_code, body


async def _match(data: bytes) -> Optional[bool]:
    """True = known abuse picture, False = not, None = couldn't check (no key, no hash, no answer)."""
    if not _key():
        return None
    h = await asyncio.to_thread(edge_hash, data)
    if not h:
        return None
    try:
        status, body = await _send([h])
    except Exception:
        logger.exception("abuse_hash: service unreachable")
        return None
    if status != 200:
        logger.error("abuse_hash: service answered %s", status)
        return None
    hit = _is_match(body)
    if hit is None:
        logger.error("abuse_hash: answer not understood (%s)", type(body).__name__)
    return hit


async def self_test() -> dict:
    """For Admin: is the key set, does the library load and hash, and does Microsoft's test hash match?"""
    out: dict = {"key_set": bool(_key()), "switch_on": _state["on"], "endpoint": ENDPOINT}
    out["library"] = library_ok()
    if not out["library"]:
        out["library_error"] = _gen["error"]
    else:
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (120, 80, 40)).save(buf, "JPEG")
        out["hash_made"] = bool(await asyncio.to_thread(edge_hash, buf.getvalue()))
    if out["key_set"]:
        try:
            status, body = await _send([TEST_HASH])
            out["test_status"] = status
            out["test_answer"] = body if status == 200 else None
            out["test_hash_matched"] = _is_match(body) if status == 200 else None
        except Exception as e:
            out["test_error"] = type(e).__name__
    return out


def _keep_privately(data: bytes) -> str:
    from app.core.config import settings
    from app.services.upload_DO import _spaces_client
    key = f"{EVIDENCE_FOLDER}/{secrets.token_hex(16)}.jpg"
    _spaces_client().put_object(Bucket=settings.DO_SPACES_BUCKET_NAME, Key=key, Body=data, ACL="private",
                                ContentType="image/jpeg")
    return key


async def check(db, data: bytes, sender: dict) -> bool:
    """True when the picture must be refused. When the check is ready and the
    service can't be reached, the picture is refused too (fail closed)."""
    await refresh(db)
    if not ready():
        return False
    hit = await _match(data)
    if hit is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="Photos can't be sent right now. Try again soon.")
    if not hit:
        return False
    now = datetime.utcnow()
    try:
        key = await asyncio.to_thread(_keep_privately, data)
    except Exception:
        key = None
        logger.exception("abuse_hash: couldn't keep the evidence")
    await db.abuse_matches.insert_one({"user_id": sender["_id"], "at": now, "evidence_key": key, "reported": False})
    await db.users.update_one({"_id": sender["_id"]}, {"$set": {"media_locked": True, "media_locked_at": now}})
    logger.critical("abuse_hash: known abuse picture refused (user %s)", sender["_id"])
    return True
