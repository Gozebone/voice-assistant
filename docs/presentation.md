# Presentations

`presentation-mcp` turns structured specs or Markdown outlines into 16:9 PDF
slides using Typst and serves a browser preview UI.

## Decisions

- Primary output: **PDF** (with PNG page previews).
- Priority kinds: **research** and **technical lectures**.
- Themes: `research`, `talk`, `lecture`.
- Language: Russian-first, English supported (`language: "ru"|"en"`).
- Aspect ratio: 16:9 only.
- Preview UI: required — token-based slideshow page plus dashboard `/ui`.
- Open WebUI: register MCP server `presentation` and open the returned
  `preview_url` link directly from chat; the viewer needs no API key.

## DeckSpec

```json
{
  "title": "Vitamin D and respiratory infections",
  "subtitle": "Evidence review",
  "author": "Research assistant",
  "language": "ru",
  "theme": "research",
  "aspect": "16:9",
  "slides": [
    {"type": "title", "title": "...", "subtitle": "..."},
    {"type": "bullets", "title": "...", "bullets": ["...", "..."]},
    {"type": "evidence_table", "title": "Studies", "rows": [
      {"year": 2021, "title": "...", "study_design": "Review",
       "finding": "...", "citation_count": 276}
    ]},
    {"type": "references", "items": ["[1] ..."]}
  ]
}
```

Other slide types: `section`, `two_column`, `quote`, `image`, `table`,
`code`, `math` (Typst math, `#` forbidden), `closing`.

Images reference local asset filenames (`.png/.jpg/.svg/.webp/.gif`) supplied
via `assets_json` as base64 data.

## Workflow with research-mcp

1. Ask `research-mcp` for a report.
2. Pass the report Markdown to `create_presentation_from_outline` or ask the
   model to build a structured `DeckSpec` with a title slide, findings,
   evidence table, limitations and references.
3. Open the returned preview link in Open WebUI or the browser.
4. Download the PDF or view slides with arrow keys/fullscreen.

## Preview and UI

- `/ui` — dashboard with API key input, deck list, preview/PDF links,
  recompile/delete and create-from-Markdown form.
- `/preview/{deck_id}/{token}` — public token-protected viewer (slideshow,
  keyboard navigation, fullscreen, PDF download).
- Preview tokens are per-deck unguessable secrets; API endpoints still require
  the Bearer API key.

## Security

- Typst runs with `--root deck_dir`, `--ignore-system-fonts`,
  `--package-path` inside the deck directory and no external packages.
- Asset filenames are allowlisted; `#` is rejected in math formulas; deck IDs
  and artifact paths are validated against traversal.
- Compile timeout `TYPST_TIMEOUT`; container drops capabilities, uses
  `no-new-privileges`; output is stored under `./data/presentation-mcp`.

## Current limits

- PDF primary only; editable PPTX is a future backend (Phase 2).
- No chart generation/remote image fetching yet; local image assets can be
  supplied as base64.
- Preview viewer displays PNG page renders and PDF download; no WYSIWYG slide
  editing UI yet (Markdown outline creation + JSON spec via MCP/API).
