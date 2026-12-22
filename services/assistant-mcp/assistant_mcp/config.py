"""Environment configuration for assistant-mcp.

Deployment-specific values live in environment variables. Secrets are never
hard-coded; invalid JSON mappings fail closed at import time.
"""

import json
import os
from zoneinfo import ZoneInfo


def _json_object_env(name: str, default: str) -> dict:
    raw = os.environ.get(name, default)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{name} must be valid JSON: {exc}") from exc
    if not isinstance(value, dict) or not value:
        raise ValueError(f"{name} must be a non-empty JSON object")
    return value


TZ = ZoneInfo(os.environ.get("CALENDAR_TZ", "Europe/Moscow"))
_caldav_url = os.environ.get("CALDAV_URL", "").rstrip("/")
CALDAV_URL = f"{_caldav_url}/" if _caldav_url else ""
CALDAV_USERNAME = os.environ.get("CALDAV_USERNAME", "")
CALDAV_PASSWORD = os.environ.get("CALDAV_PASSWORD", "")
CALENDAR_LABEL = os.environ.get("CALENDAR_LABEL", "assistant")
CALENDAR_USER_MAP = _json_object_env(
    "CALENDAR_USER_MAP", '{"user1": "user1", "user2": "user2"}'
)
CALENDAR_DEFAULT_USER = os.environ.get("CALENDAR_DEFAULT_USER", "user1")
API_KEY = os.environ.get("CALENDAR_MCP_API_KEY", "")
PORT = int(os.environ.get("PORT", "8600"))

HA_URL = os.environ.get("HA_URL", "http://home-assistant:8123").rstrip("/")
HA_TOKEN = os.environ.get("HA_TOKEN", "")
TIMER_DEVICE_ID = os.environ.get("TIMER_DEVICE_ID", "")
TIMER_LANGUAGE = os.environ.get("TIMER_LANGUAGE", "ru")
ALARM_TIME_ENTITY = "input_datetime.alarm_time"
ALARM_ENABLED_ENTITY = "input_boolean.alarm_enabled"
ALARM_RINGING_ENTITY = "input_boolean.alarm_ringing"
ALARM_REPEAT_ENTITY = "input_select.alarm_repeat"
ALARM_DAYS_ENTITY = "input_text.alarm_days"
ALARM_LABEL_ENTITY = "input_text.alarm_label"
ALARM_SNOOZE_UNTIL_ENTITY = "input_datetime.alarm_snooze_until"
ALARM_SNOOZE_ACTIVE_ENTITY = "input_boolean.alarm_snooze_active"
ALARM_PLAYER = os.environ.get("ALARM_PLAYER", "media_player.voice_speaker")
ALARM_SOUND_PATH = os.environ.get("ALARM_SOUND_PATH", "/app/alarm-ring.flac")
ALARM_DAY_LABELS = {
    "mon": "пн",
    "tue": "вт",
    "wed": "ср",
    "thu": "чт",
    "fri": "пт",
    "sat": "сб",
    "sun": "вс",
}
ALARM_DAY_ALIASES = (
    ("mon", ("пн", "понедельник", "понедельникам", "mon", "monday")),
    ("tue", ("вт", "вторник", "вторникам", "tue", "tuesday")),
    ("wed", ("ср", "среда", "среду", "средам", "wed", "wednesday")),
    ("thu", ("чт", "четверг", "четвергам", "thu", "thursday")),
    ("fri", ("пт", "пятница", "пятницу", "пятницам", "fri", "friday")),
    ("sat", ("сб", "суббота", "субботу", "субботам", "sat", "saturday")),
    ("sun", ("вс", "воскресенье", "воскресеньям", "sun", "sunday")),
)
MUSIC_PLAYER = os.environ.get("MUSIC_PLAYER", "")
MUSIC_CONFIG_ENTRY = os.environ.get("MUSIC_CONFIG_ENTRY", "")
MUSIC_RANDOM_LIMIT = int(os.environ.get("MUSIC_RANDOM_LIMIT", "50"))
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
OPENROUTER_MODEL = os.environ.get(
    "OPENROUTER_MODEL", "google/gemini-2.5-flash-lite"
)
OPENROUTER_FALLBACK_MODEL = os.environ.get(
    "OPENROUTER_FALLBACK_MODEL", "google/gemini-3.1-flash-lite"
)

NEWS_SOURCES = {
    "lenta": {
        "label": "Лента",
        "url": "https://lenta.ru/rss/news",
    },
    "tass": {
        "label": "ТАСС",
        "url": "https://tass.ru/rss/v2.xml",
    },
    "ria": {
        "label": "РИА Новости",
        "url": "https://ria.ru/export/rss2/archive/index.xml",
    },
    "bbc": {
        "label": "Би-би-си",
        "url": "https://feeds.bbci.co.uk/russian/rss.xml",
    },
}
NEWS_FEEDS = [
    item.strip()
    for item in os.environ.get(
        "NEWS_FEEDS",
        ",".join(source["url"] for source in NEWS_SOURCES.values()),
    ).split(",")
    if item.strip()
]
NEWS_LIMIT = max(1, min(8, int(os.environ.get("NEWS_LIMIT", "4"))))
NEWS_TTL = max(30, int(os.environ.get("NEWS_TTL", "300")))
NEWS_TIMEOUT = max(3.0, float(os.environ.get("NEWS_TIMEOUT", "12")))
NEWS_PER_SOURCE = max(5, min(50, int(os.environ.get("NEWS_PER_SOURCE", "30"))))
NEWS_SOURCE_NAMES = {
    "lenta.ru": "Лента",
    "tass.ru": "ТАСС",
    "ria.ru": "РИА Новости",
    "bbci.co.uk": "Би-би-си",
}
NEWS_BOOL_PREFIX = "input_boolean.news_"
NEWS_URL_PREFIX = "input_text.news_"
NEWS_URL_SUFFIX = "_url"
NEWS_NAME_SUFFIX = "_name"
NEWS_TODO_ENTITY = os.environ.get("NEWS_TODO_ENTITY", "todo.news_sources")
SHOPPING_TODO_ENTITY = os.environ.get(
    "SHOPPING_TODO_ENTITY", "todo.shopping_list"
)
TODO_USER_MAP = _json_object_env(
    "TODO_USER_MAP",
    '{"user1": "todo.shopping_user1", "user2": "todo.shopping_user2"}',
)
TODO_DEFAULT_USER = os.environ.get("TODO_DEFAULT_USER", "user1")
WEATHER_ENTITY = os.environ.get("WEATHER_ENTITY", "weather.home")
REMINDER_PLAYER = os.environ.get("REMINDER_PLAYER", "media_player.voice_speaker")
REMINDER_DEFAULT_USER = os.environ.get("REMINDER_DEFAULT_USER", "user1")
TTS_ENTITY = os.environ.get("TTS_ENTITY", "tts.silero_tts")
CACHE_DIR = os.environ.get("CACHE_DIR", "/app/cache")
REMINDERS_PATH = os.path.join(CACHE_DIR, "reminders.json")

SPEAKER_DIR = os.environ.get("SPEAKER_DIR", "/wyoming-data/speaker")
SOUNDS_DIR = os.path.join(SPEAKER_DIR, "sounds")
SPEAKER_ENROLL_PATH = os.path.join(SPEAKER_DIR, "enroll.json")
SPEAKER_PROFILES_PATH = os.path.join(SPEAKER_DIR, "profiles.json")
SPEAKER_USERS = {
    item.strip()
    for item in os.environ.get("SPEAKER_USERS", "user1,user2").split(",")
    if item.strip()
}
SPEAKER_DISPLAY_NAMES = _json_object_env(
    "SPEAKER_DISPLAY_NAMES",
    '{"user1": "User One", "user2": "User Two"}',
)

_MUSIC_INDEX_DIR = os.environ.get("MUSIC_INDEX_DIR", "/app/cache")
_MUSIC_INDEX_PATH = os.path.join(_MUSIC_INDEX_DIR, "music_index_v3.json")
_MUSIC_INDEX_TTL = 6 * 3600
_MUSIC_INDEX_REFRESH = int(
    os.environ.get("MUSIC_INDEX_REFRESH_SECONDS", "3600")
)
_MUSIC_INDEX_MIN_REFRESH = int(
    os.environ.get("MUSIC_INDEX_MIN_REFRESH_SECONDS", "60")
)

JELLYFIN_WATCH_ENABLED = (
    os.environ.get("JELLYFIN_WATCH_ENABLED", "1").strip().lower()
    not in ("0", "false", "no", "off")
)
JELLYFIN_WATCH_INTERVAL = max(
    15, int(os.environ.get("JELLYFIN_WATCH_INTERVAL", "60"))
)
JELLYFIN_WATCH_SETTLE = max(
    0, int(os.environ.get("JELLYFIN_WATCH_SETTLE", "20"))
)
JELLYFIN_WATCH_STATE = os.environ.get(
    "JELLYFIN_WATCH_STATE", "/app/cache/jellyfin-watch-state.json"
)
JELLYFIN_WATCH_URL = os.environ.get("JELLYFIN_URL", "").rstrip("/")
JELLYFIN_WATCH_USERNAME = os.environ.get("JELLYFIN_USERNAME", "")
JELLYFIN_WATCH_PASSWORD = os.environ.get("JELLYFIN_PASSWORD", "")
MUSIC_ASSISTANT_URL = os.environ.get("MUSIC_ASSISTANT_URL", "").rstrip("/")
MUSIC_ASSISTANT_TOKEN = os.environ.get("MUSIC_ASSISTANT_TOKEN", "")
MUSIC_ASSISTANT_PROVIDER = os.environ.get("MUSIC_ASSISTANT_PROVIDER", "")
JELLYFIN_WEBHOOK_SECRET = os.environ.get("JELLYFIN_WEBHOOK_SECRET", API_KEY)
MUSIC_DB_DIR = os.environ.get("MUSIC_DB_DIR", "/music-assistant-data")


class ConfigError(RuntimeError):
    """Raised when required production settings are missing or insecure."""


def validate_config(environ=None) -> None:
    """Fail closed when the service starts without required credentials."""
    env = os.environ if environ is None else environ
    errors = []
    key = str(env.get("CALENDAR_MCP_API_KEY", "")).strip()
    if not key:
        errors.append("CALENDAR_MCP_API_KEY is required")
    elif key in {"change-me", "changeme", "secret"}:
        errors.append("CALENDAR_MCP_API_KEY must not use the default placeholder")
    if not str(env.get("HA_TOKEN", "")).strip():
        errors.append("HA_TOKEN is required")
    if not str(env.get("CALDAV_URL", "")).strip():
        errors.append("CALDAV_URL is required")
    if not str(env.get("CALDAV_USERNAME", "")).strip():
        errors.append("CALDAV_USERNAME is required")
    if not str(env.get("CALDAV_PASSWORD", "")).strip():
        errors.append("CALDAV_PASSWORD is required")
    if errors:
        raise ConfigError("; ".join(errors))
