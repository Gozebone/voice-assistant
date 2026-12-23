# Engine: parser combinators, rule graph, action execution and LLM helpers.

import asyncio
import hmac
import json
import os
import re
import shutil
import threading
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timedelta

import httpx
from fastapi import HTTPException, Request
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from .config import (
    ADMIN_HTML_PATH,  # noqa: F401 - re-exported for app.main
    ALLOWED_USERS,
    BRIDGE_KEY,
    CYTOSCAPE_JS_PATH,  # noqa: F401 - re-exported for app.main
    DEEPSEEK_DIRECT_MODELS,
    FALLBACK_MODEL,
    HA_TOKEN,
    HA_URL,
    INTENTS_FILE,
    MAX_TOOL_ROUNDS,
    MCP_SERVERS,
    MODEL_TIMEOUT,
    MSK,
    NEST_MUSIC_PLAYER,
    OWUI_BASE,
    OWUI_KEY,
    PARSERS_FILE,
    PRINT_TRIGGER_TOKEN,
    PRINT_TRIGGER_URL,
    RU_WEEKDAYS,
    SPEAKER_ENTITY,
    SPEAKER_USER_ALIASES,
    STOP_PLAYERS,
    TOOL_IDS,
    VOICE_SYSTEM,
    WAKE_WORDS,
    load_default_json,
)

_current_user: ContextVar[str] = ContextVar("current_user", default="unknown")
_last_replies: dict[str, str] = {}
_last_replies_lock = threading.Lock()

DEFAULT_PARSER_PROGRAMS = load_default_json("default_parsers.json", "parsers")
DEFAULT_RULES = load_default_json("default_rules.json", "rules")
_WAKE_WORD_RE = (
    re.compile(r"\b(?:" + "|".join(re.escape(word) for word in WAKE_WORDS) + r")\b")
    if WAKE_WORDS
    else None
)


def strip_wake_words(text: str) -> str:
    if _WAKE_WORD_RE is not None:
        text = _WAKE_WORD_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def prepare_parser_text(text: str) -> str:
    """Clean polite words and sentence punctuation before graph parsing."""
    value = re.sub(r"\s+", " ", str(text or "").strip())
    if WAKE_WORDS:
        pattern = r"\b(?:" + "|".join(re.escape(word) for word in WAKE_WORDS) + r")\b"
        value = re.sub(pattern, " ", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+", " ", value).strip()
    return value.strip(" .,!?;:…\"'«»")


def get_current_user() -> str:
    return _current_user.get()


def set_current_user(user: str) -> None:
    _current_user.set(str(user or "unknown"))


def set_last_reply(content: str) -> None:
    key = get_current_user()
    with _last_replies_lock:
        _last_replies[key] = content or ""


def get_last_reply() -> str:
    key = get_current_user()
    with _last_replies_lock:
        return _last_replies.get(key, "")


def voice_system() -> str:
    now = datetime.now(MSK)
    return (
        VOICE_SYSTEM
        + f" Current local date and time: {now:%Y-%m-%d %H:%M} "
        + f"({RU_WEEKDAYS[now.weekday()]}), timezone MSK (UTC+3)."
    )


def clean_voice_text(text: str) -> str:
    text = text or ""
    # DeepSeek sometimes leaks its tool markup into content; never speak it.
    text = re.sub(r"<[^<>]{1,200}>", "", text)
    text = text.replace("｜｜DSML｜｜", "")
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"\s*\[\d+\]", "", text)
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = text.replace("`", "")
    return text.strip()


RU_NUMBERS = {
    "ноль": 0,
    "один": 1,
    "одна": 1,
    "одну": 1,
    "два": 2,
    "две": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
    "одиннадцать": 11,
    "двенадцать": 12,
    "тринадцать": 13,
    "четырнадцать": 14,
    "пятнадцать": 15,
    "шестнадцать": 16,
    "семнадцать": 17,
    "восемнадцать": 18,
    "девятнадцать": 19,
    "двадцать": 20,
    "тридцать": 30,
    "сорок": 40,
    "пятьдесят": 50,
    "шестьдесят": 60,
    "семьдесят": 70,
    "восемьдесят": 80,
    "девяносто": 90,
    "сто": 100,
}


def parse_ru_number(words) -> int:
    total = 0
    seen = False
    for w in words:
        v = RU_NUMBERS.get(w)
        if v is None:
            break
        total += v
        seen = True
    return total if seen else None


def parse_volume(text: str):
    t = (text or "").lower().replace("ё", "е")
    has_volume = any(w in t for w in ("громкость", "громкости", "volume", "звук"))
    m = re.search(r"(?:громкость|volume)\D{0,32}(\d{1,3})", t) if has_volume else None
    if not m and has_volume and ("%" in t or "процент" in t):
        m = re.search(r"(\d{1,3})\s*(?:%|процент)", t)
    n = None
    if m:
        n = int(m.group(1))
    elif has_volume:
        words = re.findall(r"[а-я]+", t)
        for i, w in enumerate(words):
            if w in RU_NUMBERS:
                n = parse_ru_number(words[i : i + 4])
                break
        if n is None:
            if "максимум" in t or "максимальн" in t:
                n = 100
            elif "минимум" in t or "минимальн" in t:
                n = 0
    if n is None and re.search(r"(выключи|убери|без)\s+(звук|громкость)", t):
        n = 0
    if n is None:
        return None
    n = max(0, min(100, n))
    # Home Assistant native scale: 0-100%.
    value = n / 100.0
    return value, n


def local_reply(content: str, model: str = "local"):
    set_last_reply(content)
    cid = str(uuid.uuid4())
    created = int(time.time())
    data = {
        "id": cid,
        "object": "chat.completion",
        "created": created,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }

    def chunks():
        for delta in (
            {"role": "assistant", "content": ""},
            {"content": content},
        ):
            yield "data: " + json.dumps(
                {
                    "id": cid,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                }
            ) + "\n\n"
        yield "data: " + json.dumps(
            {
                "id": cid,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
        ) + "\n\n"
        yield "data: [DONE]\n\n"

    return data, chunks


def parse_music_command(text: str):
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[^а-яa-z0-9 ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = strip_wake_words(t)
    words = t.split()
    music = "музык" in t
    if re.search(r"следующ\w*", t) and ("трек" in t or "песн" in t):
        return "next"
    if t in ("следующий", "дальше"):
        return "next"
    if ("смени" in t or "переключи" in t or "другой" in t) and (
        "трек" in t or "песн" in t
    ):
        return "next"
    if re.search(r"предыдущ\w*", t) or t == "назад":
        return "previous"
    if "пауз" in t or "приостанов" in t:
        return "pause"
    if re.search(r"продолж|возобнов", t) or t == "играй":
        return "resume"
    if ("выключ" in t or "останов" in t) and music:
        return "stop"
    if ("включ" in t or "постав" in t or "запуст" in t) and music:
        return "play"
    if re.search(r"включи (что нибудь|хоть что нибудь)", t):
        return "play"
    return None


MUSIC_PLAY_QUERY_RE = re.compile(
    r"^(?:включи|включите|включить|поставь|поставьте|поставить|"
    r"запусти|запустите|запустить|вруби|врубите|врубить|"
    r"сыграй|сыграйте|сыграть|play|put on|start playing)\s+(.+)$"
)
MUSIC_MEDIA_PREFIX_RE = re.compile(
    r"^(?:трек|треки|песню|песня|песни|композицию|альбом|музыку)\s+"
)
MUSIC_DEVICE_PREFIXES = (
    "свет", "ламп", "кондиционер", "телевизор", "телик", "вентилятор",
    "розетк", "обогрев", "котел", "чайник", "кофе", "штор", "ворота",
    "полив", "увлажн", "очистит", "сценар", "будильник", "громкост",
)


def parse_music_play_query(text: str):
    """Return the track/artist query for 'включи <name>', else None.

    Generic 'включи музыку' is handled by parse_music_command, and device
    commands ('включи свет') must fall through to the LLM.
    """
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[^а-яa-z0-9 ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = strip_wake_words(t)
    match = MUSIC_PLAY_QUERY_RE.match(t)
    if not match:
        return None
    rest = MUSIC_MEDIA_PREFIX_RE.sub("", match.group(1).strip()).strip()
    if len(rest.split()) < 2:
        return None
    if any(rest.startswith(prefix) for prefix in MUSIC_DEVICE_PREFIXES):
        return None
    return rest


LATEST_MUSIC_RE = re.compile(
    r"^(?:включи|включите|включить|поставь|поставьте|поставить|"
    r"запусти|запустите|запустить|вруби|врубите|врубить|"
    r"сыграй|сыграйте|сыграть|play|put on|start playing)\s+"
    r"(?:the\s+)?"
    r"(?:последний|последнюю|новый|новую|свежий|свежую|"
    r"крайний|крайнюю|latest|new|last)\s+"
    r"(?P<what>макси\s*сингл|сингл|мини\s*альбом|альбом|ep|епи|"
    r"трек|песню|песня|композицию|track|song|single|album)\s+"
    r"(?:by\s+)?(?P<artist>.+)$"
)


def parse_latest_music_query(text: str):
    """Return (kind, artist) for 'last album/track/single by X'."""
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[^а-яa-z0-9 ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = strip_wake_words(t)
    match = LATEST_MUSIC_RE.match(t)
    if not match:
        return None
    what = match.group("what")
    if "макси" in what or "maxi" in what:
        kind = "maxi_single"
    elif what in ("сингл", "single"):
        kind = "single"
    elif what in ("мини альбом", "альбом", "ep", "епи", "album"):
        kind = "album"
    else:
        kind = "track"
    artist = match.group("artist").strip()
    if not artist:
        return None
    return kind, artist


def parse_repeat_command(text: str) -> bool:
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[^а-яa-z ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return bool(re.search(r"\b(повтори|повторите|скажи еще раз|что ты сказала|что ты сказал)\b", t))


def parse_speaker_enroll_command(text: str):
    t = (text or "").lower().replace("ё", "е")
    if not re.search(r"(запомни|запиши|обучи|сохрани)\w*.*\bголос", t):
        return None
    for user, aliases in SPEAKER_USER_ALIASES:
        for alias in aliases:
            if re.search(rf"\b{re.escape(alias)}\b", t):
                return user
    return "missing"


def parse_speaker_admin_command(text: str):
    t = (text or "").lower().replace("ё", "е")
    if "запись голоса" in t and re.search(r"(отмен|стоп|прекрат)", t):
        return "cancel"
    if re.search(r"(кто|какие|покажи)\w*.*\bголос", t) and re.search(r"(записан|профил|образец)", t):
        return "profiles"
    return None


def is_personal_request(text: str) -> bool:
    t = (text or "").lower().replace("ё", "е")
    return bool(
        re.search(
            r"\b(календар|встреч|событи|напомин|покупк|список|личн|плейлист|нравит|лайк)",
            t,
        )
    )


def parse_global_stop(text: str) -> bool:
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[^а-яa-z ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return bool(
        re.search(
            r"\b(стоп все|останови все|выключи все|останови музыку и таймеры|прекрати все)\b",
            t,
        )
    )


def _duration_seconds(text: str) -> int:
    t = (text or "").lower().replace("ё", "е")
    total = 0
    found = False
    hour_found = False
    unit_re = r"(час[а-я]*|ч|мин[а-я]*|м|сек[а-я]*|с)"
    for match in re.finditer(rf"(\d+)\s*{unit_re}\b", t):
        value = int(match.group(1))
        unit = match.group(2)
        if unit.startswith("час") or unit == "ч":
            total += value * 3600
            hour_found = True
        elif unit.startswith("мин") or unit == "м":
            total += value * 60
        elif unit.startswith("сек") or unit == "с":
            total += value
        else:
            continue
        found = True

    # Russian number words: "тридцать минут", "двадцать пять минут".
    for match in re.finditer(rf"{unit_re}\b", t):
        prefix = t[: match.start()]
        # A digit immediately before the unit was already handled above.
        if re.search(r"\d\s*$", prefix):
            continue
        words = re.findall(r"[а-я]+", prefix)
        number_words = []
        for word in reversed(words):
            if word in RU_NUMBERS:
                number_words.append(word)
            else:
                break
        number_words.reverse()
        value = parse_ru_number(number_words)
        if value is None:
            continue
        unit = match.group(1)
        if unit.startswith("час") or unit == "ч":
            total += value * 3600
            hour_found = True
        elif unit.startswith("мин") or unit == "м":
            total += value * 60
        elif unit.startswith("сек") or unit == "с":
            total += value
        else:
            continue
        found = True

    if "полтора часа" in t or "полтора час" in t:
        total += 5400
        found = True
    elif "полчаса" in t or "пол часа" in t:
        total += 1800
        found = True
    elif (
        "полторы минуты" in t
        or "полторы минуту" in t
        or "полминуты" in t
        or "пол минуты" in t
    ):
        total += 90
        found = True
    elif (
        not hour_found
        and re.search(r"\bчас\b", t)
        and not re.search(r"\d+\s*час", t)
    ):
        total += 3600
        found = True
    return total if found else 0


def _strip_duration_tokens(text: str) -> str:
    value = text or ""
    number_alt = "|".join(
        re.escape(word)
        for word in sorted(RU_NUMBERS, key=len, reverse=True)
    )
    unit = r"(?:час[а-я]*|ч|мин[а-я]*|м|сек[а-я]*|с)"
    value = re.sub(rf"\d+\s*{unit}\b", " ", value)
    value = re.sub(rf"(?:(?:{number_alt})\s*){{1,4}}{unit}\b", " ", value)
    value = re.sub(
        r"пол(?:\s*тора\s*)?\s*час[а-я]*"
        r"|полторы\s*минут[а-я]*"
        r"|пол\s*минут[а-я]*",
        " ",
        value,
    )
    value = re.sub(r"\b(?:час[а-я]*|мин[а-я]*|сек[а-я]*)\b", " ", value)
    return re.sub(r"\s+", " ", value).strip(" ,.-")


def _timer_name(text: str) -> str:
    t = (text or "").lower().replace("ё", "е")
    match = re.search(r"таймер\s+(.*)$", t)
    if not match:
        return ""
    rest = _strip_duration_tokens(match.group(1))
    rest = re.sub(
        r"\b(на|для|и|по имени|пожалуйста|поставь|запусти|"
        r"назови|называется|под названием|через)\b",
        " ",
        rest,
    )
    return rest.strip(" ,.-")


def parse_timer_command(text: str):
    t = (text or "").lower().replace("ё", "е")
    if "таймер" not in t:
        return None
    if re.search(r"(отмен|убери|сними|выключ|стоп)\w*", t):
        return ("cancel_all" if re.search(r"\b(все|всё)\b", t) else "cancel", _timer_name(t))
    if re.search(r"(сколько|осталось|статус|какие|покажи)\w*", t):
        return ("status", "")
    seconds = _duration_seconds(t)
    if seconds > 0:
        return ("start", seconds, _timer_name(t))
    return ("missing", _timer_name(t))


def parse_reminder_command(text: str):
    t = (text or "").lower().replace("ё", "е")
    if not re.search(r"\bнапом(?:н|ин)", t):
        return None
    if re.search(r"(какие|список|покажи|статус)\w*", t):
        return ("list", 0, "")
    if re.search(r"(отмен|убери|сними)\w*", t):
        name = re.sub(r".*?напом(?:н|ин)\w*\s*", "", t).strip(" ,.-")
        return ("cancel", 0, name)
    seconds = _duration_seconds(t)
    if seconds <= 0:
        match = re.search(r"\bв\s*(\d{1,2})\s*[:.]\s*(\d{2})\b", t)
        if match:
            now = datetime.now(MSK)
            target = now.replace(
                hour=int(match.group(1)),
                minute=int(match.group(2)),
                second=0,
                microsecond=0,
            )
            if target <= now:
                target += timedelta(days=1)
            seconds = int((target - now).total_seconds())
    if seconds <= 0:
        return ("missing", 0, "")
    message = re.sub(r"^\s*(пожалуйста\s+)?напомни(ть)?\s*", "", t)
    message = re.sub(r"\bчерез\b\s*", " ", message)
    message = re.sub(
        r"\d+\s*(?:час[а-я]*|мин[а-я]*|сек[а-я]*|ч|м|с)\b", " ", message
    )
    message = re.sub(r"\bв\s*\d{1,2}\s*[:.]\s*\d{2}\b", " ", message)
    message = re.sub(r"\b(мне|что|пожалуйста)\b", " ", message)
    message = re.sub(r"\s+", " ", message).strip(" ,.-")
    if not message:
        return ("missing_text", seconds, "")
    return ("set", seconds, message)


def parse_sleep_command(text: str):
    t = (text or "").lower().replace("ё", "е")
    if not (
        "таймер сна" in t
        or re.search(r"через .*?(выключ|останов).*?музык", t)
        or re.search(r"(выключ|останов).*?музык.*?через", t)
        or re.search(r"\bстоп через\b", t)
    ):
        return None
    if re.search(r"(отмен|убери|сними)\w*", t):
        return ("cancel", 0)
    seconds = _duration_seconds(t)
    if seconds > 0:
        return ("set", seconds)
    return None


def parse_shopping_command(text: str):
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[^а-яa-z0-9 ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not any(word in t for word in ("покупк", "покупок", "список покупок", "магазин")):
        return None
    add = re.search(
        r"(?:добавь|положи|запиши)\s+(.+?)\s+(?:в|во)\s+(?:покупки|список покупок|магазин)",
        t,
    )
    if add:
        return ("add", add.group(1).strip())
    add2 = re.search(r"(?:в|во)\s+(?:покупки|список покупок|магазин)\s+(?:добавь|положи|запиши)\s+(.+)", t)
    if add2:
        return ("add", add2.group(1).strip())
    remove = re.search(
        r"(?:удали|убери|вычеркни|сотри)\s+(.+?)\s+(?:из|с)\s+(?:покупок|списка покупок)",
        t,
    )
    if remove:
        return ("remove", remove.group(1).strip())
    bought = re.search(r"(?:купил|купила|куплено)\s+(.+)", t)
    if bought:
        return ("remove", bought.group(1).strip())
    if re.search(r"(что|покажи|какой|какие|список)\w*", t):
        return ("list", "")
    return None


def parse_weather_command(text: str):
    t = (text or "").lower().replace("ё", "е")
    if not any(word in t for word in ("погод", "дождь", "снег", "температур", "ветер", "прогноз")):
        return None
    if any(word in t for word in ("завтра", "прогноз", "недел", "дн")):
        return "forecast"
    return "now"


def parse_briefing_command(text: str) -> bool:
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[^а-яa-z ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return bool(
        re.search(
            r"\b(доброе утро|брифинг|что по планам|планы на день|что сегодня)\b", t
        )
    )


def parse_media_status(text: str) -> bool:
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[^а-яa-z ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return bool(re.search(r"\b(что играет|что за песня|какая музыка|что сейчас играет)\b", t))


DEVICE_PATTERNS = (
    r"\bсвет\b",
    r"\bламп",
    r"\bсцен",
    r"\bштор",
    r"\bрозетк",
    r"\bкондиционер",
    r"\bтелевизор",
    r"\bвентилятор",
    r"\bобогрев",
    r"\bувлажн",
)


def parse_device_command(text: str) -> bool:
    t = (text or "").lower().replace("ё", "е")
    return any(re.search(pattern, t) for pattern in DEVICE_PATTERNS)


PRINT_NEWS_VERBS = ("печатай", "печата", "распечат", "печать")
PRINT_NEWS_NOUNS = ("новост", "пресс", "газет", "сводк", "дайджест")


def parse_print_news_command(text: str) -> bool:
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[^а-яa-z0-9 ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return False
    return any(verb in t for verb in PRINT_NEWS_VERBS) and any(
        noun in t for noun in PRINT_NEWS_NOUNS
    )


NEWS_GENERIC_RE = re.compile(
    r"^\s*(?:(?:какие|расскажи|скажи|покажи|дай)\s+)?"
    r"(?:(?:последние|свежие|главные|сегодняшние)\s+)?"
    r"новости(?:\s+(?:на\s+)?(?:сегодня|сейчас))?\s*[?.!]*$",
    re.IGNORECASE,
)
NEWS_WHAT_RE = re.compile(
    r"^\s*что\s+нового(?:\s+в\s+мире)?\s*[?.!]*$", re.IGNORECASE
)
NEWS_EN_RE = re.compile(
    r"^\s*(?:the\s+)?(?:news|headlines)(?:\s+today)?\s*[?.!]*$",
    re.IGNORECASE,
)


def parse_news_command(text: str):
    """Return "" for a generic news request, else None.

    Topical requests ("новости про спорт") fall through to the LLM, which can
    call web_news with a topic.
    """
    t = (text or "").lower().replace("ё", "е")
    t = strip_wake_words(t)
    if NEWS_GENERIC_RE.match(t) or NEWS_WHAT_RE.match(t) or NEWS_EN_RE.match(t):
        return ""
    return None


def _cfg(config, key: str, default=None):
    if isinstance(config, dict) and key in config:
        return config.get(key)
    return default


def _bool_value(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "да")
    return False


def _format_message(template, **values) -> str:
    if not template:
        return ""
    try:
        return str(template).format(**values)
    except (KeyError, IndexError, ValueError):
        return str(template)


def extract_text(value):
    return "" if value is None else str(value)


def extract_ru_duration(value):
    seconds = _duration_seconds(str(value or ""))
    return seconds if seconds > 0 else None


def extract_ru_number(value):
    text = str(value or "").lower().replace("ё", "е")
    match = re.search(r"-?\d+(?:[.,]\d+)?", text)
    if match:
        number = float(match.group(0).replace(",", "."))
        return int(number) if number.is_integer() else number
    words = re.findall(r"[а-я]+", text)
    for index, word in enumerate(words):
        if word in RU_NUMBERS:
            number = parse_ru_number(words[index : index + 4])
            if number is not None:
                return number
    return None


def extract_ru_percent(value):
    parsed = parse_volume(str(value or ""))
    if parsed is not None:
        return parsed[1]
    return extract_ru_number(value)


def extract_timer_name(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    name = _timer_name(raw)
    if name:
        return name
    normalized = raw.lower().replace("ё", "е")
    if "таймер" not in normalized:
        return raw.strip(" ,.-") or None
    return None


def extract_reminder_message(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = parse_reminder_command(raw)
    if parsed and parsed[0] == "set" and parsed[2]:
        return parsed[2]
    if "напом" not in raw.lower().replace("ё", "е"):
        return raw.strip(" ,.-") or None
    return None


def extract_shopping_item(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = parse_shopping_command(raw)
    if parsed and parsed[1]:
        return parsed[1]
    if not any(word in raw.lower().replace("ё", "е") for word in ("покуп", "магазин")):
        return raw.strip(" ,.-") or None
    return None


def extract_music_query(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = parse_music_play_query(raw)
    if parsed:
        return parsed
    return raw.strip(" ,.-") or None


def extract_latest_music_artist(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = parse_latest_music_query(raw)
    if parsed:
        return parsed[1]
    return raw.strip(" ,.-") or None


def extract_latest_music_kind(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = parse_latest_music_query(raw)
    if parsed:
        return parsed[0]
    normalized = raw.lower().replace("ё", "е")
    if "макси" in normalized or "maxi" in normalized:
        return "maxi_single"
    if normalized in ("сингл", "single"):
        return "single"
    if normalized in ("альбом", "album", "ep", "епи", "мини альбом", "мини-альбом"):
        return "album"
    if normalized in ("трек", "track", "песня", "песню", "song"):
        return "track"
    return None


def extract_alarm_time(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = parse_alarm_set_command(raw)
    if parsed and parsed[1].get("time"):
        return parsed[1]["time"]
    return raw.strip(" ,.-") or None


def extract_alarm_repeat(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = parse_alarm_set_command(raw)
    if parsed and parsed[1].get("repeat"):
        return parsed[1]["repeat"]
    return raw.strip(" ,.-") or None


def extract_alarm_operation(value):
    parsed = parse_alarm_set_command(str(value or ""))
    return parsed[0].replace("alarm_", "", 1) if parsed else None


def extract_timer_operation(value):
    parsed = parse_timer_command(str(value or ""))
    return parsed[0] if parsed else None


def extract_reminder_operation(value):
    parsed = parse_reminder_command(str(value or ""))
    return parsed[0] if parsed else None


def extract_sleep_operation(value):
    parsed = parse_sleep_command(str(value or ""))
    return parsed[0] if parsed else None


def extract_shopping_operation(value):
    parsed = parse_shopping_command(str(value or ""))
    return parsed[0] if parsed else None


def extract_alarm_command_operation(value):
    return parse_alarm_command(str(value or ""))


def extract_alarm_set_operation(value):
    parsed = parse_alarm_set_command(str(value or ""))
    return parsed[0].replace("alarm_", "", 1) if parsed else None


def extract_music_operation(value):
    return parse_music_command(str(value or ""))


def extract_weather_mode(value):
    return parse_weather_command(str(value or "")) or "now"


def select_current_user(text, config, extracted):
    return get_current_user()


def select_duration_seconds(text, config, extracted):
    fixed = int(_cfg(config, "fixed_duration_seconds", 0) or 0)
    if fixed > 0:
        return fixed
    return (extracted or {}).get("duration")


def select_timer_name(text, config, extracted):
    name = (extracted or {}).get("name")
    if name:
        return name
    return str(_cfg(config, "name_literal", "") or "").strip() or None


def select_timer_missing_reply(text, config, extracted):
    operation = _cfg(config, "operation", "auto")
    ask = _bool_value(_cfg(config, "ask_if_missing", False)) or operation == "ask"
    if not ask:
        return ""
    return _cfg(config, "missing_message", "") or ""


def select_shopping_item(text, config, extracted):
    item = (extracted or {}).get("item")
    if item:
        return item
    return str(_cfg(config, "item_literal", "") or "").strip() or None


def select_alarm_repeat(text, config, extracted):
    repeat = str(_cfg(config, "default_repeat", "") or "").strip()
    if repeat:
        return repeat
    return (extracted or {}).get("repeat")


def select_latest_music_kind(text, config, extracted):
    configured = _cfg(config, "kind", "auto")
    if configured != "auto":
        return configured
    return (extracted or {}).get("kind") or "track"


def select_volume_target(text, config, extracted):
    text_norm = (text or "").lower().replace("ё", "е")
    target_mode = _cfg(config, "target", "auto")
    if target_mode == "auto":
        is_nest = bool(re.search(r"гостин|living|nest|нест", text_norm))
    else:
        is_nest = target_mode == "nest"
    return NEST_MUSIC_PLAYER if is_nest else SPEAKER_ENTITY


def select_volume_level(text, config, extracted):
    n = (extracted or {}).get("percent")
    if n is None:
        return None
    try:
        n = int(float(n))
    except (TypeError, ValueError):
        return None
    min_percent = int(_cfg(config, "min_percent", 0) or 0)
    max_percent = int(_cfg(config, "max_percent", 100) or 100)
    if min_percent > max_percent:
        min_percent, max_percent = max_percent, min_percent
    n = max(min_percent, min(max_percent, n))
    return n / 100.0


def select_volume_message(text, config, extracted):
    n = (extracted or {}).get("percent")
    if n is None:
        return ""
    try:
        pct = int(float(n))
    except (TypeError, ValueError):
        return ""
    min_percent = int(_cfg(config, "min_percent", 0) or 0)
    max_percent = int(_cfg(config, "max_percent", 100) or 100)
    if min_percent > max_percent:
        min_percent, max_percent = max_percent, min_percent
    pct = max(min_percent, min(max_percent, pct))
    text_norm = (text or "").lower().replace("ё", "е")
    target_mode = _cfg(config, "target", "auto")
    if target_mode == "auto":
        is_nest = bool(re.search(r"гостин|living|nest|нест", text_norm))
    else:
        is_nest = target_mode == "nest"
    russian = bool(re.search(r"[а-я]", text or "", re.IGNORECASE))
    if russian:
        template = (
            _cfg(config, "message_russian_nest")
            if is_nest
            else _cfg(config, "message_russian")
        )
    else:
        template = _cfg(config, "message_english")
    return _format_message(template, pct=pct)


def select_music_target(text, config, extracted):
    return str(_cfg(config, "target_player", "") or "").strip() or NEST_MUSIC_PLAYER


TRANSFORMS = {
    "hours": lambda value, text, config, extracted: int(value) // 3600,
    "minutes": lambda value, text, config, extracted: (int(value) % 3600) // 60,
    "seconds": lambda value, text, config, extracted: int(value) % 60,
    "int": lambda value, text, config, extracted: int(float(value)),
    "fraction": lambda value, text, config, extracted: float(value) / 100.0,
    "str": lambda value, text, config, extracted: str(value),
    "lower": lambda value, text, config, extracted: str(value).lower(),
    "strip": lambda value, text, config, extracted: str(value).strip(),
    "bool": lambda value, text, config, extracted: _bool_value(value),
    "media_type": lambda value, text, config, extracted: (
        None if not value or str(value) == "auto" else str(value)
    ),
}

SELECTORS = {
    "current_user": select_current_user,
    "duration_seconds": select_duration_seconds,
    "timer_name": select_timer_name,
    "timer_missing_reply": select_timer_missing_reply,
    "shopping_item": select_shopping_item,
    "alarm_repeat": select_alarm_repeat,
    "latest_music_kind": select_latest_music_kind,
    "volume_target": select_volume_target,
    "volume_level": select_volume_level,
    "volume_message": select_volume_message,
    "music_target": select_music_target,
}


EXTRACTOR_SCHEMAS = {
    "text": {"label": "Whole text", "result": "text"},
    "ru_duration": {"label": "Russian duration", "result": "seconds"},
    "ru_number": {"label": "Number", "result": "number"},
    "ru_percent": {"label": "Percent 0-100", "result": "percent"},
    "timer_name": {"label": "Timer name", "result": "text"},
    "reminder_message": {"label": "Reminder message", "result": "text"},
    "shopping_item": {"label": "Shopping item", "result": "text"},
    "music_query": {"label": "Music query", "result": "text"},
    "latest_music_artist": {"label": "Artist", "result": "text"},
    "latest_music_kind": {"label": "Release kind", "result": "album/track/single"},
    "alarm_time": {"label": "Alarm time", "result": "time"},
    "alarm_repeat": {"label": "Alarm repeat", "result": "text"},
    "alarm_operation": {"label": "Alarm operation", "result": "text"},
    "timer_operation": {"label": "Timer operation", "result": "text"},
    "reminder_operation": {"label": "Reminder operation", "result": "text"},
    "sleep_operation": {"label": "Sleep operation", "result": "text"},
    "shopping_operation": {"label": "Shopping operation", "result": "text"},
    "alarm_command_operation": {"label": "Alarm command operation", "result": "text"},
    "alarm_set_operation": {"label": "Alarm set operation", "result": "text"},
    "music_operation": {"label": "Music operation", "result": "text"},
    "weather_mode": {"label": "Weather mode", "result": "text"},
}

EXTRACTORS = {
    "text": extract_text,
    "ru_duration": extract_ru_duration,
    "ru_number": extract_ru_number,
    "ru_percent": extract_ru_percent,
    "timer_name": extract_timer_name,
    "reminder_message": extract_reminder_message,
    "shopping_item": extract_shopping_item,
    "music_query": extract_music_query,
    "latest_music_artist": extract_latest_music_artist,
    "latest_music_kind": extract_latest_music_kind,
    "alarm_time": extract_alarm_time,
    "alarm_repeat": extract_alarm_repeat,
    "alarm_operation": extract_alarm_operation,
    "timer_operation": extract_timer_operation,
    "reminder_operation": extract_reminder_operation,
    "sleep_operation": extract_sleep_operation,
    "shopping_operation": extract_shopping_operation,
    "alarm_command_operation": extract_alarm_command_operation,
    "alarm_set_operation": extract_alarm_set_operation,
    "music_operation": extract_music_operation,
    "weather_mode": extract_weather_mode,
}


async def action_repeat(text: str, config=None, extracted=None) -> str:
    if not parse_repeat_command(text):
        return ""
    return get_last_reply() or _cfg(config, "empty_reply", "Я пока ничего не говорила.")


async def action_stop(text: str, config=None, extracted=None) -> str:
    if not parse_global_stop(text):
        return ""
    stopped = []
    if HA_TOKEN and (
        _cfg(config, "stop_players", True) or _cfg(config, "stop_alarm", True)
    ):
        async with httpx.AsyncClient(timeout=15) as client:
            if _cfg(config, "stop_players", True):
                for entity_id in STOP_PLAYERS:
                    try:
                        response = await client.post(
                            f"{HA_URL}/api/services/media_player/media_stop",
                            headers={
                                "Authorization": f"Bearer {HA_TOKEN}",
                                "Content-Type": "application/json",
                            },
                            json={"entity_id": entity_id},
                        )
                        if response.status_code == 200:
                            stopped.append(entity_id)
                    except httpx.HTTPError:
                        pass
            if _cfg(config, "stop_alarm", True):
                try:
                    alarm_state = await ha_state("input_boolean.alarm_ringing")
                    if alarm_state.get("state") == "on":
                        await client.post(
                            f"{HA_URL}/api/services/script/turn_on",
                            headers={
                                "Authorization": f"Bearer {HA_TOKEN}",
                                "Content-Type": "application/json",
                            },
                            json={"entity_id": "script.alarm_stop"},
                        )
                except Exception:
                    pass
    if _cfg(config, "cancel_timers", True):
        try:
            await mcp_call("assistant", "timer_cancel_all", {})
        except Exception:
            pass
    if _cfg(config, "cancel_sleep", True):
        try:
            await mcp_call("assistant", "music_sleep_cancel", {})
        except Exception:
            pass
    print("local global stop", stopped, flush=True)
    return _cfg(config, "message", "Остановила всё.")


async def action_device(text: str, config=None, extracted=None) -> str:
    if not HA_TOKEN or not parse_device_command(text):
        return ""
    if not _bool_value(_cfg(config, "allow_music_query", False)) and parse_music_play_query(text):
        return ""
    agent_id = str(_cfg(config, "agent_id", "conversation.home_assistant") or "").strip()
    language = str(_cfg(config, "language", "ru") or "ru").strip()
    reject_pattern = str(
        _cfg(
            config,
            "reject_pattern",
            r"(не пон|not understood|извините|не распознан|обращение не распознано)",
        )
        or ""
    )
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            response = await client.post(
                f"{HA_URL}/api/conversation/process",
                headers={
                    "Authorization": f"Bearer {HA_TOKEN}",
                    "Content-Type": "application/json",
                },
                json={
                    "text": text,
                    "language": language,
                    "agent_id": agent_id,
                },
            )
        if response.status_code == 200:
            speech = (
                (((response.json().get("response") or {}).get("speech") or {}).get("plain") or {}).get(
                    "speech"
                )
                or ""
            )
            try:
                rejected = bool(re.search(reject_pattern, speech, re.IGNORECASE))
            except re.error:
                rejected = False
            if speech and not rejected:
                print("local device", flush=True)
                return speech
    except httpx.HTTPError:
        pass
    return ""


async def action_alarm(text: str, config=None, extracted=None) -> str:
    action = parse_alarm_command(text)
    configured = _cfg(config, "operation", "auto")
    if configured != "auto":
        action = configured
    if not action:
        return ""
    if _bool_value(_cfg(config, "require_ringing", True)):
        alarm_state = await ha_state("input_boolean.alarm_ringing")
        if alarm_state.get("state") != "on":
            return ""
    service = (
        _cfg(config, "stop_script", "script.alarm_stop")
        if action == "stop"
        else _cfg(config, "snooze_script", "script.alarm_snooze")
    )
    if not service:
        return ""
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                f"{HA_URL}/api/services/script/turn_on",
                headers={
                    "Authorization": f"Bearer {HA_TOKEN}",
                    "Content-Type": "application/json",
                },
                json={"entity_id": service},
            )
        if response.status_code == 200:
            content = (
                _cfg(config, "stop_message", "Будильник выключен.")
                if action == "stop"
                else _cfg(config, "snooze_message", "Отложил будильник на 10 минут.")
            )
            print("local alarm", action, flush=True)
            return content
    except httpx.HTTPError:
        pass
    return ""


LOCAL_ACTION_HANDLERS = {
    "repeat": action_repeat,
    "stop": action_stop,
    "device": action_device,
    "alarm": action_alarm,
}

ACTION_DEFINITION_KINDS = ("router", "mcp_call", "ha_service", "http_json", "reply", "local")
HTTP_ENDPOINT_NAMES = ("print",)
def _lookup_path(value, path):
    if path is None:
        return None
    paths = path if isinstance(path, list) else [path]
    for item in paths:
        current = value
        for part in str(item).split("."):
            if isinstance(current, dict):
                current = current.get(part)
            else:
                current = None
                break
        if current:
            return current
    return None


def _context_values(text: str, config: dict, extracted: dict) -> dict:
    values = {}
    for key, value in (config or {}).items():
        if isinstance(value, (str, int, float, bool)):
            values[key] = value
    for key, value in (extracted or {}).items():
        if isinstance(value, (str, int, float, bool)):
            values[key] = value
    values["text"] = text or ""
    return values


def _binding_value(binding, text, config, extracted):
    if binding is None:
        return None
    if not isinstance(binding, dict):
        return binding
    value = None
    if "literal" in binding:
        value = binding.get("literal")
    elif "field" in binding:
        value = (extracted or {}).get(binding.get("field"))
    elif "config" in binding or "param" in binding:
        key = binding.get("config", binding.get("param"))
        value = (config or {}).get(key)
    elif "parser" in binding:
        parser = EXTRACTORS.get(binding.get("parser"))
        value = parser(text) if parser else None
    elif "selector" in binding:
        selector = SELECTORS.get(binding.get("selector"))
        value = selector(text, config, extracted) if selector else None
    elif binding.get("text"):
        value = text
    if value is None or value == "":
        if "default" in binding:
            value = binding.get("default")
        elif binding.get("optional"):
            return None
    transform_name = binding.get("transform")
    if transform_name:
        transform = TRANSFORMS.get(transform_name)
        if transform:
            try:
                value = transform(value, text, config, extracted)
            except (TypeError, ValueError):
                value = None
    return value


def _build_bindings(bindings, text, config, extracted):
    result = {}
    missing = []
    for key, binding in (bindings or {}).items():
        optional = isinstance(binding, dict) and bool(binding.get("optional"))
        value = _binding_value(binding, text, config, extracted)
        if value is None or value == "":
            if optional:
                continue
            missing.append(key)
            continue
        result[key] = value
    return result, missing


def _response_content(parsed, response, text, config, extracted):
    if not isinstance(parsed, dict):
        return ""
    response = response or {}
    status = parsed.get("status")
    path = response.get("path", "message")
    status_paths = response.get("status_paths") or {}
    if status == "not_found":
        template = _binding_value(
            response.get("not_found_template"), text, config, extracted
        )
        if template:
            return _format_message(template, **_context_values(text, config, extracted))
    if status and status_paths:
        if status not in status_paths:
            return ""
        path = status_paths[status]
    content = _lookup_path(parsed, path)
    if status in ("ok", "ambiguous") and response.get("success_message") is not None:
        success = _binding_value(
            response.get("success_message"), text, config, extracted
        )
        if success:
            return _format_message(
                success, **_context_values(text, config, extracted)
            )
    return content or ""


async def execute_action_definition(definition, text, config, extracted):
    if not isinstance(definition, dict):
        return ""
    kind = definition.get("kind")
    if kind == "router":
        selector = definition.get("selector") or {}
        value = None
        if selector.get("config"):
            configured = (config or {}).get(selector.get("config"))
            if configured not in (None, "", "auto"):
                value = configured
        if value is None and selector.get("parser"):
            parser = EXTRACTORS.get(selector.get("parser"))
            value = parser(text) if parser else None
        if value is None or value == "":
            value = selector.get("default")
        cases = definition.get("cases") or {}
        case = cases.get(str(value)) if value is not None else None
        if not case:
            case = cases.get("default")
        if not case:
            return ""
        return await execute_action_definition(case, text, config, extracted)
    if kind == "reply":
        message = _binding_value(definition.get("message"), text, config, extracted)
        if not message:
            return ""
        return _format_message(message, **_context_values(text, config, extracted))
    if kind == "local":
        handler = LOCAL_ACTION_HANDLERS.get(definition.get("handler"))
        if not handler:
            return ""
        return await handler(text, config, extracted)
    if kind == "mcp_call":
        args, missing = _build_bindings(
            definition.get("args") or {}, text, config, extracted
        )
        if missing:
            return (
                _binding_value(
                    definition.get("missing_reply"), text, config, extracted
                )
                or ""
            )
        try:
            parsed = json.loads(
                await mcp_call(
                    definition.get("server", "assistant"),
                    definition.get("tool", ""),
                    args,
                )
            )
        except Exception as exc:
            print("action mcp error", definition.get("tool"), exc, flush=True)
            return ""
        return _response_content(
            parsed, definition.get("response"), text, config, extracted
        )
    if kind == "ha_service":
        if not HA_TOKEN:
            return ""
        entity = _binding_value(
            definition.get("entity"), text, config, extracted
        )
        data, missing = _build_bindings(
            definition.get("data") or {}, text, config, extracted
        )
        if not entity or missing:
            return (
                _binding_value(
                    definition.get("missing_reply"), text, config, extracted
                )
                or ""
            )
        payload = {"entity_id": entity}
        payload.update(data)
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.post(
                    f"{HA_URL}/api/services/{definition.get('domain', '')}/{definition.get('service', '')}",
                    headers={
                        "Authorization": f"Bearer {HA_TOKEN}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
            if response.status_code == 200:
                reply = _binding_value(
                    definition.get("reply"), text, config, extracted
                )
                return _format_message(
                    reply or "", **_context_values(text, config, extracted)
                )
        except httpx.HTTPError:
            pass
        return ""
    if kind == "http_json":
        endpoint = definition.get("endpoint")
        if endpoint != "print":
            return ""
        if not PRINT_TRIGGER_URL:
            return (
                _binding_value(
                    definition.get("not_configured_message"),
                    text,
                    config,
                    extracted,
                )
                or ""
            )
        body, missing = _build_bindings(
            definition.get("body") or {}, text, config, extracted
        )
        if missing:
            return ""
        headers = {}
        if PRINT_TRIGGER_TOKEN:
            headers["X-Print-Token"] = PRINT_TRIGGER_TOKEN
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    PRINT_TRIGGER_URL, headers=headers, json=body
                )
            if response.status_code == 200:
                payload = response.json()
                if payload.get("status") == "already_running":
                    return (
                        _binding_value(
                            definition.get("already_running_message"),
                            text,
                            config,
                            extracted,
                        )
                        or ""
                    )
                return (
                    _binding_value(
                        definition.get("success_message"), text, config, extracted
                    )
                    or ""
                )
        except Exception as exc:
            print("action http error", endpoint, exc, flush=True)
        return (
            _binding_value(
                definition.get("error_message"), text, config, extracted
            )
            or ""
        )
    return ""


def _validate_binding(binding, path):
    if not isinstance(binding, dict):
        return
    allowed = {
        "literal",
        "field",
        "config",
        "param",
        "parser",
        "selector",
        "text",
        "transform",
        "optional",
        "default",
    }
    unknown = set(binding) - allowed
    if unknown:
        raise ValueError(f"{path}: unsupported binding keys {sorted(unknown)}")
    parser = binding.get("parser")
    if parser and parser not in EXTRACTORS:
        raise ValueError(f"{path}: unknown parser {parser!r}")
    selector = binding.get("selector")
    if selector and selector not in SELECTORS:
        raise ValueError(f"{path}: unknown selector {selector!r}")
    transform = binding.get("transform")
    if transform and transform not in TRANSFORMS:
        raise ValueError(f"{path}: unknown transform {transform!r}")


def _validate_action_definition(definition, path):
    if not isinstance(definition, dict):
        raise ValueError(f"{path}: action definition must be an object")
    kind = definition.get("kind")
    if kind not in ACTION_DEFINITION_KINDS:
        raise ValueError(f"{path}: unsupported action kind {kind!r}")
    if kind == "router":
        selector = definition.get("selector") or {}
        if not isinstance(selector, dict):
            raise ValueError(f"{path}.selector: must be an object")
        if selector.get("parser") and selector.get("parser") not in EXTRACTORS:
            raise ValueError(f"{path}.selector: unknown parser {selector.get('parser')!r}")
        cases = definition.get("cases")
        if not isinstance(cases, dict):
            raise ValueError(f"{path}.cases: must be an object")
        for case_name, case in cases.items():
            _validate_action_definition(case, f"{path}.cases.{case_name}")
    elif kind == "mcp_call":
        if not str(definition.get("server", "")).strip():
            raise ValueError(f"{path}: mcp_call.server is required")
        if not str(definition.get("tool", "")).strip():
            raise ValueError(f"{path}: mcp_call.tool is required")
        for key, binding in (definition.get("args") or {}).items():
            _validate_binding(binding, f"{path}.args.{key}")
        response = definition.get("response") or {}
        _validate_binding(response.get("success_message"), f"{path}.response.success_message")
        _validate_binding(response.get("not_found_template"), f"{path}.response.not_found_template")
        _validate_binding(definition.get("missing_reply"), f"{path}.missing_reply")
    elif kind == "ha_service":
        if not str(definition.get("domain", "")).strip():
            raise ValueError(f"{path}: ha_service.domain is required")
        if not str(definition.get("service", "")).strip():
            raise ValueError(f"{path}: ha_service.service is required")
        _validate_binding(definition.get("entity"), f"{path}.entity")
        for key, binding in (definition.get("data") or {}).items():
            _validate_binding(binding, f"{path}.data.{key}")
        _validate_binding(definition.get("reply"), f"{path}.reply")
    elif kind == "http_json":
        if definition.get("endpoint") not in HTTP_ENDPOINT_NAMES:
            raise ValueError(f"{path}: unsupported http endpoint {definition.get('endpoint')!r}")
        for key, binding in (definition.get("body") or {}).items():
            _validate_binding(binding, f"{path}.body.{key}")
        for key in (
            "success_message",
            "already_running_message",
            "not_configured_message",
            "error_message",
        ):
            _validate_binding(definition.get(key), f"{path}.{key}")
    elif kind == "reply":
        _validate_binding(definition.get("message"), f"{path}.message")
    elif kind == "local":
        if definition.get("handler") not in LOCAL_ACTION_HANDLERS:
            raise ValueError(f"{path}: unknown local handler {definition.get('handler')!r}")


NODE_TYPES = (
    "parser_apply",
    "parser_literal",
    "parser_regex",
    "parser_regex_replace",
    "parser_lexicon",
    "parser_search",
    "parser_ref",
    "parser_const",
    "parser_nonempty",
    "parser_text",
    "parser_group",
    "parser_param",
    "parser_digits",
    "parser_number_words",
    "parser_aggregate",
    "parser_default",
    "parser_sequence",
    "parser_choice",
    "parser_optional",
    "parser_many",
    "parser_map",
    "parser_capture",
    "parser_end",
    "router",
    "mcp_call",
    "ha_service",
    "http_json",
    "reply",
    "local",
)
PARSER_EXPRESSION_TYPES = (
    "parser_literal",
    "parser_regex",
    "parser_regex_replace",
    "parser_lexicon",
    "parser_search",
    "parser_ref",
    "parser_const",
    "parser_nonempty",
    "parser_text",
    "parser_group",
    "parser_param",
    "parser_digits",
    "parser_number_words",
    "parser_aggregate",
    "parser_default",
    "parser_sequence",
    "parser_choice",
    "parser_optional",
    "parser_many",
    "parser_map",
    "parser_capture",
    "parser_end",
)
PARSER_PROGRAMS = {}
PARSER_PROGRAMS_ERROR = ""
def normalize_rule_params(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("params must be an object")
    params = {}
    for key, value in raw.items():
        name = str(key)
        if not re.fullmatch(r"[a-z0-9_]{1,64}", name):
            raise ValueError(f"invalid param name: {name!r}")
        if isinstance(value, (str, int, float, bool)) or value is None:
            params[name] = value
        else:
            raise ValueError(f"param {name} must be a scalar")
    return params


def normalize_graph_node(node, index):
    if not isinstance(node, dict):
        raise ValueError(f"node #{index} must be an object")
    node_id = str(node.get("id", "")).strip()
    if not re.fullmatch(r"[a-z0-9_]{1,64}", node_id):
        raise ValueError(f"invalid node id: {node_id!r}")
    node_type = str(node.get("type", "")).strip()
    if node_type not in NODE_TYPES:
        raise ValueError(f"{node_id}: unsupported node type {node_type!r}")
    out = {"id": node_id, "type": node_type}
    if node_type == "parser":
        field = str(node.get("field", "")).strip()
        if not re.fullmatch(r"[a-z0-9_]{1,64}", field):
            raise ValueError(f"{node_id}: invalid parser field {field!r}")
        parser = str(node.get("parser", "")).strip()
        if parser not in EXTRACTORS:
            raise ValueError(f"{node_id}: unknown parser {parser!r}")
        source = str(node.get("source", "text"))
        if source not in ("text", "group", "literal", "param"):
            raise ValueError(f"{node_id}: invalid parser source {source!r}")
        out.update(
            {
                "field": field,
                "parser": parser,
                "source": source,
                "group": str(node.get("group", "")),
                "value": node.get("value", ""),
                "required": _bool_value(node.get("required", False)),
                "default": node.get("default", None),
            }
        )
        transform = node.get("transform")
        if transform:
            if transform not in TRANSFORMS:
                raise ValueError(f"{node_id}: unknown transform {transform!r}")
            out["transform"] = transform
    elif node_type == "router":
        selector = node.get("selector") or {"field": "operation"}
        if not isinstance(selector, dict):
            raise ValueError(f"{node_id}: selector must be an object")
        allowed = {"field", "param", "config", "parser", "selector", "default"}
        unknown = set(selector) - allowed
        if unknown:
            raise ValueError(f"{node_id}: unsupported selector keys {sorted(unknown)}")
        if selector.get("parser") and selector.get("parser") not in EXTRACTORS:
            raise ValueError(f"{node_id}: unknown selector parser {selector.get('parser')!r}")
        if selector.get("selector") and selector.get("selector") not in SELECTORS:
            raise ValueError(f"{node_id}: unknown selector {selector.get('selector')!r}")
        out["selector"] = selector
    elif node_type == "parser_apply":
        field = str(node.get("field", "")).strip()
        if not re.fullmatch(r"[a-z0-9_]{1,64}", field):
            raise ValueError(f"{node_id}: invalid parser field {field!r}")
        out["field"] = field
        out["parser_entry"] = str(node.get("parser_entry", "")).strip()
        out["required"] = _bool_value(node.get("required", False))
        out["default"] = node.get("default", None)
    elif node_type == "parser_literal":
        out["value"] = str(node.get("value", ""))
        out["ignore_case"] = _bool_value(node.get("ignore_case", False))
    elif node_type == "parser_regex":
        pattern = str(node.get("pattern", ""))
        if not pattern:
            raise ValueError(f"{node_id}: regex pattern is required")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"{node_id}: invalid regex: {exc}")
        out["pattern"] = pattern
        out["group"] = str(node.get("group", "0") or "0")
        out["scan"] = _bool_value(node.get("scan", False))
        out["ignore_case"] = _bool_value(node.get("ignore_case", False))
        transform = node.get("transform")
        if transform:
            if transform not in TRANSFORMS:
                raise ValueError(f"{node_id}: unknown transform {transform!r}")
            out["transform"] = transform
    elif node_type == "parser_builtin":
        parser = str(node.get("parser", "")).strip()
        if parser not in EXTRACTORS:
            raise ValueError(f"{node_id}: unknown parser {parser!r}")
        out["parser"] = parser
        transform = node.get("transform")
        if transform:
            if transform not in TRANSFORMS:
                raise ValueError(f"{node_id}: unknown transform {transform!r}")
            out["transform"] = transform
    elif node_type == "parser_ref":
        parser_id = str(node.get("parser", "")).strip()
        if not parser_id:
            raise ValueError(f"{node_id}: parser library id is required")
        if PARSER_PROGRAMS and parser_id not in PARSER_PROGRAMS:
            raise ValueError(f"{node_id}: unknown parser library id {parser_id!r}")
        out["parser"] = parser_id
    elif node_type == "parser_lexicon":
        values = node.get("values")
        if not isinstance(values, dict) or not values:
            raise ValueError(f"{node_id}: lexicon values must be a non-empty object")
        cleaned = {}
        for key, value in values.items():
            if not isinstance(value, (str, int, float, bool)) and value is not None:
                raise ValueError(f"{node_id}: lexicon value for {key!r} must be scalar")
            cleaned[str(key)] = value
        out["values"] = cleaned
        out["scan"] = _bool_value(node.get("scan", False))
        out["ignore_case"] = _bool_value(node.get("ignore_case", True))
        out["prefix_match"] = _bool_value(node.get("prefix_match", False))
    elif node_type == "parser_regex_replace":
        pattern = str(node.get("pattern", ""))
        if pattern:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"{node_id}: invalid replace regex: {exc}")
        out["pattern"] = pattern
        out["replacement"] = str(node.get("replacement", ""))
        out["ignore_case"] = _bool_value(node.get("ignore_case", True))
    elif node_type == "parser_const":
        out["value"] = node.get("value")
    elif node_type == "parser_nonempty":
        pass
    elif node_type == "parser_text":
        pass
    elif node_type == "parser_group":
        out["group"] = str(node.get("group", ""))
    elif node_type == "parser_param":
        out["param"] = str(node.get("param", ""))
    elif node_type == "parser_digits":
        pass
    elif node_type == "parser_number_words":
        pass
    elif node_type == "parser_aggregate":
        op = str(node.get("op", "sum"))
        if op not in ("sum", "product", "first", "join"):
            raise ValueError(f"{node_id}: unsupported aggregate op {op!r}")
        out["op"] = op
        out["separator"] = str(node.get("separator", " "))
    elif node_type == "parser_default":
        out["value"] = node.get("value")
    elif node_type == "parser_search":
        pass
    elif node_type in ("parser_sequence", "parser_choice", "parser_optional", "parser_many", "parser_end"):
        if node_type == "parser_many":
            out["min"] = max(0, int(node.get("min", 0) or 0))
            out["max"] = max(1, int(node.get("max", 100) or 100))
    elif node_type == "parser_map":
        transform = str(node.get("transform", "")).strip()
        if transform not in TRANSFORMS:
            raise ValueError(f"{node_id}: unknown transform {transform!r}")
        out["transform"] = transform
    elif node_type == "parser_capture":
        field = str(node.get("field", "")).strip()
        if not re.fullmatch(r"[a-z0-9_]{1,64}", field):
            raise ValueError(f"{node_id}: invalid capture field {field!r}")
        out["field"] = field
    elif node_type == "reply":
        out["message"] = node.get("message", "")
        _validate_binding(out["message"], f"{node_id}.message")
    else:
        definition = dict(node)
        definition["kind"] = node_type
        _validate_action_definition(definition, node_id)
        for key, value in node.items():
            if key not in ("id", "type"):
                out[key] = value
    return out


def normalize_graph_edges(edges, node_ids):
    if not isinstance(edges, list):
        raise ValueError("edges must be a list")
    out = []
    seen = set()
    for index, edge in enumerate(edges):
        if not isinstance(edge, dict):
            raise ValueError(f"edge #{index} must be an object")
        source = str(edge.get("from", "")).strip()
        target = str(edge.get("to", "")).strip()
        if source not in node_ids:
            raise ValueError(f"edge #{index}: unknown source {source!r}")
        if target not in node_ids:
            raise ValueError(f"edge #{index}: unknown target {target!r}")
        case = edge.get("case")
        case = None if case in (None, "") else str(case)
        port = edge.get("port")
        port = None if port in (None, "") else str(port)
        key = (source, case, port)
        if key in seen:
            raise ValueError(f"duplicate edge from {source} case {case!r} port {port!r}")
        seen.add(key)
        item = {"from": source, "to": target}
        if case is not None:
            item["case"] = case
        if port is not None:
            item["port"] = port
        out.append(item)
    return out


def validate_graph_acyclic(node_ids, edges):
    outgoing = {node_id: [] for node_id in node_ids}
    for edge in edges:
        outgoing[edge["from"]].append(edge["to"])
    visiting = set()
    visited = set()

    def visit(node_id):
        if node_id in visited:
            return
        if node_id in visiting:
            raise ValueError(f"graph cycle detected at {node_id}")
        visiting.add(node_id)
        for target in outgoing.get(node_id, []):
            visit(target)
        visiting.remove(node_id)
        visited.add(node_id)

    for node_id in node_ids:
        visit(node_id)


def normalize_rule_graph(rule, rule_id):
    nodes_raw = rule.get("nodes")
    if not isinstance(nodes_raw, list) or not nodes_raw:
        raise ValueError(f"{rule_id}: nodes must be a non-empty list")
    nodes = [normalize_graph_node(node, index) for index, node in enumerate(nodes_raw)]
    node_ids = [node["id"] for node in nodes]
    if len(node_ids) != len(set(node_ids)):
        raise ValueError(f"{rule_id}: duplicate node id")
    for node in nodes:
        if node.get("type") == "parser_apply":
            parser_entry = node.get("parser_entry")
            if not parser_entry:
                raise ValueError(f"{rule_id}.{node['id']}: parser_entry is required")
            if parser_entry not in node_ids:
                raise ValueError(f"{rule_id}.{node['id']}: unknown parser_entry {parser_entry!r}")
    edges = normalize_graph_edges(rule.get("edges") or [], set(node_ids))
    validate_graph_acyclic(set(node_ids), edges)
    entry = str(rule.get("entry", "")).strip()
    if not entry:
        entry = node_ids[0]
    if entry not in node_ids:
        raise ValueError(f"{rule_id}: unknown entry node {entry!r}")
    params = normalize_rule_params(rule.get("params") or {})
    return nodes, edges, entry, params


def normalize_parser_program(parser_id, program):
    if not isinstance(program, dict):
        raise ValueError(f"parser {parser_id}: program must be an object")
    nodes_raw = program.get("nodes")
    if not isinstance(nodes_raw, list) or not nodes_raw:
        raise ValueError(f"parser {parser_id}: nodes must be a non-empty list")
    nodes = []
    for index, node in enumerate(nodes_raw):
        normalized = normalize_graph_node(node, index)
        if normalized["type"] not in PARSER_EXPRESSION_TYPES:
            raise ValueError(f"parser {parser_id}.{normalized['id']}: {normalized['type']} is not a parser expression node")
        nodes.append(normalized)
    node_ids = {node["id"] for node in nodes}
    if len(node_ids) != len(nodes):
        raise ValueError(f"parser {parser_id}: duplicate node id")
    edges = normalize_graph_edges(program.get("edges") or [], node_ids)
    validate_graph_acyclic(node_ids, edges)
    entry = str(program.get("entry", "")).strip()
    if not entry:
        entry = nodes[0]["id"]
    if entry not in node_ids:
        raise ValueError(f"parser {parser_id}: unknown entry node {entry!r}")
    return {"entry": entry, "nodes": nodes, "edges": edges}


def validate_parser_program_refs(programs):
    refs = {}
    for parser_id, program in programs.items():
        targets = []
        for node in program.get("nodes") or []:
            if node.get("type") == "parser_ref":
                target = node.get("parser")
                if target not in programs:
                    raise ValueError(f"parser {parser_id}.{node['id']}: unknown referenced parser {target!r}")
                targets.append(target)
        refs[parser_id] = targets
    visiting = set()
    visited = set()

    def visit(parser_id):
        if parser_id in visited:
            return
        if parser_id in visiting:
            raise ValueError(f"parser reference cycle detected at {parser_id}")
        visiting.add(parser_id)
        for target in refs.get(parser_id, []):
            visit(target)
        visiting.remove(parser_id)
        visited.add(parser_id)

    for parser_id in programs:
        visit(parser_id)


def normalize_parser_programs(payload):
    programs = payload.get("parsers") if isinstance(payload, dict) else payload
    if not isinstance(programs, dict):
        raise ValueError("parsers must be an object")
    global PARSER_PROGRAMS
    previous = PARSER_PROGRAMS
    PARSER_PROGRAMS = {str(parser_id): {} for parser_id in programs}
    try:
        normalized = {}
        for parser_id, program in programs.items():
            parser_id = str(parser_id)
            normalized[parser_id] = normalize_parser_program(parser_id, program)
        validate_parser_program_refs(normalized)
        return normalized
    finally:
        PARSER_PROGRAMS = previous


def load_parser_programs():
    global PARSER_PROGRAMS, PARSER_PROGRAMS_ERROR
    try:
        with open(PARSERS_FILE, encoding="utf-8") as handle:
            payload = json.load(handle)
        PARSER_PROGRAMS = normalize_parser_programs(payload)
        PARSER_PROGRAMS_ERROR = ""
    except FileNotFoundError:
        PARSER_PROGRAMS = normalize_parser_programs({"parsers": DEFAULT_PARSER_PROGRAMS})
        PARSER_PROGRAMS_ERROR = "using defaults (file missing)"
    except Exception as exc:
        PARSER_PROGRAMS = normalize_parser_programs({"parsers": DEFAULT_PARSER_PROGRAMS})
        PARSER_PROGRAMS_ERROR = f"using defaults: {exc}"
        print(f"parser programs error: {exc}", flush=True)
    return PARSER_PROGRAMS


def save_parser_programs(payload):
    programs = normalize_parser_programs(payload)
    os.makedirs(os.path.dirname(PARSERS_FILE), exist_ok=True)
    if os.path.exists(PARSERS_FILE):
        shutil.copyfile(PARSERS_FILE, PARSERS_FILE + ".bak")
    temp_path = PARSERS_FILE + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(
            {"version": 1, "parsers": programs},
            handle,
            ensure_ascii=False,
            indent=2,
        )
    os.replace(temp_path, PARSERS_FILE)
    load_parser_programs()
    return programs


def _graph_outgoing(edges):
    outgoing = {}
    for edge in edges:
        outgoing.setdefault(edge["from"], []).append(edge)
    return outgoing


def _graph_next(outgoing, node_id, case=None):
    edges = outgoing.get(node_id) or []
    if case is not None:
        for edge in edges:
            if edge.get("case") == str(case):
                return edge
        return None
    for edge in edges:
        if "case" not in edge:
            return edge
    return edges[0] if len(edges) == 1 else None


def _router_value(selector, text, params, fields):
    if not isinstance(selector, dict):
        return None
    value = None
    if selector.get("field"):
        value = (fields or {}).get(selector.get("field"))
    elif selector.get("param") or selector.get("config"):
        key = selector.get("param", selector.get("config"))
        value = (params or {}).get(key)
    elif selector.get("parser"):
        parser = EXTRACTORS.get(selector.get("parser"))
        value = parser(text) if parser else None
    elif selector.get("selector"):
        selector_fn = SELECTORS.get(selector.get("selector"))
        value = selector_fn(text, params, fields) if selector_fn else None
    if value is None or value == "":
        value = selector.get("default")
    return value


def _parser_value(node, text, params, match):
    source = node.get("source", "text")
    raw = None
    if source == "group":
        group = node.get("group") or ""
        if match and group:
            raw = match.groupdict().get(group)
    elif source == "literal":
        raw = node.get("value", "")
    elif source == "param":
        raw = (params or {}).get(node.get("value", ""))
    else:
        raw = text
    parser = EXTRACTORS.get(node.get("parser"))
    try:
        value = parser(raw) if parser else raw
    except Exception as exc:
        print("graph parser error", node.get("id"), exc, flush=True)
        value = None
    transform = node.get("transform")
    if value is not None and transform:
        transform_fn = TRANSFORMS.get(transform)
        if transform_fn:
            try:
                value = transform_fn(value, text, params, {})
            except (TypeError, ValueError):
                value = None
    if value is None or value == "":
        default = node.get("default")
        if default is not None and default != "":
            value = default
    return value


def _parser_port_index(port):
    if not port:
        return 0
    text = str(port)
    if ":" in text:
        text = text.rsplit(":", 1)[1]
    try:
        return int(text)
    except ValueError:
        return 0


def _parser_children(outgoing, node_id, prefix):
    edges = [
        edge
        for edge in (outgoing.get(node_id) or [])
        if str(edge.get("port", "")).startswith(prefix)
    ]
    edges.sort(key=lambda edge: _parser_port_index(edge.get("port")))
    return [edge["to"] for edge in edges]


def _parser_ok(value=None, pos=0, captures=None):
    return {
        "ok": True,
        "value": value,
        "pos": pos,
        "captures": captures or {},
        "error": None,
    }


def _parser_fail(pos=0, error=""):
    return {
        "ok": False,
        "value": None,
        "pos": pos,
        "captures": {},
        "error": error,
    }


def _merge_captures(target, source):
    for key, value in (source or {}).items():
        target[key] = value


def _parse_parser_program(parser_id, text, pos, state):
    program = PARSER_PROGRAMS.get(parser_id)
    if not program:
        return _parser_fail(pos, f"unknown parser program {parser_id!r}")
    nodes = {node["id"]: node for node in program.get("nodes") or []}
    outgoing = _graph_outgoing(program.get("edges") or [])
    sub_state = dict(state)
    sub_state["namespace"] = state.get("namespace", "") + "/" + str(parser_id)
    sub_state["memo"] = state.get("memo") or {}
    result = _parse_expression_node(
        program.get("entry"),
        text,
        pos,
        nodes,
        outgoing,
        sub_state,
    )
    state["steps"] = sub_state.get("steps", state.get("steps", 0))
    return result


def _parse_expression_node(node_id, text, pos, nodes, outgoing, state):
    if state["steps"] > 10000:
        return _parser_fail(pos, "parser step limit reached")
    state["steps"] += 1
    memo_key = (state.get("namespace", ""), node_id, pos)
    if memo_key in state["memo"]:
        return state["memo"][memo_key]
    node = nodes.get(node_id)
    if not node:
        result = _parser_fail(pos, f"missing parser node {node_id}")
        state["memo"][memo_key] = result
        return result
    node_type = node.get("type")
    result = _parser_fail(pos, f"unsupported parser node {node_type}")
    if node_type == "parser_literal":
        literal = str(node.get("value", ""))
        segment = text[pos : pos + len(literal)]
        if node.get("ignore_case"):
            matched = segment.lower() == literal.lower()
        else:
            matched = segment == literal
        result = _parser_ok(literal, pos + len(literal)) if matched else _parser_fail(pos, f"expected {literal!r}")
    elif node_type == "parser_regex":
        try:
            flags = re.IGNORECASE if node.get("ignore_case") else 0
            regex = re.compile(node.get("pattern", ""), flags)
            match = regex.search(text, pos) if node.get("scan") else regex.match(text, pos)
        except re.error as exc:
            match = None
            result = _parser_fail(pos, f"regex error: {exc}")
        if match:
            group = node.get("group", "0") or "0"
            try:
                value = match.group(int(group)) if group.isdigit() else match.group(group)
            except (IndexError, KeyError):
                value = None
            if value is not None and node.get("transform"):
                transform = TRANSFORMS.get(node["transform"])
                if transform:
                    value = transform(value, text, {}, {})
            if value is None:
                result = _parser_fail(pos, "regex group has no value")
            else:
                result = _parser_ok(value, match.end())
    elif node_type == "parser_builtin":
        parser = EXTRACTORS.get(node.get("parser"))
        value = parser(text[pos:]) if parser else None
        if value is None or value == "":
            result = _parser_fail(pos, "builtin parser did not match")
        else:
            if node.get("transform"):
                transform = TRANSFORMS.get(node["transform"])
                if transform:
                    value = transform(value, text, {}, {})
            result = _parser_ok(value, len(text))
    elif node_type == "parser_search":
        children = _parser_children(outgoing, node_id, "item:")
        if not children:
            result = _parser_fail(pos, "search has no input")
        else:
            result = _parser_fail(pos, "search found no match")
            for cursor in range(pos, len(text) + 1):
                child_result = _parse_expression_node(children[0], text, cursor, nodes, outgoing, state)
                if child_result["ok"]:
                    result = child_result
                    break
    elif node_type == "parser_lexicon":
        values = node.get("values") or {}
        keys = sorted(values.keys(), key=len, reverse=True)
        ignore_case = _bool_value(node.get("ignore_case", True))
        prefix_match = _bool_value(node.get("prefix_match", False))
        scan = _bool_value(node.get("scan", False))
        found = None
        positions = range(pos, len(text) + 1) if scan else [pos]
        for cursor in positions:
            haystack = text[cursor:]
            haystack_cmp = haystack.lower() if ignore_case else haystack
            for key in keys:
                key_cmp = key.lower() if ignore_case else key
                if prefix_match:
                    matched = haystack_cmp.startswith(key_cmp)
                else:
                    matched = haystack_cmp[: len(key_cmp)] == key_cmp
                if matched:
                    found = (cursor, cursor + len(key), values[key])
                    break
            if found:
                break
        if found:
            result = _parser_ok(found[2], found[1])
        else:
            result = _parser_fail(pos, "lexicon entry not found")
    elif node_type == "parser_regex_replace":
        children = _parser_children(outgoing, node_id, "item:")
        if not children:
            result = _parser_fail(pos, "regex_replace has no input")
        else:
            child_result = _parse_expression_node(children[0], text, pos, nodes, outgoing, state)
            if child_result["ok"]:
                flags = re.IGNORECASE if node.get("ignore_case") else 0
                try:
                    value = re.sub(
                        node.get("pattern", ""),
                        node.get("replacement", ""),
                        str(child_result.get("value") or ""),
                        flags=flags,
                    )
                    result = _parser_ok(value, child_result["pos"], child_result.get("captures"))
                except re.error as exc:
                    result = _parser_fail(pos, f"regex_replace error: {exc}")
            else:
                result = child_result
    elif node_type == "parser_const":
        children = _parser_children(outgoing, node_id, "item:")
        if not children:
            result = _parser_fail(pos, "const has no input")
        else:
            child_result = _parse_expression_node(children[0], text, pos, nodes, outgoing, state)
            if child_result["ok"]:
                result = _parser_ok(node.get("value"), child_result["pos"], child_result.get("captures"))
            else:
                result = child_result
    elif node_type == "parser_nonempty":
        children = _parser_children(outgoing, node_id, "item:")
        if not children:
            result = _parser_fail(pos, "nonempty has no input")
        else:
            child_result = _parse_expression_node(children[0], text, pos, nodes, outgoing, state)
            value = child_result.get("value")
            if child_result["ok"] and value not in (None, ""):
                result = child_result
            else:
                result = _parser_fail(pos, "nonempty value is missing")
    elif node_type == "parser_text":
        result = _parser_ok(text, pos)
    elif node_type == "parser_group":
        match = state.get("match")
        group = node.get("group", "")
        value = None
        if match is not None:
            try:
                value = match.group(int(group)) if str(group).isdigit() else match.group(group)
            except (IndexError, KeyError):
                value = None
        result = _parser_ok(value, pos) if value not in (None, "") else _parser_fail(pos, "group value is missing")
    elif node_type == "parser_param":
        value = (state.get("params") or {}).get(node.get("param"))
        result = _parser_ok(value, pos) if value not in (None, "") else _parser_fail(pos, "param value is missing")
    elif node_type == "parser_digits":
        match = re.match(r"\d+", text[pos:])
        if match:
            end = pos + len(match.group(0))
            space = re.match(r"\s+", text[end:])
            if space:
                end += len(space.group(0))
            result = _parser_ok(int(match.group(0)), end)
        else:
            result = _parser_fail(pos, "digits not found")
    elif node_type == "parser_number_words":
        cursor = pos
        words = []
        while True:
            match = re.match(r"([а-я]+)", text[cursor:])
            if not match:
                break
            word = match.group(1)
            if word not in RU_NUMBERS:
                break
            words.append(word)
            cursor += len(word)
            space = re.match(r"\s+", text[cursor:])
            if space:
                cursor += len(space.group(0))
        value = parse_ru_number(words) if words else None
        if value is None:
            result = _parser_fail(pos, "number words not found")
        else:
            result = _parser_ok(value, cursor)
    elif node_type == "parser_aggregate":
        children = _parser_children(outgoing, node_id, "item:")
        if not children:
            result = _parser_fail(pos, "aggregate has no input")
        else:
            child_result = _parse_expression_node(children[0], text, pos, nodes, outgoing, state)
            if not child_result["ok"]:
                result = child_result
            else:
                value = child_result.get("value")
                op = node.get("op", "sum")
                try:
                    if op == "sum":
                        value = sum(int(item) for item in (value or []))
                    elif op == "product":
                        product = 1
                        for item in value or []:
                            product *= int(item)
                        value = product
                    elif op == "first":
                        value = (value or [None])[0]
                    elif op == "join":
                        value = str(node.get("separator", " ")).join(str(item) for item in (value or []))
                    result = _parser_ok(value, child_result["pos"], child_result.get("captures"))
                except (TypeError, ValueError, IndexError):
                    result = _parser_fail(pos, "aggregate failed")
    elif node_type == "parser_default":
        children = _parser_children(outgoing, node_id, "item:")
        if children:
            child_result = _parse_expression_node(children[0], text, pos, nodes, outgoing, state)
            if child_result["ok"]:
                result = child_result
            else:
                result = _parser_ok(node.get("value"), pos)
        else:
            result = _parser_ok(node.get("value"), pos)
    elif node_type == "parser_ref":
        result = _parse_parser_program(node.get("parser"), text, pos, state)
    elif node_type == "parser_sequence":
        children = _parser_children(outgoing, node_id, "item:")
        if not children:
            result = _parser_ok([], pos)
        else:
            current = pos
            values = []
            captures = {}
            ok = True
            for child in children:
                child_result = _parse_expression_node(child, text, current, nodes, outgoing, state)
                if not child_result["ok"]:
                    result = _parser_fail(current, child_result.get("error", "sequence item failed"))
                    ok = False
                    break
                current = child_result["pos"]
                values.append(child_result["value"])
                _merge_captures(captures, child_result.get("captures"))
            if ok:
                result = _parser_ok(values, current, captures)
    elif node_type == "parser_choice":
        children = _parser_children(outgoing, node_id, "branch:")
        result = _parser_fail(pos, "choice has no matching branch")
        for child in children:
            child_result = _parse_expression_node(child, text, pos, nodes, outgoing, state)
            if child_result["ok"]:
                result = child_result
                break
    elif node_type == "parser_optional":
        children = _parser_children(outgoing, node_id, "item:")
        if not children:
            result = _parser_ok(None, pos)
        else:
            child_result = _parse_expression_node(children[0], text, pos, nodes, outgoing, state)
            result = child_result if child_result["ok"] else _parser_ok(None, pos)
    elif node_type == "parser_many":
        children = _parser_children(outgoing, node_id, "item:")
        if not children:
            result = _parser_ok([], pos)
        else:
            minimum = int(node.get("min", 0) or 0)
            maximum = int(node.get("max", 100) or 100)
            current = pos
            values = []
            captures = {}
            while len(values) < maximum:
                child_result = _parse_expression_node(children[0], text, current, nodes, outgoing, state)
                if not child_result["ok"]:
                    break
                if child_result["pos"] <= current:
                    break
                current = child_result["pos"]
                values.append(child_result["value"])
                _merge_captures(captures, child_result.get("captures"))
            if len(values) < minimum:
                result = _parser_fail(pos, "too few repeats")
            else:
                result = _parser_ok(values, current, captures)
    elif node_type == "parser_map":
        children = _parser_children(outgoing, node_id, "item:")
        if not children:
            result = _parser_fail(pos, "map has no input")
        else:
            child_result = _parse_expression_node(children[0], text, pos, nodes, outgoing, state)
            if child_result["ok"]:
                transform = TRANSFORMS.get(node.get("transform"))
                value = child_result["value"]
                if transform:
                    value = transform(value, text, {}, child_result.get("captures") or {})
                result = _parser_ok(value, child_result["pos"], child_result.get("captures"))
            else:
                result = child_result
    elif node_type == "parser_capture":
        children = _parser_children(outgoing, node_id, "item:")
        if not children:
            result = _parser_fail(pos, "capture has no input")
        else:
            child_result = _parse_expression_node(children[0], text, pos, nodes, outgoing, state)
            if child_result["ok"]:
                captures = dict(child_result.get("captures") or {})
                captures[node.get("field")] = child_result.get("value")
                result = _parser_ok(child_result.get("value"), child_result["pos"], captures)
            else:
                result = child_result
    elif node_type == "parser_end":
        result = _parser_ok(None, pos) if pos >= len(text) else _parser_fail(pos, "expected end of input")
    state["memo"][memo_key] = result
    return result


def preview_graph_fields(rule, text):
    normalized = normalize_intent_text(text)
    parser_text = prepare_parser_text(text)
    match = None
    if (rule.get("match") or {}).get("type") == "regex":
        try:
            match = re.search((rule.get("match") or {}).get("value", ""), normalized)
        except re.error:
            match = None
    params = rule.get("params") or {}
    fields = {}
    nodes = {node["id"]: node for node in rule.get("nodes") or []}
    outgoing = _graph_outgoing(rule.get("edges") or [])
    for node in rule.get("nodes") or []:
        if node.get("type") == "parser":
            value = _parser_value(node, text, params, match)
            if value is not None and value != "":
                fields[node.get("field")] = value
        elif node.get("type") == "parser_apply" and node.get("parser_entry"):
            result = _parse_expression_node(
                node["parser_entry"],
                parser_text,
                0,
                nodes,
                outgoing,
                {"steps": 0, "memo": {}, "match": match, "params": params},
            )
            if result["ok"]:
                _merge_captures(fields, result.get("captures"))
                if node.get("field") and node["field"] not in fields and result.get("value") is not None:
                    fields[node["field"]] = result["value"]
    return fields


def _preview_action_node(node, text, params, fields):
    node_type = node.get("type")
    if node_type == "reply":
        message = _binding_value(node.get("message"), text, params, fields)
        return {
            "kind": "reply",
            "message": _format_message(
                message or "", **_context_values(text, params, fields)
            ),
        }
    if node_type == "mcp_call":
        args, missing = _build_bindings(
            node.get("args") or {}, text, params, fields
        )
        return {
            "kind": "mcp_call",
            "server": node.get("server", "assistant"),
            "tool": node.get("tool", ""),
            "args": args,
            "missing": missing,
        }
    if node_type == "ha_service":
        entity = _binding_value(node.get("entity"), text, params, fields)
        data, missing = _build_bindings(
            node.get("data") or {}, text, params, fields
        )
        return {
            "kind": "ha_service",
            "domain": node.get("domain", ""),
            "service": node.get("service", ""),
            "entity": entity,
            "data": data,
            "missing": missing,
        }
    if node_type == "http_json":
        body, missing = _build_bindings(
            node.get("body") or {}, text, params, fields
        )
        return {
            "kind": "http_json",
            "endpoint": node.get("endpoint", ""),
            "body": body,
            "missing": missing,
        }
    if node_type == "local":
        return {"kind": "local", "handler": node.get("handler", "")}
    return {"kind": node_type}


def preview_rule_execution(rule, text):
    nodes = {node["id"]: node for node in rule.get("nodes") or []}
    edges = rule.get("edges") or []
    outgoing = _graph_outgoing(edges)
    current = rule.get("entry") or (next(iter(nodes)) if nodes else None)
    params = rule.get("params") or {}
    fields = {}
    steps = []
    normalized = normalize_intent_text(text)
    parser_text = prepare_parser_text(text)
    match = None
    if (rule.get("match") or {}).get("type") == "regex":
        try:
            match = re.search((rule.get("match") or {}).get("value", ""), normalized)
        except re.error:
            match = None
    preview = {
        "normalized": normalized,
        "matched": rule.get("id"),
        "entry": current,
        "params": params,
        "fields": fields,
        "steps": steps,
        "would_execute": False,
    }
    if not current:
        preview["error"] = "empty graph"
        return preview
    visited = 0
    while current and visited < 100:
        visited += 1
        node = nodes.get(current)
        if not node:
            preview["error"] = f"missing node {current}"
            return preview
        node_type = node.get("type")
        if node_type == "parser":
            value = _parser_value(node, text, params, match)
            step = {
                "node": current,
                "type": "parser",
                "field": node.get("field"),
                "parser": node.get("parser"),
                "value": value,
            }
            missing = value is None or value == ""
            step["missing"] = missing
            steps.append(step)
            if missing:
                if _bool_value(node.get("required", False)):
                    edge = _graph_next(outgoing, current, "missing")
                    if edge:
                        current = edge["to"]
                        continue
                    preview["error"] = f"required parser {node.get('field')} is missing"
                    return preview
                edge = _graph_next(outgoing, current, "missing")
                if edge:
                    current = edge["to"]
                    continue
            else:
                fields[node["field"]] = value
            edge = _graph_next(outgoing, current)
            if not edge:
                preview["error"] = f"parser {current} has no next node"
                return preview
            current = edge["to"]
        elif node_type == "parser_apply":
            result = _parse_expression_node(
                node.get("parser_entry"),
                parser_text,
                0,
                nodes,
                outgoing,
                {"steps": 0, "memo": {}, "match": match, "params": params},
            )
            steps.append(
                {
                    "node": current,
                    "type": "parser_apply",
                    "field": node.get("field"),
                    "parser_entry": node.get("parser_entry"),
                    "ok": result["ok"],
                    "value": result.get("value"),
                    "captures": result.get("captures"),
                    "pos": result.get("pos"),
                    "error": result.get("error"),
                }
            )
            if result["ok"]:
                _merge_captures(fields, result.get("captures"))
                if node.get("field") and node["field"] not in fields and result.get("value") is not None:
                    fields[node["field"]] = result["value"]
                edge = _graph_next(outgoing, current)
                if not edge:
                    preview["error"] = f"parser_apply {current} has no next node"
                    return preview
                current = edge["to"]
            else:
                if not _bool_value(node.get("required", False)):
                    if node.get("field") and node.get("default") is not None:
                        fields[node["field"]] = node.get("default")
                    edge = _graph_next(outgoing, current)
                    if edge:
                        current = edge["to"]
                        continue
                    preview["error"] = f"parser_apply {current} has no next node"
                    return preview
                edge = _graph_next(outgoing, current, "missing")
                if edge:
                    current = edge["to"]
                    continue
                preview["error"] = f"parser_apply {current} failed: {result.get('error')}"
                return preview
        elif node_type == "router":
            value = _router_value(node.get("selector"), text, params, fields)
            case = "default" if value in (None, "") else str(value)
            edge = _graph_next(outgoing, current, case)
            if not edge and case != "default":
                edge = _graph_next(outgoing, current, "default")
            steps.append(
                {
                    "node": current,
                    "type": "router",
                    "value": value,
                    "case": case,
                    "target": edge["to"] if edge else None,
                }
            )
            if not edge:
                preview["error"] = f"router {current} has no case {case!r}"
                return preview
            current = edge["to"]
        else:
            plan = _preview_action_node(node, text, params, fields)
            steps.append({"node": current, **plan})
            preview["final"] = {"node": current, **plan}
            empty_reply = plan.get("kind") == "reply" and not plan.get("message")
            preview["would_execute"] = (not plan.get("missing")) and not empty_reply
            return preview
    preview["error"] = "graph step limit reached"
    return preview


async def execute_rule_graph(rule, text):
    nodes = {node["id"]: node for node in rule.get("nodes") or []}
    edges = rule.get("edges") or []
    outgoing = _graph_outgoing(edges)
    current = rule.get("entry") or (next(iter(nodes)) if nodes else None)
    params = rule.get("params") or {}
    fields = {}
    normalized = normalize_intent_text(text)
    parser_text = prepare_parser_text(text)
    match = None
    if (rule.get("match") or {}).get("type") == "regex":
        try:
            match = re.search((rule.get("match") or {}).get("value", ""), normalized)
        except re.error:
            match = None
    last_content = ""
    steps = 0
    while current and steps < 100:
        steps += 1
        node = nodes.get(current)
        if not node:
            return ""
        node_type = node.get("type")
        if node_type == "parser":
            value = _parser_value(node, text, params, match)
            if value is None or value == "":
                if _bool_value(node.get("required", False)):
                    edge = _graph_next(outgoing, current, "missing")
                    if edge:
                        current = edge["to"]
                        continue
                    return ""
                edge = _graph_next(outgoing, current, "missing")
                if edge:
                    current = edge["to"]
                    continue
                edge = _graph_next(outgoing, current)
                if edge:
                    current = edge["to"]
                    continue
                return ""
            fields[node["field"]] = value
            edge = _graph_next(outgoing, current)
            if not edge:
                return ""
            current = edge["to"]
        elif node_type == "parser_apply":
            result = _parse_expression_node(
                node.get("parser_entry"),
                parser_text,
                0,
                nodes,
                outgoing,
                {"steps": 0, "memo": {}, "match": match, "params": params},
            )
            if result["ok"]:
                _merge_captures(fields, result.get("captures"))
                if node.get("field") and node["field"] not in fields and result.get("value") is not None:
                    fields[node["field"]] = result["value"]
                edge = _graph_next(outgoing, current)
                if not edge:
                    return ""
                current = edge["to"]
            else:
                if not _bool_value(node.get("required", False)):
                    if node.get("field") and node.get("default") is not None:
                        fields[node["field"]] = node.get("default")
                    edge = _graph_next(outgoing, current)
                    if edge:
                        current = edge["to"]
                        continue
                    return ""
                edge = _graph_next(outgoing, current, "missing")
                if edge:
                    current = edge["to"]
                    continue
                return ""
        elif node_type == "router":
            value = _router_value(node.get("selector"), text, params, fields)
            case = "default" if value in (None, "") else str(value)
            edge = _graph_next(outgoing, current, case)
            if not edge and case != "default":
                edge = _graph_next(outgoing, current, "default")
            if not edge:
                return ""
            current = edge["to"]
        else:
            definition = dict(node)
            definition["kind"] = node_type
            content = await execute_action_definition(
                definition, text, params, fields
            )
            if content:
                last_content = content
                edge = _graph_next(outgoing, current)
                if not edge:
                    return content
                current = edge["to"]
                continue
            edge = _graph_next(outgoing, current, "missing")
            if not edge:
                edge = _graph_next(outgoing, current, "empty")
            if edge:
                current = edge["to"]
                continue
            return ""
    return last_content



INTENT_RULES = []
INTENT_RULES_ERROR = ""


def normalize_intent_text(text: str) -> str:
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[^а-яa-z0-9 ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return strip_wake_words(t)


def normalize_intent_rules(payload):
    rules = payload.get("rules") if isinstance(payload, dict) else payload
    if not isinstance(rules, list):
        raise ValueError("rules must be a list")
    normalized = []
    seen = set()
    for item in rules:
        if not isinstance(item, dict):
            raise ValueError("each rule must be an object")
        rule_id = str(item.get("id", "")).strip()
        if not re.fullmatch(r"[a-z0-9_]{1,64}", rule_id):
            raise ValueError(f"invalid rule id: {rule_id!r}")
        if rule_id in seen:
            raise ValueError(f"duplicate rule id: {rule_id}")
        seen.add(rule_id)
        enabled = bool(item.get("enabled", True))
        try:
            priority = int(item.get("priority", 500))
        except (TypeError, ValueError):
            raise ValueError(f"{rule_id}: priority must be an integer")
        if priority < 0 or priority > 10000:
            raise ValueError(f"{rule_id}: priority must be 0..10000")
        match = item.get("match")
        if not isinstance(match, dict):
            raise ValueError(f"{rule_id}: match must be an object")
        match_type = match.get("type")
        if match_type in ("any", "all"):
            values = match.get("values")
            if not isinstance(values, list):
                raise ValueError(f"{rule_id}: match.values must be a list")
            cleaned = [str(value).strip() for value in values if str(value).strip()]
            if not cleaned:
                raise ValueError(f"{rule_id}: match.values must not be empty")
            match_out = {"type": match_type, "values": cleaned}
        elif match_type == "regex":
            value = str(match.get("value", ""))
            if not value:
                raise ValueError(f"{rule_id}: match.value must not be empty")
            try:
                re.compile(value)
            except re.error as exc:
                raise ValueError(f"{rule_id}: invalid regex: {exc}")
            match_out = {"type": "regex", "value": value}
        else:
            raise ValueError(f"{rule_id}: match.type must be any, all or regex")
        nodes_out, edges_out, entry_out, params_out = normalize_rule_graph(
            item, rule_id
        )
        examples = item.get("examples") or []
        if not isinstance(examples, list):
            examples = []
        visual = item.get("visual") or []
        if not isinstance(visual, list):
            visual = []
        visual_out = []
        for block in visual:
            if not isinstance(block, dict):
                continue
            block_type = str(block.get("type", ""))
            block_value = str(block.get("value", ""))
            if block_type in (
                "literal",
                "any_of",
                "optional",
                "digits",
                "word",
                "space",
                "start",
                "end",
                "boundary",
                "group",
            ):
                visual_out.append({"type": block_type, "value": block_value})
        normalized.append(
            {
                "id": rule_id,
                "enabled": enabled,
                "priority": priority,
                "match": match_out,
                "entry": entry_out,
                "nodes": nodes_out,
                "edges": edges_out,
                "params": params_out,
                "examples": [str(value) for value in examples],
                "visual": visual_out,
            }
        )
    normalized.sort(key=lambda rule: (-rule["priority"], rule["id"]))
    return normalized


def load_intent_rules():
    global INTENT_RULES, INTENT_RULES_ERROR
    try:
        with open(INTENTS_FILE, encoding="utf-8") as handle:
            payload = json.load(handle)
        INTENT_RULES = normalize_intent_rules(payload)
        INTENT_RULES_ERROR = ""
    except FileNotFoundError:
        INTENT_RULES = normalize_intent_rules({"rules": DEFAULT_RULES})
        INTENT_RULES_ERROR = "using defaults (file missing)"
    except Exception as exc:
        INTENT_RULES = normalize_intent_rules({"rules": DEFAULT_RULES})
        INTENT_RULES_ERROR = f"using defaults: {exc}"
        print(f"intent rules error: {exc}", flush=True)
    return INTENT_RULES


def save_intent_rules(payload):
    rules = normalize_intent_rules(payload)
    os.makedirs(os.path.dirname(INTENTS_FILE), exist_ok=True)
    if os.path.exists(INTENTS_FILE):
        shutil.copyfile(INTENTS_FILE, INTENTS_FILE + ".bak")
    temp_path = INTENTS_FILE + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(
            {"version": 1, "rules": rules},
            handle,
            ensure_ascii=False,
            indent=2,
        )
    os.replace(temp_path, INTENTS_FILE)
    load_intent_rules()
    return rules


def intent_rule_matches(rule: dict, normalized: str) -> bool:
    match = rule.get("match") or {}
    match_type = match.get("type")
    if match_type == "any":
        return any(value in normalized for value in match.get("values", []))
    if match_type == "all":
        return all(value in normalized for value in match.get("values", []))
    if match_type == "regex":
        try:
            return bool(re.search(match.get("value", ""), normalized))
        except re.error:
            return False
    return False


def match_intent_rule(text: str, rules=None):
    normalized = normalize_intent_text(text)
    active = rules if rules is not None else INTENT_RULES
    for rule in active or []:
        if not rule.get("enabled"):
            continue
        if intent_rule_matches(rule, normalized):
            return rule
    return None


async def execute_intent_rule(rule: dict, text: str) -> str:
    content = await execute_rule_graph(rule, text)
    params = rule.get("params") or {}
    if not content and params.get("on_empty") == "reply":
        content = params.get("empty_reply") or ""
    return content


async def resolve_intent_rules(text: str):
    """Run matching rules in priority order until an action returns speech.

    A rule can match on a broad trigger, then its action can reject the text by
    returning an empty string. In that case the next matching rule is tried.
    """
    normalized = normalize_intent_text(text)
    for rule in INTENT_RULES or []:
        if not rule.get("enabled"):
            continue
        if not intent_rule_matches(rule, normalized):
            continue
        content = await execute_intent_rule(rule, text)
        if content:
            return rule, content
    return None, ""


load_parser_programs()
load_intent_rules()


ALARM_STOP_RE = re.compile(
    r"\b(стоп|выключ|останов|хватит|замолчи|тихо|прекрати|stop)\b",
    re.IGNORECASE,
)
ALARM_SNOOZE_RE = re.compile(
    r"(\bотлож|snooze|ещ[её]\s+(?:\d+|немного)|подожд\w*)",
    re.IGNORECASE,
)


def parse_alarm_command(text: str):
    t = (text or "").lower().replace("ё", "е")
    if ALARM_SNOOZE_RE.search(t):
        return "snooze"
    if ALARM_STOP_RE.search(t):
        return "stop"
    return None


async def ha_state(entity_id: str) -> dict:
    if not HA_TOKEN:
        return {}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                f"{HA_URL}/api/states/{entity_id}",
                headers={"Authorization": f"Bearer {HA_TOKEN}"},
            )
        if response.status_code == 200:
            return response.json()
    except httpx.HTTPError:
        pass
    return {}


ALARM_SET_RE = re.compile(
    r"(будильник|разбуди|подъем|подъём)", re.IGNORECASE
)


def parse_alarm_set_command(text: str):
    """Local alarm set/list/cancel parsing, before the LLM."""
    t = (text or "").lower().replace("ё", "е")
    if not ALARM_SET_RE.search(t):
        return None
    if re.search(
        r"(отмен|удали|убери|не надо|выключи).*будильник|будильник.*(отмен|удали|убери|не надо)",
        t,
    ):
        return ("alarm_cancel", {})
    if re.search(
        r"(какие|когда|статус|покажи|есть|включен).*будильник|будильник.*(какие|когда|статус|покажи)",
        t,
    ):
        return ("alarm_list", {})

    match = re.search(r"(\d{1,2}[:.]\d{2})", t)
    if match:
        time_phrase = match.group(1)
    else:
        match = re.search(
            r"(\d{1,2})\s*(утра|вечера|дня|ночи|час(?:ов)?)", t
        )
        if match:
            time_phrase = match.group(0)
        else:
            match = re.search(r"(?:на|в|к)\s+(\d{1,2})\b", t)
            if not match:
                return None
            time_phrase = match.group(1)
    return ("alarm_set", {"time": time_phrase, "repeat": t, "label": ""})


def headers():
    return {"Authorization": f"Bearer {OWUI_KEY}", "Content-Type": "application/json"}


def require_bridge_auth(request: Request):
    if not BRIDGE_KEY or BRIDGE_KEY in {"change-me", "changeme"}:
        raise HTTPException(status_code=503, detail="Bridge API key is not configured")
    auth = request.headers.get("authorization", "")
    if not hmac.compare_digest(auth, f"Bearer {BRIDGE_KEY}"):
        raise HTTPException(status_code=401, detail="Unauthorized")


async def owui_models(client: httpx.AsyncClient):
    r = await client.get(f"{OWUI_BASE}/api/v1/models", headers=headers(), timeout=30)
    r.raise_for_status()
    return r.json().get("data", [])


async def mcp_call(server: str, tool: str, arguments: dict) -> str:
    url, key = MCP_SERVERS[server]
    async with streamablehttp_client(
        url, headers={"Authorization": f"Bearer {key}"}
    ) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool, arguments)
            parts = []
            for item in result.content:
                text = getattr(item, "text", None)
                parts.append(text if text is not None else str(item))
            return "\n".join(parts) or '{"status":"ok"}'


async def execute_tool_call(call: dict) -> str:
    name = (call.get("function") or {}).get("name") or ""
    raw = (call.get("function") or {}).get("arguments") or "{}"
    try:
        arguments = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (ValueError, TypeError):
        arguments = {}
    base_name = name.split("_", 1)[1] if name.startswith("assistant_") else name
    if base_name.startswith(("calendar_", "todo_", "reminder_")):
        current_user = get_current_user()
        if current_user not in ALLOWED_USERS:
            return json.dumps(
                {
                    "status": "forbidden",
                    "message": "Пользователь не определён; личные данные недоступны.",
                }
            )
        arguments["user"] = current_user
    for server in MCP_SERVERS:
        prefix = server + "_"
        if name.startswith(prefix):
            try:
                return await mcp_call(server, name[len(prefix) :], arguments)
            except Exception as exc:
                print("tool error", name, exc, flush=True)
                return json.dumps({"status": "error", "message": str(exc)})
    # Some models shorten the tool name and drop the server prefix.
    if "assistant" in MCP_SERVERS and name.startswith(
        ("web_", "music_", "calendar_", "timer_", "alarm_")
    ):
        try:
            return await mcp_call("assistant", name, arguments)
        except Exception as exc:
            print("tool error", name, exc, flush=True)
            return json.dumps({"status": "error", "message": str(exc)})
    if "research" in MCP_SERVERS and name.startswith(
        (
            "run_research",
            "start_research",
            "get_research",
            "academic_search",
            "consensus_evidence",
            "verify_citations",
            "research_",
        )
    ):
        try:
            return await mcp_call("research", name, arguments)
        except Exception as exc:
            print("tool error", name, exc, flush=True)
            return json.dumps({"status": "error", "message": str(exc)})
    if "presentation" in MCP_SERVERS and name.startswith(
        (
            "list_presentation",
            "validate_presentation",
            "create_presentation",
            "get_presentation",
            "compile_presentation",
            "export_presentation",
            "presentation_",
        )
    ):
        try:
            return await mcp_call("presentation", name, arguments)
        except Exception as exc:
            print("tool error", name, exc, flush=True)
            return json.dumps({"status": "error", "message": str(exc)})
    if "home-assistant" in MCP_SERVERS and name.startswith(
        (
            "llm__",
            "intent__",
            "media_player__",
            "todo__",
            "light__",
            "homeassistant__",
            "search__",
            "config__",
            "history__",
            "system_health__",
            "system_log__",
            "assist_satellite__",
        )
    ):
        try:
            return await mcp_call("home-assistant", name, arguments)
        except Exception as exc:
            print("tool error", name, exc, flush=True)
            return json.dumps({"status": "error", "message": str(exc)})
    return json.dumps({"status": "error", "message": f"unknown tool {name}"})


async def owui_chat(client: httpx.AsyncClient, model: str, messages: list, mode: str):
    params = {"function_calling": mode}
    if model in DEEPSEEK_DIRECT_MODELS:
        params["reasoning_effort"] = "none"
        params["thinking"] = {"type": "disabled"}
    payload = {
        "model": model,
        "messages": messages,
        "tool_ids": TOOL_IDS,
        "stream": False,
        "params": params,
    }
    r = None
    for attempt in range(2):
        r = await client.post(
            f"{OWUI_BASE}/api/chat/completions",
            headers=headers(),
            json=payload,
            timeout=MODEL_TIMEOUT,
        )
        if r.status_code == 429 and attempt < 1:
            print("owui rate limited, retrying", flush=True)
            await asyncio.sleep(1.5)
            continue
        break
    if r.status_code >= 400:
        raise HTTPException(
            status_code=502,
            detail=f"Open WebUI error {r.status_code}: {r.text[:300]}",
        )
    return r.json()


async def native_answer(client: httpx.AsyncClient, model: str, messages: list):
    data = {}
    content = ""
    current_model = model
    for _ in range(MAX_TOOL_ROUNDS):
        try:
            data = await owui_chat(client, current_model, messages, "native")
        except (HTTPException, httpx.HTTPError):
            if FALLBACK_MODEL and current_model != FALLBACK_MODEL:
                print("fallback model", FALLBACK_MODEL, flush=True)
                current_model = FALLBACK_MODEL
                data = await owui_chat(client, current_model, messages, "native")
            else:
                raise
        message = ((data.get("choices") or [{}])[0].get("message") or {})
        content = message.get("content") or ""
        calls = message.get("tool_calls") or []
        if not calls:
            break
        messages.append(
            {
                "role": "assistant",
                "content": content,
                "tool_calls": calls,
            }
        )
        for call in calls:
            result = await execute_tool_call(call)
            print("tool", (call.get("function") or {}).get("name"), flush=True)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": result,
                }
            )
    try:
        data["choices"][0]["message"]["content"] = clean_voice_text(content)
    except (KeyError, IndexError, TypeError):
        pass
    if not content.strip():
        try:
            data["choices"][0]["message"]["content"] = "Не удалось выполнить запрос."
        except (KeyError, IndexError, TypeError):
            pass
    return data
