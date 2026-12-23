"""Environment configuration for research-mcp."""

import os
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)) or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)) or default)
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    value = _env(name, "1" if default else "0").lower()
    return value in ("1", "true", "yes", "on")


OWUI_BASE = _env("OWUI_BASE").rstrip("/")
LLM_BASE_URL = _env("LLM_BASE_URL") or (f"{OWUI_BASE}/api" if OWUI_BASE else "")
LLM_API_KEY = _env("LLM_API_KEY") or _env("OWUI_API_KEY")
LLM_MODEL = (
    _env("LLM_MODEL")
    or _env("FORCE_MODEL")
    or _env("ALIAS_MODEL")
    or "openwebui-agent"
)
LLM_FALLBACK_MODEL = _env("LLM_FALLBACK_MODEL") or _env("FALLBACK_MODEL")
LLM_TIMEOUT = _env_float("LLM_TIMEOUT", 90.0)
LLM_MAX_TOKENS = _env_int("LLM_MAX_TOKENS", 2200)
LLM_TEMPERATURE = _env_float("LLM_TEMPERATURE", 0.2)

API_KEY = _env("RESEARCH_MCP_API_KEY")
PORT = _env_int("PORT", 8600)
DATA_DIR = Path(_env("RESEARCH_DATA_DIR", "/app/data"))
JOBS_DIR = DATA_DIR / "jobs"

SEARXNG_URL = _env("SEARXNG_URL").rstrip("/")
SEARXNG_LANGUAGE = _env("SEARXNG_LANGUAGE", "all")
SEARCH_TIMEOUT = _env_float("RESEARCH_SEARCH_TIMEOUT", 12.0)
FETCH_TIMEOUT = _env_float("RESEARCH_FETCH_TIMEOUT", 15.0)
FETCH_MAX_BYTES = _env_int("RESEARCH_FETCH_MAX_BYTES", 2_000_000)
MAX_PAGE_CHARS = _env_int("RESEARCH_MAX_PAGE_CHARS", 12_000)
MAX_SOURCES = _env_int("RESEARCH_MAX_SOURCES", 10)
MAX_WEB_RESULTS = _env_int("RESEARCH_MAX_WEB_RESULTS", 5)
MAX_ACADEMIC_RESULTS = _env_int("RESEARCH_MAX_ACADEMIC_RESULTS", 8)
PLANNER_QUERIES = _env_int("RESEARCH_PLANNER_QUERIES", 4)
ALLOW_PRIVATE_FETCH = _env_bool("RESEARCH_ALLOW_PRIVATE_FETCH", False)

OPENALEX_MAILTO = _env("OPENALEX_MAILTO")
CROSSREF_MAILTO = _env("CROSSREF_MAILTO")
SEMANTIC_SCHOLAR_API_KEY = _env("SEMANTIC_SCHOLAR_API_KEY")
NCBI_API_KEY = _env("NCBI_API_KEY")
ACADEMIC_PROVIDERS = [
    item.strip().lower()
    for item in _env(
        "ACADEMIC_PROVIDERS",
        "openalex,semantic_scholar,crossref,europe_pmc,arxiv",
    ).split(",")
    if item.strip()
]
USER_AGENT = _env(
    "RESEARCH_USER_AGENT", "voice-assistant-research/0.1 (+self-hosted)"
)


class ConfigError(RuntimeError):
    """Raised when the service cannot start safely."""


def validate_config(environ=None) -> None:
    env = os.environ if environ is None else environ
    errors = []
    api_key = str(env.get("RESEARCH_MCP_API_KEY", "")).strip()
    if not api_key:
        errors.append("RESEARCH_MCP_API_KEY is required")
    elif api_key in {"change-me", "changeme", "secret"}:
        errors.append("RESEARCH_MCP_API_KEY must not use the default placeholder")

    llm_base = str(env.get("LLM_BASE_URL", "")).strip()
    if not llm_base:
        owui = str(env.get("OWUI_BASE", "")).strip().rstrip("/")
        llm_base = f"{owui}/api" if owui else ""
    llm_key = str(env.get("LLM_API_KEY", "")).strip() or str(
        env.get("OWUI_API_KEY", "")
    ).strip()
    if not llm_base:
        errors.append(
            "LLM_BASE_URL (or OWUI_BASE) is required for model synthesis"
        )
    if not llm_key:
        errors.append("LLM_API_KEY (or OWUI_API_KEY) is required")

    if errors:
        raise ConfigError("; ".join(errors))
