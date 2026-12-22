# assistant-mcp

Streamable HTTP MCP server with the voice assistant's personal and utility
tools.

## Package layout

`app.py` is a thin compatibility entry point for `assistant_mcp.server`. The
implementation is split into focused modules:

- `config.py` - environment parsing and startup validation
- `runtime.py` - shared FastMCP instance
- `ha.py` - Home Assistant REST/intent helpers
- `calendar_tools.py`, `todo_weather_tools.py`, `speaker_tools.py`,
  `reminders_tools.py`, `timers_alarms_tools.py`, `music_tools.py`,
  `news_tools.py` - MCP tool groups
- `server.py` - HTTP routes, Bearer auth and process entry point

## Tools

- Calendar (CalDAV/Nextcloud): `calendar_events`, `calendar_find`,
  `calendar_create`, `calendar_update`, `calendar_delete` - one calendar per
  configured user id.
- Shopping lists: `todo_add`, `todo_list`, `todo_remove` - HA todo entity per
  configured user id.
- Reminders: `reminder_set`, `reminder_list`, `reminder_cancel` - per-user
  ownership with cached reminder state.
- Timers and alarms via Home Assistant helpers.
- Weather and daily briefing.
- Speaker enrollment/profile helpers (`SPEAKER_USERS`,
  `SPEAKER_DISPLAY_NAMES`).
- Local music library search/playback through Home Assistant Music Assistant
  and optional Jellyfin sync, with transliteration/phonetic matching,
  original-over-remix preference and track-count release classification
  (`album`/EP >= 3, `maxi_single` = 2, `single` = 1).
- RSS news (`web_news`) and optional web search through OpenRouter.

## Configuration

All settings are read from environment variables; see the root `.env.example`.
Important groups:

- CalDAV: `CALDAV_URL`, `CALDAV_USERNAME`, `CALDAV_PASSWORD`,
  `CALENDAR_LABEL`, `CALENDAR_USER_MAP`, `CALENDAR_DEFAULT_USER`.
- Per-user lists/reminders: `TODO_USER_MAP`, `TODO_DEFAULT_USER`,
  `REMINDER_DEFAULT_USER`, `SPEAKER_USERS`.
- Music: `MUSIC_PLAYER`, `MUSIC_CONFIG_ENTRY`, `MUSIC_DB_DIR`,
  `MUSIC_ASSISTANT_URL`, `MUSIC_ASSISTANT_TOKEN`,
  `MUSIC_ASSISTANT_PROVIDER`, optional `JELLYFIN_URL`/credentials.
- News/search: `NEWS_FEEDS`, `NEWS_LIMIT`, `NEWS_TTL`, `OPENROUTER_API_KEY`.

`MUSIC_ASSISTANT_PROVIDER` and `JELLYFIN_WEBHOOK_SECRET` have no personal
defaults; set them in your private `.env`.

## Credentials

The process refuses to start when required credentials (`CALENDAR_MCP_API_KEY`,
`HA_TOKEN`, CalDAV settings) are missing or still use the `change-me`
placeholder. HTTP and Jellyfin webhook endpoints also fail closed when their
secrets are not configured.

## Notes

- `alarm-ring.flac` is not shipped in the repository. Provide a static sound
  file at `ALARM_SOUND_PATH` if you use the alarm playback route.
- The calendar/todo/reminder tools accept a `user` argument, but the bridge
  overwrites it with the authenticated speaker id for those tools. Do not
  expose this service directly to untrusted clients; protect it with
  `CALENDAR_MCP_API_KEY` / your internal network.
