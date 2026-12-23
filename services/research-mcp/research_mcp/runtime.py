"""Shared FastMCP instance for research tools."""

from mcp.server.fastmcp import FastMCP

from .config import PORT

mcp = FastMCP(
    "research",
    instructions=(
        "Self-hosted research assistant. Use run_research for a cited report "
        "from web and/or academic sources, start_research for a background job, "
        "academic_search for literature search, consensus_evidence for an "
        "evidence table, and verify_citations to check citation markers."
    ),
    host="0.0.0.0",
    port=PORT,
    stateless_http=True,
)
