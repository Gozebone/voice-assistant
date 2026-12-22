#!/bin/sh
set -eu

export TZ="${TZ:-Europe/Moscow}"
DATE="$(date +%F)"
LOG="${PRINT_LOG_FILE:-/data/logs/horizon.log}"
SUMMARY_DIR="${PRINT_SUMMARY_DIR:-/data/summaries}"
PRINT_DIR="${PRINT_OUTPUT_DIR:-/data/print}"
PRINT_QUEUE="${PRINT_QUEUE:-Printer}"
PRINT_MEDIA="${PRINT_MEDIA:-A4.Borderless}"
PRINT_COLOR_MODEL="${PRINT_COLOR_MODEL:-Gray}"
HORIZON_HOURS="${HORIZON_HOURS:-24}"

mkdir -p /data/logs "$PRINT_DIR" /data/state "$SUMMARY_DIR"

{
  echo "[$(date -Is)] horizon run start"
  cd /app
  /app/.venv/bin/horizon --data-dir /data --hours "$HORIZON_HOURS"
  SUMMARY="$SUMMARY_DIR/horizon-$DATE-ru.md"
  if [ ! -f "$SUMMARY" ]; then
    echo "[$(date -Is)] no Russian summary for $DATE"
    exit 1
  fi
  PDF="$PRINT_DIR/horizon-$DATE.pdf"
  /app/.venv/bin/python /app/render_print.py --input "$SUMMARY" --output "$PDF"
  if [ "${DRY_RUN:-0}" = "1" ]; then
    echo "[$(date -Is)] dry run: PDF ready at $PDF; print skipped"
    exit 0
  fi
  lp -d "$PRINT_QUEUE" \
    -o "media=$PRINT_MEDIA" \
    -o "ColorModel=$PRINT_COLOR_MODEL" \
    "$PDF"
  echo "[$(date -Is)] queued print $PDF"
} >> "$LOG" 2>&1
