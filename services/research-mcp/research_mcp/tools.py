"""MCP tool wrappers for research workflows."""

import json

from . import academic, orchestrator
from .runtime import mcp


@mcp.tool()
async def run_research(
    question: str, mode: str = "both", max_sources: int = 8
) -> dict:
    """Run a bounded research task and return a cited Markdown report.

    mode: web, academic, or both. Web mode searches the web and reads pages;
    academic mode searches OpenAlex, Semantic Scholar, Crossref, Europe PMC and
    arXiv; both combines them. Cite markers look like [1], [2].
    """
    try:
        return await orchestrator.run_research(
            question, mode=mode, max_sources=max_sources
        )
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@mcp.tool()
async def start_research(
    question: str, mode: str = "both", max_sources: int = 8
) -> dict:
    """Start a background research job; use get_research_status and get_research_report."""
    try:
        return orchestrator.start_job(
            question, mode=mode, max_sources=max_sources
        )
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@mcp.tool()
def get_research_status(job_id: str) -> dict:
    """Return status and progress for a background research job."""
    job = orchestrator.get_job((job_id or "").strip())
    if not job:
        return {"status": "not_found", "message": "Research job not found."}
    return orchestrator.public_job(job)


@mcp.tool()
def get_research_report(job_id: str) -> dict:
    """Return the report and sources for a completed research job."""
    job = orchestrator.get_job((job_id or "").strip())
    if not job:
        return {"status": "not_found", "message": "Research job not found."}
    if job.get("status") != "done":
        return {
            "status": job.get("status") or "running",
            "message": "Report is not ready yet.",
            "job": orchestrator.public_job(job),
        }
    return {
        "status": "ok",
        "job": orchestrator.public_job(job),
        "report": job.get("report") or "",
        "sources": job.get("sources") or [],
        "verification": job.get("verification") or {},
    }


@mcp.tool()
async def academic_search(query: str, limit: int = 8) -> dict:
    """Search OpenAlex, Semantic Scholar, Crossref, Europe PMC and arXiv."""
    try:
        return await academic.paper_search(query, limit=limit)
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@mcp.tool()
async def consensus_evidence(question: str, limit: int = 8) -> dict:
    """Build an evidence table (design, finding, citations, DOI) for a question."""
    try:
        return await academic.evidence_table(question, limit=limit)
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@mcp.tool()
def verify_citations(report: str, sources_json: str = "") -> dict:
    """Check [n] citation markers in a report against a JSON source list."""
    try:
        sources = json.loads(sources_json) if sources_json.strip() else []
        if not isinstance(sources, list):
            sources = []
    except Exception as exc:
        return {"status": "error", "message": f"invalid sources_json: {exc}"}
    result = orchestrator.verify_citations(report or "", sources)
    return {"status": "ok", **result}
