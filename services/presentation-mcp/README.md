# presentation-mcp

Self-hosted freeform Typst/Touying presentation studio: complete Typst/Touying
source → 16:9 PDF slides + PNG previews + browser viewer.

## Engine

- **Typst 0.15.1**
- **Touying 0.8.1** (`@preview/touying:0.8.1`) with built-in themes:
  `simple`, `metropolis`, `dewdrop`, `university`, `aqua`, `stargazer`
- Touying dependencies (`uniwarn:0.1.1`) are vendored under `packages/` so
  compilation is offline and deterministic.
- No preset slide layout templates: the agent writes complete Typst/Touying
  source and can define custom themes/functions on top of Touying.
- Russian-first/English content; fonts: Libertinus Serif, New Computer Modern
  (Cyrillic-capable), DejaVu Sans Mono.
- Images: base64 JSON assets (safe filenames, size limits) referenced as
  `#image("assets/name.svg", width: 80%)`.

## MCP tools

- `get_presentation_help(theme="simple")` — Touying theme list, starter example
  for the chosen theme, fonts and sandbox rules.
- `create_presentation(typst_source, assets_json="", title="")` — compile and
  return `deck_id`, `preview_url`, `pdf_url`, `page_count`, warnings.
- `get_presentation(deck_id)`
- `get_presentation_preview(deck_id)`
- `compile_presentation(deck_id)`
- `export_presentation(deck_id, format="pdf")`

Compilation errors are returned verbatim so the agent can fix the Typst source
and retry.

## HTTP API

Protected routes require `Authorization: Bearer $PRESENTATION_MCP_API_KEY`:

- `GET /api/help?theme=simple`
- `POST /api/decks` — `{typst_source, assets?, title?}`
- `GET /api/decks` / `GET /api/decks/{id}` / `DELETE /api/decks/{id}`
- `POST /api/decks/{id}/compile`
- `GET /api/decks/{id}/pdf` / `source` / `slides/{name}`
- `GET /health`

Public token-based preview:

- `GET /preview/{deck_id}/{token}` — viewer UI
- `GET /preview/{deck_id}/{token}/meta`
- `GET /preview/{deck_id}/{token}/slides/slide-N.png`
- `GET /preview/{deck_id}/{token}/deck.pdf`

Dashboard UI: `/ui` (key input, deck list, preview/PDF links, theme starter
insert, raw Typst source create form).

## Touying starter example

```typst
#import "@preview/touying:0.8.1": *
#import themes.metropolis: *

#show: metropolis-theme.with(
  aspect-ratio: "16-9",
  config-info(
    title: [Заголовок],
    subtitle: [Подзаголовок],
    author: [Автор],
    date: datetime.today(),
  ),
)

#title-slide()

= Раздел
== Слайд
- Первый тезис
- Второй тезис
```

## Security

- Only the vendored `@preview/touying:0.8.1` package is allowed; any other
  `@preview/@local` import is rejected before compile.
- Typst runs with `--root deck_dir`, `--ignore-system-fonts`,
  `--package-path /app/packages`, no external packages, compile timeout, and
  empty HOME/cache.
- Asset filenames/paths are validated; deck IDs and artifact paths are checked
  for traversal; container drops capabilities and uses `no-new-privileges`.
