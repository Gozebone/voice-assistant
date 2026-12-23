"""Starlette/FastMCP HTTP server and entry point for research-mcp."""

import hmac
import sys
from contextlib import asynccontextmanager

import uvicorn
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

from . import academic, orchestrator  # noqa: F401 - also triggers imports
from .config import (
    ACADEMIC_PROVIDERS,
    API_KEY,
    PORT,
    SEARXNG_URL,
    ConfigError,
    validate_config,
)
from .llm import llm_configured
from .runtime import mcp
from . import tools  # noqa: F401 - registers MCP tools


def _bearer_ok(header: str, key: str) -> bool:
    if not key:
        return False
    return hmac.compare_digest(header or "", f"Bearer {key}")


class BearerAuth(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.url.path != "/health":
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
            "llm_configured": llm_configured(),
            "search_backend": "searxng" if SEARXNG_URL else "duckduckgo",
            "academic_providers": ACADEMIC_PROVIDERS,
        }
    )


async def research_run(request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "message": "invalid JSON"}, status_code=400)
    question = str(body.get("question") or "").strip()
    if not question:
        return JSONResponse(
            {"status": "error", "message": "question is required"}, status_code=400
        )
    try:
        result = await orchestrator.run_research(
            question,
            mode=str(body.get("mode") or "both"),
            max_sources=body.get("max_sources"),
        )
    except Exception as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=500)
    return JSONResponse(result)


async def research_jobs(request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "message": "invalid JSON"}, status_code=400)
    question = str(body.get("question") or "").strip()
    if not question:
        return JSONResponse(
            {"status": "error", "message": "question is required"}, status_code=400
        )
    try:
        job = orchestrator.start_job(
            question,
            mode=str(body.get("mode") or "both"),
            max_sources=body.get("max_sources"),
        )
    except Exception as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=400)
    return JSONResponse(job, status_code=202)


async def research_job_status(request):
    job_id = request.path_params.get("job_id", "")
    job = orchestrator.get_job(job_id)
    if not job:
        return JSONResponse(
            {"status": "not_found", "message": "Research job not found."},
            status_code=404,
        )
    return JSONResponse(orchestrator.public_job(job))


async def research_job_report(request):
    job_id = request.path_params.get("job_id", "")
    job = orchestrator.get_job(job_id)
    if not job:
        return JSONResponse(
            {"status": "not_found", "message": "Research job not found."},
            status_code=404,
        )
    if job.get("status") != "done":
        return JSONResponse(
            {
                "status": job.get("status") or "running",
                "message": "Report is not ready yet.",
                "job": orchestrator.public_job(job),
            },
            status_code=202,
        )
    if request.query_params.get("format", "").lower() == "markdown":
        return PlainTextResponse(job.get("report") or "")
    return JSONResponse(
        {
            "status": "ok",
            "job": orchestrator.public_job(job),
            "report": job.get("report") or "",
            "sources": job.get("sources") or [],
            "verification": job.get("verification") or {},
        }
    )


async def paper_search(request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "message": "invalid JSON"}, status_code=400)
    query = str(body.get("query") or "").strip()
    if not query:
        return JSONResponse(
            {"status": "error", "message": "query is required"}, status_code=400
        )
    result = await academic.paper_search(query, limit=int(body.get("limit") or 8))
    return JSONResponse(result)


async def evidence(request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "message": "invalid JSON"}, status_code=400)
    query = str(body.get("question") or body.get("query") or "").strip()
    if not query:
        return JSONResponse(
            {"status": "error", "message": "question is required"}, status_code=400
        )
    result = await academic.evidence_table(query, limit=int(body.get("limit") or 8))
    return JSONResponse(result)


app.router.routes.append(Route("/health", health))
app.router.routes.append(Route("/research/run", research_run, methods=["POST"]))
app.router.routes.append(Route("/research/jobs", research_jobs, methods=["POST"]))
app.router.routes.append(
    Route("/research/jobs/{job_id}", research_job_status, methods=["GET"])
)
app.router.routes.append(
    Route(
        "/research/jobs/{job_id}/report",
        research_job_report,
        methods=["GET"],
    )
)
app.router.routes.append(Route("/papers/search", paper_search, methods=["POST"]))
app.router.routes.append(Route("/evidence", evidence, methods=["POST"]))


def main() -> None:
    try:
        validate_config()
    except ConfigError as exc:
        print(f"research-mcp configuration error: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1) from exc
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="info")


if __name__ == "__main__":
    main()
