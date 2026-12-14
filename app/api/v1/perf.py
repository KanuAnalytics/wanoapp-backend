"""Speed timings from the app (app/services/perf.py). Behind the "perf" switch."""

import time
from typing import List, Literal, Optional

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt
from typing import Union

from app.core.database import get_database
from app.services import creator_push, perf

router = APIRouter()

PER_MINUTE = 20
_hits: dict = {}


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["first_video", "video_start", "stall", "feed_load", "swipe_lag", "post_wait",
                  "first_video_new", "first_video_guest", "first_video_member",
                  "open_load", "open_feed", "open_video"]
    ms: Union[StrictInt, StrictFloat] = Field(ge=0, le=perf.MAX_MS)
    # App 2.3.75: which server sent the video (see perf.HOSTS).
    host: Optional[Literal["cf_stream", "cf_r2", "do_cdn", "other"]] = None


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: List[Event] = Field(max_length=perf.MAX_EVENTS)
    tz: Optional[str] = Field(None, max_length=64)
    net: Literal["wifi", "cellular", "unknown"] = "unknown"
    # The phone's language, once per launch (app 2.3.59+); see perf.record_lang.
    lang: Optional[str] = Field(None, max_length=3)
    # The app's version (app 2.3.59+), so Admin can compare versions.
    ver: Optional[str] = Field(None, max_length=20)


def _allowed(request: Request) -> bool:
    from app.api.v1.videos import _client_ip
    ip = _client_ip(request) or "?"
    minute = int(time.time() // 60)
    if len(_hits) > 50_000:
        _hits.clear()
    k = (ip, minute)
    _hits[k] = _hits.get(k, 0) + 1
    return _hits[k] <= PER_MINUTE


@router.post("")
async def send_timings(body: Batch, request: Request):
    """No sign-in needed; nothing personal is stored (see app/services/perf.py)."""
    db = get_database()
    await creator_push.require(db, "perf")
    if not _allowed(request):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many")
    n = await perf.record(db, [e.model_dump() for e in body.events], body.tz, body.net)
    await perf.record_version(db, [e.model_dump() for e in body.events],
                              perf.version_of(body.ver, request.headers.get("user-agent")))
    if body.lang:
        await perf.record_lang(db, body.lang.lower(), body.tz)
    return {"recorded": n}
