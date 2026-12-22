"""Small HTTP + schedule wrapper around the Horizon news digest generator.

It triggers a dry-run or real print on demand and prints once every morning.
The wrapper contains no deployment-specific printer or news configuration.
"""

import json
import os
import subprocess
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.environ.get("TZ", "Europe/Moscow"))
STATE = Path(os.environ.get("PRINT_STATE_FILE", "/data/state/last_run"))
LAST_SUCCESS = Path(
    os.environ.get("PRINT_LAST_SUCCESS_FILE", "/data/state/last_success")
)
LOG = Path(os.environ.get("PRINT_LOG_FILE", "/data/logs/horizon.log"))
RUN_SCRIPT = os.environ.get("PRINT_RUN_SCRIPT", "/app/run.sh")
PORT = int(os.environ.get("PRINT_TRIGGER_PORT", "8610"))
TOKEN = os.environ.get("PRINT_TRIGGER_TOKEN", "")
SCHEDULE_HOUR = int(os.environ.get("PRINT_SCHEDULE_HOUR", "8"))
SCHEDULE_MINUTE_WINDOW = int(os.environ.get("PRINT_SCHEDULE_MINUTE_WINDOW", "30"))

state_lock = threading.Lock()
state = {
    "running": False,
    "reason": "",
    "started_at": "",
    "last_code": None,
    "finished_at": "",
}


def now_iso() -> str:
    return datetime.now(TZ).isoformat()


def today() -> str:
    return datetime.now(TZ).date().isoformat()


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value + "\n", encoding="utf-8")


def log_line(message: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(f"[{now_iso()}] {message}\n")


def execute(reason: str, dry_run: bool) -> int:
    env = os.environ.copy()
    if dry_run:
        env["DRY_RUN"] = "1"
    log_line(f"run start reason={reason} dry_run={dry_run}")
    code = subprocess.run([RUN_SCRIPT], env=env, check=False).returncode
    with state_lock:
        state["running"] = False
        state["last_code"] = code
        state["finished_at"] = now_iso()
    log_line(f"run finish reason={reason} exit={code}")
    if code == 0 and not dry_run:
        write_text(LAST_SUCCESS, today())
    return code


def start_async(reason: str, dry_run: bool = False) -> bool:
    with state_lock:
        if state["running"]:
            return False
        state["running"] = True
        state["reason"] = reason
        state["started_at"] = now_iso()
        state["last_code"] = None
        state["finished_at"] = ""
    threading.Thread(
        target=execute, args=(reason, dry_run), daemon=True
    ).start()
    return True


def run_sync(reason: str, dry_run: bool = False):
    with state_lock:
        if state["running"]:
            return None
        state["running"] = True
        state["reason"] = reason
        state["started_at"] = now_iso()
        state["last_code"] = None
        state["finished_at"] = ""
    return execute(reason, dry_run)


class Handler(BaseHTTPRequestHandler):
    server_version = "HorizonPrint/1.0"

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.rstrip("/") in ("/health", "/status"):
            with state_lock:
                payload = {"ok": True, "token_configured": bool(TOKEN), **state}
            self._json(200, payload)
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:
        if self.path.rstrip("/") != "/print":
            self._json(404, {"ok": False, "error": "not found"})
            return
        if not TOKEN or self.headers.get("X-Print-Token", "") != TOKEN:
            self._json(401, {"ok": False, "error": "unauthorized"})
            return
        length = int(self.headers.get("Content-Length", "0") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            body = {}
        dry_run = bool(body.get("dry_run"))
        started = start_async("voice" if not dry_run else "voice-dry", dry_run)
        self._json(
            200,
            {
                "ok": True,
                "status": "started" if started else "already_running",
                "dry_run": dry_run,
            },
        )

    def log_message(self, fmt: str, *args) -> None:
        print(f"print-trigger {self.address_string()} {fmt % args}", flush=True)


def start_http() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"print trigger listening on 0.0.0.0:{PORT}", flush=True)


def main() -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    start_http()
    while True:
        now = datetime.now(TZ)
        in_window = (
            now.hour == SCHEDULE_HOUR and now.minute < SCHEDULE_MINUTE_WINDOW
        )
        if in_window and read_text(STATE) != today():
            if read_text(LAST_SUCCESS) == today():
                write_text(STATE, today())
                log_line("scheduler skipped: already printed today")
                time.sleep(120)
                continue
            code = run_sync("scheduled", dry_run=False)
            if code is None:
                log_line("scheduler skipped: another run is active")
                time.sleep(300)
                continue
            if code == 0:
                write_text(STATE, today())
                time.sleep(120)
            else:
                log_line(f"scheduler run failed exit={code}; will retry")
                time.sleep(300)
            continue
        time.sleep(20)


if __name__ == "__main__":
    main()
