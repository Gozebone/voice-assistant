# Deployment

## Prerequisites

- Docker + Compose.
- Home Assistant with Assist, the Home Assistant MCP integration and
  Music Assistant (if music is used).
- Open WebUI reachable from `ha-bridge`.
- A CalDAV server (Nextcloud recommended) for `assistant-mcp`.
- Silero TTS service; optionally the normalization overlay in
  `services/tts-normalizer`.
- A voice satellite / STT pipeline that passes `[[user:<id>]]` markers for
  recognized speakers and calls the bridge as an OpenAI-compatible backend.

## Steps

1. `cp .env.example .env` and fill in your private values. Keep `.env` out of
   version control.
2. Create a private user map (either inline `USERS_JSON` or a file mounted at
   `/app/users.json` with `USERS_FILE=/app/users.json`). Use the same user ids
   in `CALENDAR_USER_MAP`, `TODO_USER_MAP`, `SPEAKER_USERS` and
   `SPEAKER_DISPLAY_NAMES`.
3. Create the volume directories from the README.
4. Start the bridge and MCP service:

   ```sh
   docker compose up -d --build
   ```

5. Configure Home Assistant / Open WebUI to call
   `http://ha-bridge:8099/v1` with `Authorization: Bearer <BRIDGE_API_KEY>`.
   Configure `ha-bridge` to use `http://assistant-mcp:8600/mcp` with
   `ASSISTANT_MCP_KEY` matching `CALENDAR_MCP_API_KEY`.
6. If music sync from Jellyfin is wanted, mount the Music Assistant data
   directory read-only, set `MUSIC_ASSISTANT_URL`, `MUSIC_ASSISTANT_TOKEN`,
   `MUSIC_ASSISTANT_PROVIDER`, and optionally `JELLYFIN_URL` credentials.
7. If alarms use the sound route, place a static `alarm-ring.flac` on the
   mounted path and set `ALARM_SOUND_PATH`.
8. Run `make test` and `make compile` locally before deploying changes.

## Updating a deployment

When the deployment directory is a Git checkout, update it with:

```sh
git pull --ff-only
docker compose up -d --build
```

Never commit `.env`, `compose.override.yaml`, private user files or runtime
`data/` files. Keep them untracked on the host.

## Reverse proxy and security

- Terminate HTTPS in front of `ha-bridge` (`8099`) and set a strong
  `BRIDGE_API_KEY`.
- Do not expose `assistant-mcp` (`8600`) publicly; it trusts the bridge to
  inject user ids for personal tools.
- The admin UI stores the bridge key in browser local storage; use HTTPS.
- Rotate any token/password that was ever committed or shared.

## Silero TTS overlay

Use `services/tts-normalizer/compose.example.yaml` as a template. Mount the
model and audio directories from your host, and mount
`services/tts-normalizer/app/{normalizer.py,handlers.py}` over the image's app
files. Keep the service on your internal network; `ha-bridge` reaches it
through Home Assistant's TTS entity.

## Optional Horizon print

See `integrations/horizon-print/README.md`. Set `PRINT_TRIGGER_URL` and
`PRINT_TRIGGER_TOKEN` in `.env`; if unset, the `print_news` rule replies that
printing is not configured.
