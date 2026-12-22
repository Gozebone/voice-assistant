# Actions and bindings

Action nodes are the only place with side effects. `POST /admin/api/test`
previews them without executing.

## Action types

- `mcp_call`: call a tool on an MCP server (`home-assistant` or `assistant`).
  Supports response path, status mapping, success/not-found templates and
  missing reply.
- `ha_service`: call a Home Assistant service/domain/entity.
- `http_json`: POST JSON to a whitelisted endpoint (`print`). The `print`
  endpoint uses `PRINT_TRIGGER_URL` and optional `PRINT_TRIGGER_TOKEN`; it is
  disabled cleanly when no URL is configured.
- `local`: run a built-in local handler (`repeat`, `stop`, `device`, `alarm`).
- `reply`: return spoken text without an external call.

## Bindings

Bindings may be:

- literal values;
- `{"field": "name"}` from parsed fields;
- `{"config": "key"}` from rule params;
- `{"selector": "name"}` from built-in selectors such as
  `current_user`, `duration_seconds`, `timer_name`, `latest_music_kind`,
  `music_target`, `volume_level`;
- extractors/transforms (`hours`, `minutes`, `seconds`, etc.);
- `optional: true` to omit missing values.

## `current_user` routing

The `current_user` selector returns the authenticated speaker id. It is used
only by calendar, shopping-list and reminder actions. The bridge refuses those
requests when the speaker is unknown and overwrites the `user` argument in
`calendar_*`, `todo_*` and `reminder_*` tool calls with the authenticated id.
Music, timers and alarms do not receive user routing; guests still cannot ask
for playlists/likes because the bridge rejects personal requests for unknown
speakers.

## Print safety

`print_news` sends only a trigger to the optional Horizon wrapper. The wrapper
is responsible for digest generation and PDF cleanup; `render_print.py`
removes link blocks, `Ссылки` sections and URLs before printing.
