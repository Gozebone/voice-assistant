# ha-bridge

FastAPI bridge between Home Assistant Assist (OpenAI-compatible client),
Open WebUI, MCP tools and the local intent graph.

## Modules

- `app/config.py` - environment and JSON-file configuration; user aliases.
- `app/engine.py` - parser combinators, rule normalization, graph execution,
  action/binding runtime, MCP/HA/Open WebUI helpers and dry-run previews.
- `app/main.py` - HTTP API (`/health`, `/admin`, `/admin/api/*`, `/v1/models`,
  `/v1/chat/completions`) and speaker marker handling.
- `config/default_rules.json` - default rule graphs.
- `config/default_parsers.json` - default parser library.
- `static/admin.html` - graph editor (Cytoscape), structured node editor and
  dry-run tester. Labels are plain text; no emoji are used.

## API

| Endpoint | Auth | Purpose |
| --- | --- | --- |
| `GET /health` | no | Liveness and configured tool ids |
| `GET /admin` | UI | Visual rule/parser editor |
| `GET/PUT /admin/api/rules` | Bearer | Read/save rule graphs |
| `GET/PUT /admin/api/parsers` | Bearer | Read/save parser programs |
| `POST /admin/api/reload` | Bearer | Reload rules from disk |
| `POST /admin/api/test` | Bearer | Dry-run match/parse/action preview |
| `GET /v1/models` | Bearer | Proxy Open WebUI models |
| `POST /v1/chat/completions` | Bearer | Local rules + LLM/tool fallback |

## Persistence

`INTENTS_FILE` and `PARSERS_FILE` default to `/app/data/*.json`. If absent,
the built-in defaults from `config/` are used and the admin API reports
`defaults: true`. Saving from the admin UI writes the live files.

## Safety boundaries

- The bridge requires `BRIDGE_API_KEY` when configured and strips voice speaker
  markers (`[[user:<id>]]`) before matching or forwarding text.
- Unknown speakers are blocked from personal requests and personal MCP tools
  (`calendar_*`, `todo_*`, `reminder_*`). The user id is injected from the
  authenticated speaker marker, never trusted from model arguments.
- Music search uses library-only Music Assistant search and runs locally; no
  external music APIs are used.
