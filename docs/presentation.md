# Presentations

`presentation-mcp` turns complete freeform Typst/Touying source into 16:9 PDF
slides, PNG page previews and a token-based browser viewer.

## Decisions

- Primary output: **PDF** with PNG previews.
- Priority: **research** and **technical lectures**; Russian-first with English.
- **No preset slide templates**: the agent writes full Typst/Touying source.
- Engine: **Typst 0.15.1** + **Touying 0.8.1**.
- Built-in Touying themes users/agents can choose:
  `simple`, `metropolis`, `dewdrop`, `university`, `aqua`, `stargazer`.
- Custom themes/functions can be written directly in Typst on top of Touying.
- Aspect ratio: `aspect-ratio: "16-9"`.

## Workflow

1. `get_presentation_help(theme=...)` returns the theme list, a starter example
   for the selected Touying theme and sandbox rules.
2. The agent/user writes complete `typst_source` (using Touying theme or custom
   style) and optionally `assets_json` with base64 images.
3. `create_presentation(typst_source, assets_json, title)` compiles via Typst.
4. If compilation fails, the Typst error is returned so the agent can fix and
   retry.
5. Open `preview_url` (token-protected viewer, no API key needed) or `/ui`.

Example:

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

## Touying themes and custom themes

Available built-in themes are listed by `GET /api/help?theme=...` and
`get_presentation_help`. The UI dashboard has a theme selector that inserts a
working starter snippet for that theme; the user/agent can then edit the source
freely. Custom themes can be defined using Touying theme functions/config
helpers (`config-info`, `config-page`, `config-colors`, `slide`, etc.) or by
wrapping a built-in theme with `.with(...)` overrides.

## Vendored packages

Touying `0.8.1` and its dependency `uniwarn 0.1.1` are vendored under
`services/presentation-mcp/packages/preview/` (MIT licenses included in their
directories). Only `@preview/touying:0.8.1` is allowed in user source; any other
`@preview/@local` import is rejected. Typst compiles with
`--package-path /app/packages`, `--ignore-system-fonts`, fixed `--root`, no
network package resolution and a compile timeout.

## Preview and UI

- `/ui` — dashboard with API key input, deck list, preview/PDF links,
  recompile/delete, Touying theme selector + starter insert, raw Typst create
  form.
- `/preview/{deck_id}/{token}` — public token-protected viewer with keyboard
  navigation, fullscreen and PDF download.
- MCP Apps: `ui://presentation/deck-viewer.html` (`text/html;profile=mcp-app`)
  renders the slides inline in MCP Apps clients such as LibreChat
  (`mcpSettings.apps: true`). The resource embeds the vendored
  `@modelcontextprotocol/ext-apps` 1.7.5 browser bundle (Apache-2.0) and
  declares its CSP against the origin of `PRESENTATION_PUBLIC_BASE_URL`.
- `PRESENTATION_PUBLIC_BASE_URL` should be the public HTTPS origin
  (e.g. `https://presentation.example.com`) so the inline viewer and preview
  links work inside an HTTPS chat UI.
- API endpoints remain protected with Bearer auth; preview tokens are
  per-deck unguessable secrets.

## Current limits

- PDF primary only; editable PPTX is not implemented.
- No chart/remote image generation; images are provided as base64 assets.
- Only Touying package is vendored; other Typst packages (cetz, fletcher, etc.)
  are not available unless added to `packages/` and allowlist.
- Compilation errors/overflow are the agent's responsibility; compile errors are
  returned for repair.
