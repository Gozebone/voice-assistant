"""MCP tool wrappers for freeform Touying/Typst presentations."""

import json

from . import manager, mcp_app
from .config import TOUYING_THEMES, TOUYING_VERSION
from .renderer import RenderError
from .runtime import mcp


def _starter_example(theme: str) -> str:
    theme = (theme or "simple").strip().lower()
    if theme not in TOUYING_THEMES:
        raise ValueError(
            f"unknown theme {theme!r}; available: {', '.join(TOUYING_THEMES)}"
        )
    header = (
        f'#import "@preview/touying:{TOUYING_VERSION}": *\n'
        f"#import themes.{theme}: *\n"
    )
    config = (
        f"#show: {theme}-theme.with(\n"
        '  aspect-ratio: "16-9",\n'
        "  config-info(\n"
        "    title: [Заголовок презентации],\n"
        "    subtitle: [Подзаголовок],\n"
        "    author: [Автор],\n"
        "    date: datetime.today(),\n"
        "  ),\n"
        ")\n"
    )
    if theme == "simple":
        body = (
            "\n= Раздел\n"
            "== Первый слайд\n"
            "- Первый тезис\n"
            "- Второй тезис\n\n"
            "#pause\n\n"
            "Продолжение на следующем шаге.\n"
        )
    else:
        body = (
            "\n#title-slide()\n\n"
            "= Раздел\n"
            "== Первый слайд\n"
            "- Первый тезис\n"
            "- Второй тезис\n\n"
            "#pause\n\n"
            "Продолжение на следующем шаге.\n"
        )
    return header + config + body


def build_help(theme: str = "simple") -> dict:
    theme = (theme or "simple").strip().lower()
    if theme not in TOUYING_THEMES:
        raise ValueError(
            f"unknown theme {theme!r}; available: {', '.join(TOUYING_THEMES)}"
        )
    return {
        "output": "pdf + PNG previews via Typst 0.15.1",
        "page_size_16_9": 'Touying aspect-ratio: "16-9"',
        "touying_version": TOUYING_VERSION,
        "themes": list(TOUYING_THEMES),
        "selected_theme": theme,
        "fonts": [
            "Libertinus Serif",
            "New Computer Modern",
            "DejaVu Sans Mono",
        ],
        "rules": [
            f'Use Touying {TOUYING_VERSION}: #import "@preview/touying:{TOUYING_VERSION}": * and #import themes.<theme>: *',
            "Only the vendored Touying package is allowed; no other @preview/@local packages.",
            "Write complete freeform Typst/Touying source; custom themes are Typst functions/themes built on Touying.",
            'Use aspect-ratio: "16-9" for widescreen 16:9 output.',
            "Compile runs in an isolated deck root; syntax errors are returned so you can fix and retry.",
            'Images must be supplied via assets_json as base64 and referenced like #image("assets/name.svg", width: 80%).',
            "Touying built-in themes: simple, metropolis, dewdrop, university, aqua, stargazer.",
        ],
        "starter_example": _starter_example(theme),
    }


TYPST_HELP = build_help("simple")


def _error(exc: Exception) -> dict:
    return {"status": "error", "message": str(exc)}


@mcp.tool()
def get_presentation_help(theme: str = "simple") -> dict:
    """Get Touying theme list, starter example for a theme, and sandbox rules.

    theme: simple | metropolis | dewdrop | university | aqua | stargazer.
    """
    try:
        return {"status": "ok", **build_help(theme)}
    except ValueError as exc:
        return _error(exc)


@mcp.tool(meta=mcp_app.tool_meta())
async def create_presentation(
    typst_source: str, assets_json: str = "", title: str = ""
) -> dict:
    """Compile complete Typst/Touying slide source into a 16:9 PDF presentation.

    The model writes the full design freely using Touying 0.8.1 built-in themes
    (simple, metropolis, dewdrop, university, aqua, stargazer) or custom
    Touying themes/functions. Use get_presentation_help(theme=...) for the
    theme starter example and rules. assets_json optionally maps safe asset
    filenames (png/jpg/svg/webp/gif) to base64 data for #image("assets/...").
    Returns deck_id, preview_url, pdf_url, page_count and warnings. Typst
    compiler errors are returned so you can fix the source and retry. Clients
    supporting MCP Apps show the slides in an interactive inline viewer.
    """
    try:
        assets = json.loads(assets_json) if assets_json.strip() else {}
        summary = await manager.create_deck(typst_source, assets, title=title)
        return {"status": "ok", **summary}
    except (ValueError, RenderError, json.JSONDecodeError) as exc:
        return _error(exc)


@mcp.tool(meta=mcp_app.tool_meta())
def get_presentation(deck_id: str) -> dict:
    """Get presentation metadata, Typst source, slide count and preview URLs."""
    deck = manager.get_deck(deck_id)
    if not deck:
        return {"status": "not_found", "message": "Presentation not found."}
    return {"status": "ok", **deck}


@mcp.tool(meta=mcp_app.tool_meta())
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


@mcp.tool(meta=mcp_app.tool_meta())
async def compile_presentation(deck_id: str) -> dict:
    """Recompile a stored freeform Typst/Touying deck from its saved source."""
    try:
        summary = await manager.compile_presentation(deck_id)
        return {"status": "ok", **summary}
    except RenderError as exc:
        return _error(exc)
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
            "message": "Typst source is available from /api/decks/{id}/source",
        }
    return {"status": "error", "message": "unsupported export format; available: pdf"}


mcp_app.register()
