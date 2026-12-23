# presentation-mcp

Self-hosted Typst presentation studio: structured deck JSON or Markdown/report
outline → 16:9 PDF slides + PNG previews + browser viewer.

## Features

- **Themes**: `research`, `talk`, `lecture`.
- **Russian first, English supported** (`language: ru|en`).
- **16:9 PDF output** via Typst with embedded fonts (Cyrillic supports
  included), no LaTeX/office toolchain needed.
- **Slide types**: `title`, `section`, `bullets`, `two_column`, `quote`,
  `image`, `table`, `evidence_table`, `code`, `math`, `references`,
  `closing`.
- **Preview UI**: token-protected public preview link with keyboard/page
  controls, plus a dashboard at `/ui` for listing/recompiling decks.
- **MCP tools** for Open WebUI and **HTTP API** for scripts/UI.
- **Image assets** passed as base64 JSON (safe filenames, size limits).
- Compiles in an isolated container with fixed Typst root, no system fonts,
  no external Typst packages, timeout and resource limits.

## Quick model-agnostic workflow

1. `list_presentation_templates` / `GET /api/templates`
2. `validate_presentation(spec_json)` if you want a dry check.
3. `create_presentation(spec_json, assets_json)` or
   `create_presentation_from_outline(markdown, title, theme, language)`.
4. Open the returned `preview_url` in a browser, or click `markdown_link`.
5. Use `compile_presentation(deck_id)` after editing stored spec, or delete via
   API/UI.

## MCP tools

- `list_presentation_templates`
- `validate_presentation`
- `create_presentation`
- `create_presentation_from_outline`
- `get_presentation`
- `get_presentation_preview`
- `compile_presentation`
- `export_presentation` (PDF/Typst source)

## HTTP API

Protected routes require `Authorization: Bearer $PRESENTATION_MCP_API_KEY`:

- `POST /api/decks` — create/compile `{spec, assets?}`
- `POST /api/decks/from-outline` — create from Markdown/report
- `POST /api/decks/validate`
- `GET /api/decks` / `GET /api/decks/{id}` / `DELETE /api/decks/{id}`
- `POST /api/decks/{id}/compile`
- `GET /api/decks/{id}/pdf` / `source` / `slides/{name}`
- `GET /health`

Public token-based preview:

- `GET /preview/{deck_id}/{token}` — viewer UI
- `GET /preview/{deck_id}/{token}/meta`
- `GET /preview/{deck_id}/{token}/slides/slide-N.png`
- `GET /preview/{deck_id}/{token}/deck.pdf`

Dashboard UI: `/ui`.
