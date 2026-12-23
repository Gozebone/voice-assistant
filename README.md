# Self-hosted Russian voice assistant

A pet project for a self-hosted Russian voice assistant built around an
editable typed intent graph and a small parser-combinator library. It uses
pluggable open services instead of a single vendor cloud:

- **Voice / STT**: Home Assistant Assist with a local Whisper/Wyoming
  recognizer.
- **TTS**: Silero TTS service with the Russian text-normalization patch in
  `services/tts-normalizer`.
- **LLM**: your local Open WebUI instance (or any OpenAI-compatible endpoint it
  proxies), plus optional direct model routing.
- **Devices, music, timers, alarms**: Home Assistant and Music Assistant.
- **Calendar, lists, reminders, news, weather**: `assistant-mcp`.
- **Optional printing**: a sanitized Horizon wrapper in
  `integrations/horizon-print`.

No Yandex services are used for voice, STT, TTS, LLM, news, alarms or printing.

## Highlights

- **Editable intent graph**: every local intent is a typed DAG of parser,
  router, action and reply nodes. Edit it in the browser admin UI with
  structured forms, JSON fallback, dry-run preview and a whole-flow view.
- **Parser combinators**: reusable parser programs in `data/parsers.json`
  (sequence, choice, repeat, optional, literals, regex, lexicons, numbers,
  durations, references) with a library shared between rules.
- **Russian first**: Russian speech commands; English is only expected for
  artist/track/album names and queries.
- **Guest safety**: per-user routing is applied only to calendar, shopping
  lists and reminders. Guests cannot read or change personal data, playlists
  or likes. The bridge rejects personal requests when the speaker is unknown
  and injects the authenticated user into those MCP tools server-side.
- **Music matching without artist aliases**: general Cyrillic/Latin
  transliteration and phonetic matching instead of per-artist alias tables.
- **Release rules**: album/EP = 3+ tracks, maxi-single = 2 tracks, single = 1
  track. Short releases are never skipped.
- **Original over remix**: originals are preferred unless the user explicitly
  asks for a remix/live/acoustic/etc. version.
- **Clean printed news**: the Horizon print wrapper strips links, references,
  the `Ссылки` block and raw URLs before rendering the PDF.
- **No emoji in the Voice Admin menu**: the admin UI uses plain text labels.

## Repository layout

```text
.
├── compose.yaml                     # ha-bridge + assistant-mcp
├── .env.example                     # all configuration keys, no secrets
├── config/users.example.json        # optional private user mapping
├── services/
│   ├── ha-bridge/                   # FastAPI bridge, graph engine, admin UI
│   │   ├── app/{config,engine,main}.py
│   │   ├── config/default_{rules,parsers}.json
│   │   ├── static/{admin.html,cytoscape.min.js}
│   │   └── tests/
│   ├── assistant-mcp/               # calendar, lists, reminders, music, news
│   ├── research-mcp/                # self-hosted deep research + scholarly evidence
│   ├── presentation-mcp/            # Typst PDF presentations + browser preview UI
│   └── tts-normalizer/              # Silero TTS normalization overlay
├── integrations/horizon-print/      # optional print scheduler + PDF cleanup
├── docs/                            # architecture and editor/action docs
├── examples/                        # per-service env snippets
├── scripts/                         # helper utilities
└── tests/                           # sanitizer, policy and print tests
```

## Quick start

1. Copy the environment template and fill in private values:

   ```sh
   cp .env.example .env
   ```

   At minimum set `BRIDGE_API_KEY`, `ASSISTANT_MCP_KEY`,
   `CALENDAR_MCP_API_KEY`, Home Assistant/CalDAV credentials, and either
   `USERS_JSON` or `USERS_FILE` (pointing to a private copy of
   `config/users.example.json`).

2. Prepare data directories:

   ```sh
   mkdir -p data/ha-bridge data/assistant-mcp/cache data/wyoming/speaker \
            data/music-assistant/data
   ```

3. Start the services:

   ```sh
   docker compose up -d --build
   ```

   Open WebUI, Home Assistant, Music Assistant, the voice satellite and the
   Silero TTS container are external dependencies and are intentionally not
   bundled. See `docs/deployment.md` for wiring them and for the TTS overlay.

4. Open the bridge admin UI at `http://<host>:8099/admin`. Enter the bridge key
   in the `Bridge key` field and load the rules. The same key authorizes the
   `Authorization: Bearer <BRIDGE_API_KEY>` header for OpenAI-compatible
   `/v1/*` requests and `/admin/api/*`.

## Configuration

Every deployment-specific value lives in environment variables or JSON files:

- `services/ha-bridge/app/config.py` - bridge and upstream settings, user
  aliases (`USERS_JSON` / `USERS_FILE`), MCP endpoints, TTS/speaker entities.
- `services/ha-bridge/config/default_rules.json` - default intent graph.
- `services/ha-bridge/config/default_parsers.json` - default parser library.
- `services/assistant-mcp/app.py` - CalDAV/HA/Music Assistant/OpenRouter/news
  settings and per-user calendar/todo mappings.
- `.env.example` - documented list of all supported keys.
- `config/users.example.json` - generic example of the private user map.

Persisted rules and parsers are written to
`data/ha-bridge/{intents.json,parsers.json}` and override the defaults. The
default files in the repository contain no personal names, domains or tokens.

## Tests

Useful checks that never call print or audio endpoints:

```sh
make test
make compile
```

`tests/test_sanitized.py` guards the repository against personal markers,
committed `.env` files and backups. `tests/test_bridge_policy.py` covers guest
tool restrictions and per-user injection. `tests/test_horizon_print.py` checks
the printed-news cleanup rules.

## Documentation

- [Architecture](docs/architecture.md)
- [Graph editor](docs/graph-editor.md)
- [Parser combinators](docs/parser-combinators.md)
- [Actions and bindings](docs/actions.md)
- [Deployment](docs/deployment.md)
- [Research](docs/research.md)
- [Presentations](docs/presentation.md)
