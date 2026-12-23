"""Starlette/FastMCP HTTP server and entry point for presentation-mcp."""

import hmac
import sys
from contextlib import asynccontextmanager

import uvicorn
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from . import manager, tools  # noqa: F401 - tools registers MCP tools
from .config import (
    ALLOWED_LANGUAGES,
    ALLOWED_THEMES,
    API_KEY,
    PORT,
    PUBLIC_BASE_URL,
    STATIC_DIR,
    ConfigError,
    validate_config,
)
from .renderer import RenderError, typst_version
from .runtime import mcp
from .schema import DeckValidationError, SLIDE_TYPES, normalize_spec, spec_from_outline


def _bearer_ok(header: str, key: str) -> bool:
    if not key:
        return False
    return hmac.compare_digest(header or "", f"Bearer {key}")


def _is_public(path: str) -> bool:
    return (
        path == "/health"
        or path in ("/", "/ui")
        or path.startswith("/static/")
        or path.startswith("/preview/")
    )


class BearerAuth(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if not _is_public(request.url.path):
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
        yield


app.router.lifespan_context = _lifespan
app.add_middleware(BearerAuth)


async def health(request):
    return JSONResponse(
        {
            "ok": True,
            "typst_version": typst_version(),
            "themes": list(ALLOWED_THEMES),
            "languages": list(ALLOWED_LANGUAGES),
            "aspect": "16:9",
            "public_base_url": PUBLIC_BASE_URL,
            "slide_types": list(SLIDE_TYPES),
        }
    )


def _ui_file(name: str) -> FileResponse:
    return FileResponse(STATIC_DIR / name, media_type="text/html; charset=utf-8")


async def index_page(request):
    return _ui_file("index.html")


async def static_file(request):
    name = request.path_params.get("name", "")
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return JSONResponse({"error": "not found"}, status_code=404)
    path = (STATIC_DIR / name).resolve()
    if STATIC_DIR.resolve() not in path.parents or not path.is_file():
        return JSONResponse({"error": "not found"}, status_code=404)
    media = "text/css" if path.suffix == ".css" else (
        "application/javascript" if path.suffix == ".js" else "application/octet-stream"
    )
    return FileResponse(path, media_type=media)


async def preview_page(request):
    return _ui_file("viewer.html")


async def preview_meta(request):
    deck_id = request.path_params.get("deck_id", "")
    token = request.path_params.get("token", "")
    meta = manager.get_public_preview(deck_id, token)
    if not meta:
        return JSONResponse({"error": "not found"}, status_code=404)
    return JSONResponse(meta)


def _check_preview(deck_id: str, token: str) -> bool:
    return manager.get_public_preview(deck_id, token) is not None


async def preview_slide(request):
    deck_id = request.path_params.get("deck_id", "")
    token = request.path_params.get("token", "")
    name = request.path_params.get("name", "")
    if not _check_preview(deck_id, token) or not manager.SLIDE_FILE_RE.match(name):
        return JSONResponse({"error": "not found"}, status_code=404)
    path = manager.artifact_path(deck_id, f"out/{name}")
    if not path:
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(path, media_type="image/png")


async def preview_pdf(request):
    deck_id = request.path_params.get("deck_id", "")
    token = request.path_params.get("token", "")
    if not _check_preview(deck_id, token):
        return JSONResponse({"error": "not found"}, status_code=404)
    path = manager.artifact_path(deck_id, "out/deck.pdf")
    if not path:
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=f"presentation-{deck_id[:8]}.pdf",
    )


async def api_templates(request):
    return JSONResponse(
        {
            "status": "ok",
            "themes": list(ALLOWED_THEMES),
            "languages": list(ALLOWED_LANGUAGES),
            "slide_types": list(SLIDE_TYPES),
            "aspect": "16:9",
        }
    )


async def api_decks(request):
    if request.method == "GET":
        return JSONResponse({"status": "ok", "decks": manager.list_decks()})
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "message": "invalid JSON"}, status_code=400)
    spec = body.get("spec", body.get("spec_json", body))
    assets = body.get("assets", body.get("assets_json", ""))
    try:
        summary = await manager.create_deck(spec, assets)
    except DeckValidationError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=400)
    except RenderError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=422)
    except Exception as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=500)
    return JSONResponse({"status": "ok", **summary}, status_code=201)


async def api_deck(request):
    deck_id = request.path_params.get("deck_id", "")
    if request.method == "DELETE":
        if not manager.delete_deck(deck_id):
            return JSONResponse({"error": "not found"}, status_code=404)
        return JSONResponse({"status": "ok"})
    deck = manager.get_deck(deck_id)
    if not deck:
        return JSONResponse({"status": "not_found", "message": "Presentation not found."}, status_code=404)
    return JSONResponse({"status": "ok", **deck})


async def api_deck_compile(request):
    deck_id = request.path_params.get("deck_id", "")
    try:
        summary = await manager.compile_presentation(deck_id)
    except ValueError as exc:
        return JSONResponse({"status": "not_found", "message": str(exc)}, status_code=404)
    except RenderError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=422)
    return JSONResponse({"status": "ok", **summary})


async def api_deck_validate(request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "message": "invalid JSON"}, status_code=400)
    try:
        spec, warnings = normalize_spec(body.get("spec", body))
    except DeckValidationError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=400)
    return JSONResponse({"status": "ok", "spec": spec, "warnings": warnings})


async def api_deck_from_outline(request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "message": "invalid JSON"}, status_code=400)
    try:
        spec = spec_from_outline(
            str(body.get("markdown") or ""),
            title=str(body.get("title") or ""),
            theme=str(body.get("theme") or "research"),
            language=str(body.get("language") or "ru"),
            author=str(body.get("author") or ""),
        )
        summary = await manager.create_deck(spec, body.get("assets", ""))
    except DeckValidationError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=400)
    except RenderError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=422)
    return JSONResponse({"status": "ok", **summary}, status_code=201)


async def api_deck_artifact(request):
    deck_id = request.path_params.get("deck_id", "")
    kind = request.path_params.get("kind", "")
    if kind == "pdf":
        path = manager.artifact_path(deck_id, "out/deck.pdf")
        if not path:
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(path, media_type="application/pdf")
    if kind == "source":
        path = manager.artifact_path(deck_id, "deck.typ")
        if not path:
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(path, media_type="text/plain; charset=utf-8")
    return JSONResponse({"error": "not found"}, status_code=404)


async def api_deck_slide(request):
    deck_id = request.path_params.get("deck_id", "")
    name = request.path_params.get("name", "")
    if not manager.SLIDE_FILE_RE.match(name):
        return JSONResponse({"error": "not found"}, status_code=404)
    path = manager.artifact_path(deck_id, f"out/{name}")
    if not path:
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(path, media_type="image/png")


app.router.routes.append(Route("/health", health))
app.router.routes.append(Route("/", index_page))
app.router.routes.append(Route("/ui", index_page))
app.router.routes.append(Route("/static/{name}", static_file))
app.router.routes.append(Route("/api/templates", api_templates))
app.router.routes.append(Route("/api/decks", api_decks, methods=["GET", "POST"]))
app.router.routes.append(
    Route("/api/decks/validate", api_deck_validate, methods=["POST"])
)
app.router.routes.append(
    Route("/api/decks/from-outline", api_deck_from_outline, methods=["POST"])
)
app.router.routes.append(
    Route("/api/decks/{deck_id}", api_deck, methods=["GET", "DELETE"])
)
app.router.routes.append(
    Route("/api/decks/{deck_id}/compile", api_deck_compile, methods=["POST"])
)
app.router.routes.append(
    Route("/api/decks/{deck_id}/{kind}", api_deck_artifact, methods=["GET"])
)
app.router.routes.append(
    Route("/api/decks/{deck_id}/slides/{name}", api_deck_slide, methods=["GET"])
)
app.router.routes.append(
    Route("/preview/{deck_id}/{token}", preview_page, methods=["GET"])
)
app.router.routes.append(
    Route("/preview/{deck_id}/{token}/meta", preview_meta, methods=["GET"])
)
app.router.routes.append(
    Route("/preview/{deck_id}/{token}/slides/{name}", preview_slide, methods=["GET"])
)
app.router.routes.append(
    Route("/preview/{deck_id}/{token}/deck.pdf", preview_pdf, methods=["GET"])
)


def main() -> None:
    try:
        validate_config()
    except ConfigError as exc:
        print(f"presentation-mcp configuration error: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1) from exc
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="info")


if __name__ == "__main__":
    main()
