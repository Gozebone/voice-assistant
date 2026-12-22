# Architecture

```text
Voice satellite / Home Assistant Assist
                  │  OpenAI-compatible /v1/chat/completions
                  ▼
            ┌───────────┐        REST / MCP        ┌──────────────┐
            │ ha-bridge │◄──────────────────────►│ assistant-mcp│
            │           │                        │ caldav/todo  │
            │  rules    │                        │ reminders    │
            │  parsers  │                        │ music/news   │
            │  admin UI │                        └──────┬───────┘
            └─────┬─────┘                               │
                  │ MCP / REST                           │ HA REST
                  ▼                                      ▼
        Home Assistant / Open WebUI            Music Assistant / CalDAV
```

## Request flow in `ha-bridge`

1. `POST /v1/chat/completions` authenticates with `BRIDGE_API_KEY`.
2. A speaker marker such as `[[user:user1]]` is extracted from the latest user
   message. It is removed from conversation text and sets `CURRENT_USER`;
   absent or unknown markers set `CURRENT_USER = "unknown"`.
3. Speaker voice-enrollment commands are handled locally.
4. Unknown users are rejected early for personal requests (calendar, lists,
   reminders, playlists, likes) with a fixed Russian refusal.
5. Local intent rules are matched by priority. Each rule is a typed DAG
   normalized and validated on load. Parser nodes fill fields, routers select
   branches, action nodes call MCP/Home Assistant/HTTP/local handlers and reply
   nodes produce spoken text.
6. If no local rule returns a reply, the bridge forwards the request to Open
   WebUI in native or legacy tool mode. Tool calls are routed through the same
   MCP servers; user-specific tools receive the authenticated user id from the
   bridge.
7. Responses are cleaned of Markdown, URLs, tool markup and citation markers
   before returning to TTS.

## Configuration boundaries

- `services/ha-bridge/app/config.py`: environment-driven bridge config, model
  aliases, Home Assistant/MCP endpoints, generic user table.
- `services/ha-bridge/config/default_*.json`: shipped rule graphs and parser
  programs. Live overrides live in `data/ha-bridge/`.
- `services/assistant-mcp/app.py`: environment-driven personal integrations.
  Per-user calendar and todo entity maps are JSON env values, never hard-coded
  personal names.
- `integrations/horizon-print/`: optional scheduler/PDF cleanup overlay with
  printer queue and credentials supplied via environment.

## Trust boundaries

- `ha-bridge` is the only service that maps a speaker to a user. The LLM never
  chooses the user id for personal tools.
- `assistant-mcp` is an internal service protected by an API key; it should not
  be exposed directly to guests.
- Home Assistant / Music Assistant / Open WebUI credentials stay in private
  environment files.
