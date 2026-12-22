# Optional Horizon print wrapper

This directory is an optional integration for printing a daily news digest
with the upstream Horizon digest generator in a Markdown -> PDF -> CUPS flow.
It is not required for the voice assistant core.

The wrapper:

- exposes `POST /print` with the `X-Print-Token` header (matching
  `PRINT_TRIGGER_TOKEN` in `ha-bridge`);
- runs the digest and PDF render in the background and reports status on
  `GET /health` and `GET /status`;
- schedules one print per day at `PRINT_SCHEDULE_HOUR` in `TZ`;
- strips `<details>` reference blocks, the `Ссылки` / `Источники` /
  `References` section, Markdown/HTML links, raw URLs and numeric citation
  markers before rendering;
- has no hard-coded printer model, queue, news feeds or personal data.

## Files

- `scheduler.py` - HTTP trigger and daily scheduler.
- `render_print.py` - Markdown cleanup and WeasyPrint PDF rendering.
- `run.sh` - invokes Horizon, renders the PDF and sends it to CUPS.

## Environment

Configure these on the container side (see the root `.env.example`):

| Variable | Default | Purpose |
| --- | --- | --- |
| `PRINT_TRIGGER_PORT` | `8610` | HTTP port for `ha-bridge` |
| `PRINT_TRIGGER_TOKEN` | empty | Shared secret for `POST /print` |
| `TZ` | `Europe/Moscow` | Scheduler timezone |
| `PRINT_SCHEDULE_HOUR` | `8` | Daily print hour |
| `PRINT_QUEUE` | `Printer` | CUPS queue name |
| `PRINT_MEDIA` | `A4.Borderless` | CUPS media option |
| `PRINT_COLOR_MODEL` | `Gray` | CUPS color mode |
| `HORIZON_HOURS` | `24` | Digest window |

## Wiring

Place the wrapper files in the Horizon image at `/app` (the upstream image is
responsible for Horizon itself and its virtualenv), install
`weasyprint` into `/app/.venv`, mount `/data`, `/data/logs` and `/data/print`,
and configure a CUPS client/queue. Set `PRINT_TRIGGER_URL` in `ha-bridge` to
`http://horizon-print:8610/print` and use the same token on both sides.

`run.sh` intentionally defaults to a neutral queue name. Set `PRINT_QUEUE` to
your real CUPS queue name.
