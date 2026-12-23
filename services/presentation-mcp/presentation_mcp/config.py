"""Environment configuration for presentation-mcp."""

import os
import shutil
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)) or default)
    except ValueError:
        return default


BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

API_KEY = _env("PRESENTATION_MCP_API_KEY")
PORT = _env_int("PORT", 8600)
DATA_DIR = Path(_env("PRESENTATION_DATA_DIR", "/app/data"))
DECKS_DIR = DATA_DIR / "decks"
TYPST_BIN = _env("TYPST_BIN", "typst")
TYPST_TIMEOUT = _env_int("TYPST_TIMEOUT", 45)
PACKAGE_PATH = Path(
    _env("TYPST_PACKAGE_PATH", str(BASE_DIR.parent / "packages"))
)
TOUYING_VERSION = "0.8.1"
TOUYING_THEMES = (
    "simple",
    "metropolis",
    "dewdrop",
    "university",
    "aqua",
    "stargazer",
)
PUBLIC_BASE_URL = _env("PRESENTATION_PUBLIC_BASE_URL", "http://localhost:8602").rstrip("/")
MAX_ASSET_BYTES = _env_int("PRESENTATION_MAX_ASSET_BYTES", 5_000_000)
MAX_TOTAL_ASSET_BYTES = _env_int("PRESENTATION_MAX_TOTAL_ASSET_BYTES", 20_000_000)


class ConfigError(RuntimeError):
    """Raised when the service cannot start safely."""


def validate_config(environ=None) -> None:
    env = os.environ if environ is None else environ
    errors = []
    api_key = str(env.get("PRESENTATION_MCP_API_KEY", "")).strip()
    if not api_key:
        errors.append("PRESENTATION_MCP_API_KEY is required")
    elif api_key in {"change-me", "changeme", "secret"}:
        errors.append("PRESENTATION_MCP_API_KEY must not use the default placeholder")
    typst_bin = str(env.get("TYPST_BIN", "typst")).strip() or "typst"
    if not (shutil.which(typst_bin) or Path(typst_bin).is_file()):
        errors.append(f"Typst binary not found: {typst_bin}")
    if errors:
        raise ConfigError("; ".join(errors))
