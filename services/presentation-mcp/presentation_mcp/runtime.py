"""Shared FastMCP instance for presentation tools."""

from mcp.server.fastmcp import FastMCP

from .config import PORT

mcp = FastMCP(
    "presentation",
    instructions=(
        "Presentation studio: build 16:9 PDF slides with freeform Typst/Touying. "
        "Call get_presentation_help(theme=...) for Touying built-in themes "
        "(simple, metropolis, dewdrop, university, aqua, stargazer), a starter "
        "example and sandbox rules, then call create_presentation with complete "
        "Typst source. Custom Touying themes/functions are allowed. The tool "
        "returns a preview URL and, in clients supporting MCP Apps, an inline "
        "interactive slide viewer linked to the tool result."
    ),
    host="0.0.0.0",
    port=PORT,
    stateless_http=True,
)
