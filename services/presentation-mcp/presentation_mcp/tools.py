"""MCP tool wrappers for presentation generation."""

import json

from . import manager
from .config import ALLOWED_LANGUAGES, ALLOWED_THEMES, MAX_SLIDES
from .renderer import RenderError
from .runtime import mcp
from .schema import SLIDE_TYPES, DeckValidationError, normalize_spec, spec_from_outline


def _schema_help() -> dict:
    return {
        "aspect": "16:9",
        "languages": list(ALLOWED_LANGUAGES),
        "themes": list(ALLOWED_THEMES),
        "max_slides": MAX_SLIDES,
        "slide_types": list(SLIDE_TYPES),
        "notes": (
            "Each slide is an object with type and type-specific fields. "
            "Common fields: title, notes. types: title {title, subtitle, author}, "
            "section {title, subtitle}, bullets {title, bullets:[...]}, "
            "two_column {title, left:{heading,bullets,text}, right:{...}}, "
            "quote {text, source}, image {asset, caption}, "
            "table {columns:[...], rows:[[...]]}, "
            "evidence_table {columns, rows:[{year,title,study_design,finding,citation_count}]}, "
            "code {code, lang}, math {formula, explanation} (Typst math, no #), "
            "references {items:[...]}, closing {title, subtitle}."
        ),
    }


@mcp.tool()
def list_presentation_templates() -> dict:
    """List supported presentation themes, slide types, languages and limits."""
    return {
        "status": "ok",
        "themes": list(ALLOWED_THEMES),
        "languages": list(ALLOWED_LANGUAGES),
        "aspect": "16:9",
        "output": "pdf",
        "theme_notes": {
            "research": "research/evidence decks, citations, tables",
            "talk": "dark high-contrast talk slides",
            "lecture": "denser technical lecture slides with code/math",
        },
        "schema": _schema_help(),
    }


@mcp.tool()
def validate_presentation(spec_json: str) -> dict:
    """Validate a DeckSpec JSON string without compiling it."""
    try:
        spec, warnings = normalize_spec(spec_json)
        return {"status": "ok", "spec": spec, "warnings": warnings}
    except DeckValidationError as exc:
        return {"status": "error", "message": str(exc)}


@mcp.tool()
async def create_presentation(spec_json: str, assets_json: str = "") -> dict:
    """Compile a DeckSpec JSON string into a 16:9 PDF presentation with previews.

    spec_json: JSON object with title, optional subtitle/author/language (ru|en),
    theme (research|talk|lecture), aspect "16:9", and non-empty slides array.
    assets_json (optional): JSON object mapping asset filenames to base64 data
    for image slides. Use list_presentation_templates for the schema summary.
    Returns deck_id, preview_url (open in browser), pdf_url, page_count, warnings.
    """
    try:
        assets = json.loads(assets_json) if assets_json.strip() else {}
        summary = await manager.create_deck(spec_json, assets)
        return {"status": "ok", **summary}
    except (DeckValidationError, RenderError, ValueError) as exc:
        return {"status": "error", "message": str(exc)}


@mcp.tool()
async def create_presentation_from_outline(
    markdown: str,
    title: str = "",
    theme: str = "research",
    language: str = "ru",
    author: str = "",
    assets_json: str = "",
) -> dict:
    """Create a PDF presentation from a Markdown outline or research report.

    Headings (#/##) create slide titles, bullet lists create bullet slides,
    Markdown pipe tables become table slides. title overrides deck title;
    theme is research|talk|lecture; language is ru|en.
    """
    try:
        spec = spec_from_outline(
            markdown,
            title=title,
            theme=theme,
            language=language,
            author=author,
        )
        assets = json.loads(assets_json) if assets_json.strip() else {}
        summary = await manager.create_deck(spec, assets)
        return {"status": "ok", **summary}
    except (DeckValidationError, RenderError, ValueError) as exc:
        return {"status": "error", "message": str(exc)}


@mcp.tool()
def get_presentation(deck_id: str) -> dict:
    """Get presentation metadata, preview URL, PDF URL and slide count."""
    deck = manager.get_deck(deck_id)
    if not deck:
        return {"status": "not_found", "message": "Presentation not found."}
    return {"status": "ok", **deck}


@mcp.tool()
def get_presentation_preview(deck_id: str) -> dict:
    """Get preview URL, PDF URL and slide preview image URLs."""
    deck = manager.get_deck(deck_id)
    if not deck:
        return {"status": "not_found", "message": "Presentation not found."}
    return {
        "status": "ok",
        "deck_id": deck["deck_id"],
        "title": deck["title"],
        "page_count": deck["page_count"],
        "preview_url": deck["preview_url"],
        "pdf_url": deck["pdf_url"],
        "slides": deck["slides"],
        "markdown_link": deck["markdown_link"],
    }


@mcp.tool()
async def compile_presentation(deck_id: str) -> dict:
    """Recompile a stored presentation deck from its saved spec."""
    try:
        summary = await manager.compile_presentation(deck_id)
        return {"status": "ok", **summary}
    except RenderError as exc:
        return {"status": "error", "message": str(exc)}
    except ValueError as exc:
        return {"status": "not_found", "message": str(exc)}


@mcp.tool()
def export_presentation(deck_id: str, format: str = "pdf") -> dict:
    """Return an export URL for a deck. Currently supports PDF."""
    deck = manager.get_deck(deck_id)
    if not deck:
        return {"status": "not_found", "message": "Presentation not found."}
    fmt = (format or "pdf").strip().lower()
    if fmt == "pdf":
        return {
            "status": "ok",
            "format": "pdf",
            "url": deck["pdf_url"],
            "preview_url": deck["preview_url"],
        }
    if fmt in ("typ", "typst"):
        return {
            "status": "ok",
            "format": "typst",
            "preview_url": deck["preview_url"],
            "message": "Typst source is available from the API route /api/decks/{id}/source",
        }
    return {
        "status": "error",
        "message": f"unsupported export format: {format}; available: pdf",
    }
