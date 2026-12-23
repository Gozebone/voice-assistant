"""Environment and file configuration for the voice-assistant bridge."""

import json
import os
from datetime import timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
CONFIG_DIR = BASE_DIR / "config"
ADMIN_HTML_PATH = str(STATIC_DIR / "admin.html")
CYTOSCAPE_JS_PATH = str(STATIC_DIR / "cytoscape.min.js")

OWUI_BASE = os.environ.get("OWUI_BASE", "http://openwebui:8080").rstrip("/")
OWUI_KEY = os.environ.get("OWUI_API_KEY", "")
BRIDGE_KEY = os.environ.get("BRIDGE_API_KEY", "")
INTENTS_FILE = os.environ.get("INTENTS_FILE", "/app/data/intents.json")
PARSERS_FILE = os.environ.get("PARSERS_FILE", "/app/data/parsers.json")
DEBUG_USER_TEXT = os.environ.get("DEBUG_USER_TEXT", "0").strip().lower() in (
    "1",
    "true",
    "yes",
)
WAKE_WORDS = tuple(
    item.strip().lower()
    for item in os.environ.get(
        "WAKE_WORDS", "пожалуйста,плиз,please,будь добра,будь добр"
    ).split(",")
    if item.strip()
)
TOOL_IDS = [
    item.strip()
    for item in os.environ.get("TOOL_IDS", "server:mcp:home-assistant").split(",")
    if item.strip()
]
ALIAS_MODEL = os.environ.get("ALIAS_MODEL", "openwebui-agent")
FORCE_MODEL = os.environ.get("FORCE_MODEL", "")
FALLBACK_MODEL = os.environ.get("FALLBACK_MODEL", "")
DEEPSEEK_DIRECT_MODELS = {
    item.strip()
    for item in os.environ.get("DEEPSEEK_DIRECT_MODELS", "deepseek-flash").split(",")
    if item.strip()
}
TIMEOUT = float(os.environ.get("UPSTREAM_TIMEOUT", "180"))
MODEL_TIMEOUT = float(os.environ.get("MODEL_TIMEOUT", "12"))

HA_URL = os.environ.get("HA_URL", "http://home-assistant:8123").rstrip("/")
HA_TOKEN = os.environ.get("HA_TOKEN", "")
PRINT_TRIGGER_URL = os.environ.get("PRINT_TRIGGER_URL", "").strip()
PRINT_TRIGGER_TOKEN = os.environ.get("PRINT_TRIGGER_TOKEN", "")
SPEAKER_ENTITY = os.environ.get("SPEAKER_ENTITY", "media_player.voice_speaker")
NEST_MUSIC_PLAYER = os.environ.get(
    "NEST_MUSIC_PLAYER", "media_player.living_room_speaker"
)
TTS_ENTITY = os.environ.get("TTS_ENTITY", "tts.silero_tts")
STOP_PLAYERS = [
    item.strip()
    for item in os.environ.get(
        "STOP_PLAYERS",
        "media_player.living_room_speaker,media_player.voice_speaker",
    ).split(",")
    if item.strip()
]

TOOL_MODE = os.environ.get("TOOL_MODE", "native")
MAX_TOOL_ROUNDS = int(os.environ.get("MAX_TOOL_ROUNDS", "4"))
MCP_SERVERS = {
    "home-assistant": (
        os.environ.get("HA_MCP_URL", "http://home-assistant:8123/api/mcp"),
        os.environ.get("HA_MCP_TOKEN", HA_TOKEN),
    ),
    "assistant": (
        os.environ.get("ASSISTANT_MCP_URL", "http://assistant-mcp:8600/mcp"),
        os.environ.get("ASSISTANT_MCP_KEY", ""),
    ),
    "research": (
        os.environ.get("RESEARCH_MCP_URL", "http://research-mcp:8600/mcp"),
        os.environ.get(
            "RESEARCH_MCP_KEY", os.environ.get("RESEARCH_MCP_API_KEY", "")
        ),
    ),
    "presentation": (
        os.environ.get("PRESENTATION_MCP_URL", "http://presentation-mcp:8600/mcp"),
        os.environ.get(
            "PRESENTATION_MCP_KEY", os.environ.get("PRESENTATION_MCP_API_KEY", "")
        ),
    ),
}
MCP_SERVERS = {key: value for key, value in MCP_SERVERS.items() if value[1]}

# Users are configured as JSON in USERS_JSON or in a USERS_FILE.
# Example:
# {
#   "user1": {"name": "User One", "aliases": ["user1", "one"]},
#   "user2": {"name": "User Two", "aliases": ["user2", "two"]}
# }
DEFAULT_USERS = {
    "user1": {"name": "User One", "aliases": ["user1"]},
    "user2": {"name": "User Two", "aliases": ["user2"]},
}


def _load_users():
    raw = os.environ.get("USERS_JSON", "").strip()
    if raw:
        data = json.loads(raw)
    else:
        path = os.environ.get("USERS_FILE", "").strip()
        if path:
            if not os.path.isfile(path):
                raise ValueError(f"USERS_FILE does not exist: {path}")
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        else:
            data = DEFAULT_USERS
    if not isinstance(data, dict) or not data:
        raise ValueError("USERS configuration must be a non-empty object")
    users = {}
    for uid, entry in data.items():
        if not isinstance(entry, dict):
            raise ValueError(f"invalid user entry: {uid}")
        aliases = entry.get("aliases") or [str(uid)]
        users[str(uid)] = {
            "name": str(entry.get("name") or uid),
            "aliases": [str(alias) for alias in aliases],
        }
    return users


USERS = _load_users()
ALLOWED_USERS = set(USERS)
USER_NAMES = {uid: entry["name"] for uid, entry in USERS.items()}
SPEAKER_USER_ALIASES = tuple(
    (uid, tuple(entry["aliases"])) for uid, entry in USERS.items()
)

VOICE_SYSTEM = os.environ.get(
    "VOICE_SYSTEM_PROMPT",
    "You are a helpful Russian-speaking personal voice assistant. "
    "Always answer in Russian; use English/Latin only for foreign names, "
    "artist names and music titles. "
    "Speak naturally and concisely; do not use markdown, emoji, or citation markers. "
    "Answer general knowledge and everyday questions directly; do not force tool use. "
    "Use web_news for news and headlines; read its spoken field. Never invent news. "
    "News sources live in the todo list todo.news_sources; each item is 'Name | RSS URL'. Use the HA todo tools to add, complete, or remove sources when asked. "
    "Use alarm_set/list/cancel for the alarm. Repeat days are part of the command. The alarm rings without the LLM; use alarm_stop or alarm_snooze while it rings. "
    "Use web_search for other current facts, weather, prices, schedules, or facts you are not sure about. "
    "For general knowledge, explanations, and everyday conversation, answer directly. "
    "If the user asks to play music without naming an artist or album, call music_play with no query and do not ask what to play. "
    "The speech recogniser may drop or mishear the last word of English song and artist names. "
    "If an English name arrives in Cyrillic phonetics, convert it to the likely Latin spelling before searching. "
    "When the user names an artist, album, track, or playlist, call music_play with the Latin name and the correct media_type. "
    "Pass only the artist and title to music_play; do not include words like 'включи', 'поставь', or 'play'. "
    "Never call music_play without a query when a specific item was named. "
    "If the user names an artist and the rest is an unclear track title, play the artist; do not play random music. "
    "If music_play returns not_found, retry once with the most likely intended title before giving up. "
    "For 'last/new/latest album or EP by X', call music_play_latest_album with the artist. "
    "For 'last/new/latest track or single by X', call music_play_latest_track with kind='track' or 'single'. "
    "For a maxi-single, call music_play_latest_track with kind='maxi_single'. "
    "Do not pass phrases like 'last album' or 'new album' to music_play. "
    "If music_play returns ambiguous, ask the user which candidate to play. "
    "If it still returns nothing, say so; do not play random music. "
    "Never claim that you played, paused, or stopped anything unless a tool returned status ok. "
    "If you did not call a tool, do not describe the action as done. "
    "Use Home Assistant tools for devices, calendar, timers, and music. "
    "Do not read out URLs or tool names.",
)

MSK = timezone(timedelta(hours=3), "MSK")
RU_WEEKDAYS = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)


def load_default_json(filename: str, key: str):
    path = CONFIG_DIR / filename
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    return data.get(key, [])
