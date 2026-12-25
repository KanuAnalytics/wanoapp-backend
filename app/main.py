"""
app/main.py

"""


import asyncio
import traceback

from bson.errors import InvalidId
from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from contextlib import asynccontextmanager
import logging
from app.core.config import settings
from app.core.database import connect_to_mongo, close_mongo_connection, get_database
from app.api.deps import require_admin
from app.api.v1 import api_router  # This imports the router
from app.graphql.schema import graphql_app
from app.services.metrics_service import metrics_buffer
from app.services.scheduled_publisher import scheduled_publisher
from app.routes import upload_video, share, admin_page, unsubscribe
from app.services import recommendations
from collections.abc import Mapping


# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# Helper to ensure indexes idempotently
async def ensure_indexes(db):
    """Create indexes idempotently, avoiding name/spec conflicts."""
    try:
        users_info_list = [idx async for idx in db.users.list_indexes()]
        videos_info_list = [idx async for idx in db.videos.list_indexes()]
        users_info = {idx.get("name"): idx for idx in users_info_list}
        videos_info = {idx.get("name"): idx for idx in videos_info_list}

        def _spec_to_tuple(spec):
            # Accepts Mapping (dict/SON), list of pairs, or tuple of pairs
            if isinstance(spec, Mapping):
                return tuple(spec.items())
            if isinstance(spec, list):
                return tuple(tuple(p) for p in spec)
            if isinstance(spec, tuple):
                return tuple(tuple(p) for p in spec)
            return tuple()

        def _has_index_with_keys(info: dict, key_list):
            target = list(key_list)
            for name, meta in info.items():
                if _spec_to_tuple(meta.get("key", {})) == _spec_to_tuple(target):
                    return True, name, meta
            return False, None, None

        # Videos compound index (description + created_at)
        video_keys = [("description", 1), ("created_at", -1)]
        exists, existing_name, existing_meta = _has_index_with_keys(videos_info, video_keys)
        if not exists:
            await db.videos.create_index(video_keys, name="videos_description_created_at")
        else:
            logger.info(f"Videos index already exists as '{existing_name}': {existing_meta.get('key')}")

        # Users: username (unique)
        username_keys = [("username", 1)]
        exists, existing_name, existing_meta = _has_index_with_keys(users_info, username_keys)
        if not exists:
            await db.users.create_index(username_keys, name="users_username_unique", unique=True)
        else:
            # If an index exists but uniqueness differs, we won't alter it at startup to avoid disruptive ops.
            if existing_meta.get("unique") is True:
                logger.info(f"Users username index already exists (unique) as '{existing_name}'.")
            else:
                logger.info(f"Users username index already exists as '{existing_name}' (non-unique). Skipping change.")

        # Users: display_name (non-unique)
        display_keys = [("display_name", 1)]
        exists, existing_name, _ = _has_index_with_keys(users_info, display_keys)
        if not exists:
            await db.users.create_index(display_keys, name="users_display_name")
        else:
            logger.info(f"Users display_name index already exists as '{existing_name}'.")

    except Exception as e:
        logger.warning(f"Index creation encountered an unexpected issue: {e}")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    await connect_to_mongo()
    # Ensure indexes on the shared connection (no second client to leak)
    await ensure_indexes(get_database())
    from app.services import show_me as _show_me
    await _show_me.ensure_indexes(get_database())  # Show me requests ("show_me" switch)
    from app.services import hire as _hire
    await _hire.ensure_indexes(get_database())  # Hire a creator ("hire" switch)
    from app.services import business as _biz, promote as _promote
    await _biz.ensure_indexes(get_database())      # business accounts ("business" switch)
    await _promote.ensure_indexes(get_database())  # Promote ("promote" switch)
    from app.services import bring_in as _bring_in
    await _bring_in.ensure_indexes(get_database())  # creators coming over from other apps
    from app.services import feed_tune as _feed_tune
    await _feed_tune.ensure_indexes(get_database())  # One country's feed ("country_hop" switch)
    from app.services import groups as _groups
    await _groups.ensure_indexes(get_database())  # Community groups ("groups" switch)
    from app.services import adoption as _adoption
    await _adoption.ensure_indexes(get_database())  # did people try a feature after What's new
    await metrics_buffer.start()  # Start the metrics buffer
    from app.services.tv_release import release_worker
    release_worker.start()
    await scheduled_publisher.start()  # Publishes scheduled posts when they come due
    await recommendations.stats_sync.start()  # Pushes changed view/like counts to Recombee
    import asyncio as _asyncio
    app.state.recombee_repair = _asyncio.create_task(
        recommendations.repair_schema_in_background())  # Missing Recombee properties, re-send once
    from app.services.stuck_uploads import rescue_loop
    await rescue_loop.start()  # Asks Cloudflare about uploads whose "ready" message was missed
    from app.services.growth_notifications import growth_loop
    growth_loop.start()  # Followers told about new posts; creator tips (app/services/growth_notifications.py)
    from app.services.small_images import small_images_loop
    small_images_loop.start()  # Small WebP copies of pictures for slow connections
    from app.services.nudity_check import nudity_loop
    nudity_loop.start()  # Nudity check of new posts and profile pictures ("nudity_check" switch)
    from app.services.groups_plus import groups_loop
    groups_loop.start()  # Group event reminders, Wano's weekly prompt, daily round-ups (switches, off)
    from app.services.tv_reports import tv_reports_loop, ensure_indexes as _tvr_idx
    await _tvr_idx(get_database())
    tv_reports_loop.start()  # Monthly Wano TV reports to each title's owner ("tv_monthly_reports" switch)
    yield
    # Shutdown
    repair = getattr(app.state, "recombee_repair", None)
    if repair is not None and not repair.done():
        repair.cancel()                     # don't leave it running past shutdown
    from app.services.tv_reports import tv_reports_loop
    await tv_reports_loop.stop()
    await groups_loop.stop()
    await nudity_loop.stop()
    await small_images_loop.stop()
    await growth_loop.stop()
    await rescue_loop.stop()
    await recommendations.stats_sync.stop()
    await release_worker.stop()
    await scheduled_publisher.stop()
    await metrics_buffer.stop()   # Stop the metrics buffer
    await close_mongo_connection()

# Create FastAPI app.
app = FastAPI(
    title=settings.APP_NAME,
    lifespan=lifespan,
    debug=settings.DEBUG
)


# Log unhandled errors and answer with a plain message instead of internals.
# Note: Starlette only consults this handler when debug is off — with DEBUG=True
# it replies with the raw Python traceback as the response body instead, which
# the mobile client renders verbatim in an error toast. Keep DEBUG=False in any
# deployed environment.
@app.exception_handler(Exception)
async def unhandled_exception_handler(request, exc):
    logger.exception(
        "UNHANDLED ERROR: %s %s%s",
        request.method,
        request.url.path,
        "?" + request.url.query if request.url.query else "",
    )
    return JSONResponse(
        {"detail": "Something went wrong. Please try again."},
        status_code=500,
    )

# A malformed ObjectId in a path/body (e.g. /videos/notanid) is a client
# error, not a server fault. Registered for the specific exception class so
# it is matched before the generic Exception handler above.
@app.exception_handler(RequestValidationError)
async def validation_error_handler(request, exc):
    # FastAPI's default echoes the rejected input back; a NaN/Infinity there
    # can't be written as JSON and turned a 422 into a 500.
    errors = [{"loc": list(e.get("loc", [])), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
    if request.url.path in POST_PATHS:
        # Which field a refused post failed on (never the value): see upload_attempts.
        from app.services import upload_attempts
        from app.core.database import get_database
        fields = ", ".join(sorted({".".join(str(x) for x in e["loc"][1:]) or "body" for e in errors}))[:100]
        await upload_attempts.note_refused(get_database(), None, POST_PATHS[request.url.path], 422, f"invalid {fields}")
    return JSONResponse({"detail": errors}, status_code=422)


POST_PATHS = {"/api/v1/videos/post": "post", "/api/v1/videos/stitch": "stitch"}


@app.exception_handler(InvalidId)
async def invalid_object_id_handler(request, exc):
    return JSONResponse({"detail": "Invalid ID"}, status_code=400)


# Request timeout: any request exceeding this is cancelled, logged, and returns 504.
# Prevents hung awaits (deadlocks, dead connections) from spinning forever invisibly.
REQUEST_TIMEOUT_SECONDS = 30
# Paths where long-running requests are legitimate (large file uploads)
TIMEOUT_EXEMPT_PREFIXES = ("/video/upload",)


@app.middleware("http")
async def timeout_middleware(request, call_next):
    from app.services.features import note_viewer
    note_viewer(None)   # each request starts with no tester (services/features.py)
    if request.url.path.startswith(TIMEOUT_EXEMPT_PREFIXES):
        return await call_next(request)
    try:
        return await asyncio.wait_for(call_next(request), timeout=REQUEST_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        if request.url.path in POST_PATHS:
            from app.services import upload_attempts
            from app.core.database import get_database
            await upload_attempts.note_refused(get_database(), None, POST_PATHS[request.url.path], 504, "Request timed out")
        logger.error(
            f"REQUEST TIMEOUT ({REQUEST_TIMEOUT_SECONDS}s): "
            f"{request.method} {request.url.path}"
            f"{'?' + request.url.query if request.url.query else ''}"
        )
        return JSONResponse({"detail": "Request timed out"}, status_code=504)


@app.get("/debug/tasks", response_class=PlainTextResponse)
async def dump_tasks(_admin: str = Depends(require_admin)):
    """
    Dump the current stack of every asyncio task in the event loop.
    Use this while a request is hanging to see the exact line each
    coroutine is parked on (e.g. waiting on a lock, DB call, network).
    Admin only: stack frames expose internals.
    """
    out = []
    tasks = asyncio.all_tasks()
    out.append(f"total tasks: {len(tasks)}\n")
    for task in tasks:
        out.append(f"--- {task.get_name()} | done={task.done()} ---")
        frames = task.get_stack(limit=8)
        if not frames:
            out.append("  (no stack — task done or not started)")
        for f in frames:
            out.append("".join(traceback.format_stack(f, limit=1)).rstrip())
        out.append("")
    return "\n".join(out)


# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Browsers hide non-safelisted response headers from JS unless listed
    # here; React Native itself isn't affected, but a web client reading
    # X-Has-More (feed v1 pagination) would be silently blocked without this.
    expose_headers=["X-Has-More", "X-Next-Cursor"],
)

# Compressed replies for the app, behind the gzip_api switch (app/core/gzip_switch.py).
# Innermost (next to the routes), so it sees each reply whole and can leave
# small ones alone; the timeout and CORS layers pass the bytes through.
from starlette.middleware import Middleware  # noqa: E402
from app.core.gzip_switch import SwitchedGZip  # noqa: E402
app.user_middleware.append(Middleware(SwitchedGZip))

# Include the API router - THIS IS WHAT'S MISSING!
app.include_router(api_router, prefix="/api/v1")

app.include_router(upload_video.router)
app.include_router(share.router)  # /v/{id} share links, sitemaps, app-link files
app.include_router(admin_page.router)  # /admin: the admin page
app.include_router(unsubscribe.router)  # /unsubscribe/<token>: stop update emails

# Include GraphQL endpoint
app.include_router(graphql_app, prefix="/graphql")

@app.get("/")
async def root():
    return {"message": "Welcome to WanoApp API"}

@app.get("/health")
async def health_check():
    # guest_feed: signed-out viewers see only creators with a known birthday, 16+ (app/services/guest_safe.py).
    return {"status": "healthy", "guest_feed": "known-16-plus"}