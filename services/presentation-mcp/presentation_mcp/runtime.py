"""Shared FastMCP instance for presentation tools."""

from mcp.server.fastmcp import FastMCP

from .config import PORT

mcp = FastMCP(
    "presentation",
    instructions=(
        "Presentation studio: build 16:9 PDF slide decks with Typst. "
        "Use create_presentation with a structured DeckSpec JSON, or "
        "create_presentation_from_outline for Markdown/report outlines. "
        "The tool returns a preview URL that can be opened directly in a browser."
    ),
    host="0.0.0.0",
    port=PORT,
    stateless_http=True,
)
