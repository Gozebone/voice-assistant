"""Starlette/FastMCP HTTP server and entry point for assistant-mcp."""

import asyncio
import hmac
import os
import sys
import time
from contextlib import asynccontextmanager

import uvicorn
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from . import (  # noqa: F401 - imported for MCP tool registration
    calendar_tools,
    music_tools,
    news_tools,
    reminders_tools,
    speaker_tools,
    timers_alarms_tools,
    todo_weather_tools,
)
from .config import (
    ALARM_SOUND_PATH,
    API_KEY,
    CALENDAR_LABEL,
    JELLYFIN_WEBHOOK_SECRET,
    PORT,
    SOUNDS_DIR,
    ConfigError,
    validate_config,
)
from .runtime import mcp


def _bearer_ok(header: str, key: str) -> bool:
    if not key:
        return False
    return hmac.compare_digest(header or "", f"Bearer {key}")


def _secret_ok(provided: str, secret: str) -> bool:
    if not secret:
        return False
    return hmac.compare_digest(provided or "", secret)


class BearerAuth(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        path = request.url.path
        protected = (
            path not in ("/health", "/alarm-ring.flac")
            and not path.startswith("/sounds/")
            and not path.startswith("/jellyfin/")
        )
        if protected:
            if not API_KEY:
                return JSONResponse(
                    {"error": "server not configured"}, status_code=503
                )
            if not _bearer_ok(request.headers.get("authorization", ""), API_KEY):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)


app = mcp.streamable_http_app()
_original_lifespan = app.router.lifespan_context


@asynccontextmanager
async def _lifespan(application):
    async with _original_lifespan(application):
        if not reminders_tools._reminders_loaded:
            asyncio.create_task(reminders_tools._ensure_reminders())
        speaker_tools._ensure_speaker_status()
        music_tools._jellyfin_watch_start()
        yield


app.router.lifespan_context = _lifespan
app.add_middleware(BearerAuth)


async def health(request):
    return JSONResponse(
        {
            "ok": True,
            "calendar": CALENDAR_LABEL,
            "jellyfin_watch": {
                "enabled": music_tools.JELLYFIN_WATCH_ENABLED,
                "state": music_tools._jellyfin_watch_state,
                "last": music_tools._jellyfin_watch_last_result,
            },
        }
    )


async def alarm_sound(request):
    if not os.path.isfile(ALARM_SOUND_PATH):
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(ALARM_SOUND_PATH, media_type="audio/flac")


async def speaker_sound(request):
    name = request.path_params.get("name", "")
    if name not in {"spotter_start.mp3", "spotter_cancel.mp3"}:
        return JSONResponse({"error": "not found"}, status_code=404)
    path = os.path.join(SOUNDS_DIR, name)
    if not os.path.isfile(path):
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(path, media_type="audio/mpeg")


async def music_index_refresh(request):
    await music_tools._music_index_start()
    wait = request.query_params.get("wait", "").lower() in ("1", "true", "yes")
    now = time.time()
    if music_tools._music_index_rebuilding:
        return JSONResponse(
            {
                "ok": True,
                "status": "running",
                "items": len(music_tools._music_index_entries),
                "built_at": music_tools._music_index_built_at,
            }
        )
    if (
        not wait
        and music_tools._music_index_entries
        and now - music_tools._music_index_last_attempt
        < music_tools._MUSIC_INDEX_MIN_REFRESH
    ):
        return JSONResponse(
            {
                "ok": True,
                "status": "throttled",
                "retry_after": round(
                    music_tools._MUSIC_INDEX_MIN_REFRESH
                    - (now - music_tools._music_index_last_attempt),
                    1,
                ),
                "items": len(music_tools._music_index_entries),
                "built_at": music_tools._music_index_built_at,
            }
        )
    if wait:
        ok = await music_tools._music_index_rebuild("manual")
        return JSONResponse(
            {
                "ok": ok,
                "status": "rebuilt" if ok else "failed",
                "items": len(music_tools._music_index_entries),
                "built_at": music_tools._music_index_built_at,
            }
        )
    asyncio.create_task(music_tools._music_index_rebuild("manual"))
    return JSONResponse(
        {
            "ok": True,
            "status": "started",
            "items": len(music_tools._music_index_entries),
            "built_at": music_tools._music_index_built_at,
        }
    )


async def jellyfin_sync(request):
    provided = (
        request.headers.get("X-API-Key")
        or request.query_params.get("api_key")
        or ""
    )
    if not API_KEY:
        return JSONResponse({"error": "server not configured"}, status_code=503)
    if not _secret_ok(provided, API_KEY):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    started = music_tools._jellyfin_sync_start("manual")
    return JSONResponse(
        {"ok": True, "status": "started" if started else "already_running"}
    )


async def jellyfin_item_added(request):
    provided = (
        request.headers.get("X-Webhook-Secret")
        or request.query_params.get("secret")
        or ""
    )
    if not JELLYFIN_WEBHOOK_SECRET:
        return JSONResponse({"error": "server not configured"}, status_code=503)
    if not _secret_ok(provided, JELLYFIN_WEBHOOK_SECRET):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    music_tools._jellyfin_watch_wake.set()
    return JSONResponse({"ok": True, "status": "checking"})


app.router.routes.append(Route("/health", health))
app.router.routes.append(Route("/alarm-ring.flac", alarm_sound))
app.router.routes.append(Route("/sounds/{name}", speaker_sound))
app.router.routes.append(
    Route("/music-index/refresh", music_index_refresh, methods=["GET", "POST"])
)
app.router.routes.append(
    Route("/jellyfin/sync", jellyfin_sync, methods=["GET", "POST"])
)
app.router.routes.append(
    Route("/jellyfin/item-added", jellyfin_item_added, methods=["POST"])
)


def main() -> None:
    try:
        validate_config()
    except ConfigError as exc:
        print(f"assistant-mcp configuration error: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1) from exc
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="info")


if __name__ == "__main__":
    main()
