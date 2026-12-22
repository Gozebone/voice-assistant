"""Minimal CalDAV calendar MCP server for the voice assistant.

One Nextcloud account, one shared calendar. Exposes create/read/update/delete
tools with title+date resolution so a voice request can be handled in one
tool round.
"""

import asyncio
import html
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime, time as dt_time, timedelta
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

import caldav
import cyrtranslit
import httpx
import uvicorn
from dateutil import parser as dtparse
from icalendar.prop import vDDDTypes
from mcp.server.fastmcp import FastMCP
from metaphone import doublemetaphone
from rapidfuzz import fuzz
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

TZ = ZoneInfo(os.environ.get("CALENDAR_TZ", "Europe/Moscow"))
CALDAV_URL = os.environ.get("CALDAV_URL", "").rstrip("/") + "/" if os.environ.get("CALDAV_URL") else ""
CALDAV_USERNAME = os.environ.get("CALDAV_USERNAME", "")
CALDAV_PASSWORD = os.environ.get("CALDAV_PASSWORD", "")
CALENDAR_LABEL = os.environ.get("CALENDAR_LABEL", "assistant")
CALENDAR_USER_MAP = json.loads(
    os.environ.get(
        "CALENDAR_USER_MAP",
        '{"user1": "user1", "user2": "user2"}',
    )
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
ALARM_PLAYER = os.environ.get(
    "ALARM_PLAYER", "media_player.voice_speaker"
)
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
OPENROUTER_MODEL = os.environ.get("OPENROUTER_MODEL", "google/gemini-2.5-flash-lite")
OPENROUTER_FALLBACK_MODEL = os.environ.get("OPENROUTER_FALLBACK_MODEL", "google/gemini-3.1-flash-lite")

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
SHOPPING_TODO_ENTITY = os.environ.get("SHOPPING_TODO_ENTITY", "todo.shopping_list")
TODO_USER_MAP = json.loads(
    os.environ.get(
        "TODO_USER_MAP",
        '{"user1": "todo.shopping_user1", "user2": "todo.shopping_user2"}',
    )
)
TODO_DEFAULT_USER = os.environ.get("TODO_DEFAULT_USER", "user1")
WEATHER_ENTITY = os.environ.get("WEATHER_ENTITY", "weather.home")
REMINDER_PLAYER = os.environ.get(
    "REMINDER_PLAYER", "media_player.voice_speaker"
)
REMINDER_DEFAULT_USER = os.environ.get("REMINDER_DEFAULT_USER", "user1")
TTS_ENTITY = os.environ.get("TTS_ENTITY", "tts.silero_tts")
CACHE_DIR = os.environ.get("CACHE_DIR", "/app/cache")
REMINDERS_PATH = os.path.join(CACHE_DIR, "reminders.json")
NEWS_CACHE: dict = {"ts": 0.0, "key": "", "items": []}

LOCK = threading.Lock()
NEWS_LOCK = threading.Lock()
_CLIENT = None
_CALENDARS: dict[str, caldav.Calendar] = {}
TIMERS: dict[str, dict] = {}


def calendar_user(user: str = "") -> str:
    user = (user or CALENDAR_DEFAULT_USER).strip().lower()
    if user not in CALENDAR_USER_MAP:
        raise ValueError(f"unknown calendar user: {user}")
    return user


def calendar_label(user: str = "") -> str:
    user = calendar_user(user)
    return CALENDAR_USER_MAP[user]


def calendar(user: str = "") -> caldav.Calendar:
    global _CLIENT
    user = calendar_user(user)
    name = CALENDAR_USER_MAP[user]
    if name in _CALENDARS:
        return _CALENDARS[name]
    if _CLIENT is None:
        _CLIENT = caldav.DAVClient(
            url=CALDAV_URL, username=CALDAV_USERNAME, password=CALDAV_PASSWORD
        )
    principal = _CLIENT.principal()
    for candidate in principal.calendars():
        if candidate.get_display_name() == name:
            _CALENDARS[name] = candidate
            return candidate
    created = principal.make_calendar(name=name, cal_id=name)
    _CALENDARS[name] = created
    return created


def parse_dt(value: str, *, end_of_day: bool = False):
    """Parse an ISO date/datetime. Naive values are interpreted in CALENDAR_TZ."""
    if not value:
        return None
    s = value.strip()
    try:
        d = dtparse.isoparse(s)
    except ValueError:
        d = dtparse.parse(s, dayfirst=True)
    if isinstance(d, datetime):
        if d.tzinfo is None:
            d = d.replace(tzinfo=TZ)
        if end_of_day and d.hour == 0 and d.minute == 0 and d.second == 0:
            return d
        return d
    if isinstance(d, date):
        return datetime.combine(d, dt_time.min, tzinfo=TZ)
    return d


def iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(timespec="minutes")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def component(event):
    return event.icalendar_component


def event_dict(event) -> dict:
    c = component(event)
    ds = c.get("dtstart")
    de = c.get("dtend")
    start = ds.dt if ds is not None else None
    end = de.dt if de is not None else None
    all_day = isinstance(start, date) and not isinstance(start, datetime)
    uid = str(c.get("uid") or "")
    return {
        "uid": uid,
        "summary": str(c.get("summary") or ""),
        "start": iso(start),
        "end": iso(end),
        "all_day": all_day,
        "recurring": bool(c.get("rrule")),
        "location": str(c.get("location") or ""),
        "description": str(c.get("description") or ""),
    }


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-zа-я0-9]+", (text or "").casefold()) if len(w) >= 3]


def matches(event, query: str) -> bool:
    q = (query or "").strip().casefold()
    if not q:
        return False
    e = event_dict(event)
    text = " ".join((e["summary"], e["description"], e["location"])).casefold()
    if q in text:
        return True
    qt = words(q)
    if not qt:
        return False
    hits = sum(1 for w in qt if w[:4] in text)
    return hits >= max(1, (len(qt) + 1) // 2)


def search(start: datetime, end: datetime, user: str = "") -> list:
    with LOCK:
        events = calendar(user).search(start=start, end=end, event=True, expand=True)
    # expand=True repeats one UID per occurrence; keep one row per UID.
    seen = set()
    out = []
    for ev in events:
        d = event_dict(ev)
        key = d["uid"] or str(ev.url)
        if key in seen:
            continue
        seen.add(key)
        out.append(ev)
    return out


def day_window(date_value: str | None) -> tuple[datetime, datetime]:
    if date_value:
        d = parse_dt(date_value)
        if isinstance(d, datetime):
            base = d.replace(hour=0, minute=0, second=0, microsecond=0)
        else:
            base = datetime.combine(d, dt_time.min, tzinfo=TZ)
        return base - timedelta(days=1), base + timedelta(days=2)
    now = datetime.now(TZ)
    return now - timedelta(days=30), now + timedelta(days=90)


def find_events(title: str, date_value: str | None, user: str = "") -> list:
    start, end = day_window(date_value)
    return [ev for ev in search(start, end, user) if matches(ev, title)]


def resolve(title: str, date_value: str | None, uid: str, user: str = "") -> tuple[object | None, dict | None]:
    if uid:
        try:
            with LOCK:
                ev = calendar(user).event_by_uid(uid)
            return ev, None
        except Exception:
            return None, {"status": "not_found", "message": f"Событие с uid {uid} не найдено."}
    if not title:
        return None, {
            "status": "error",
            "message": "Укажите uid или название события (title).",
        }
    found = find_events(title, date_value, user)
    if not found:
        return None, {
            "status": "not_found",
            "message": f"Событие «{title}» не найдено.",
        }
    if len(found) > 1:
        return None, {
            "status": "ambiguous",
            "message": f"Найдено несколько событий по запросу «{title}». Уточните, какое именно.",
            "candidates": [event_dict(ev) for ev in found[:5]],
        }
    return found[0], None


async def _intent(name: str, data: dict) -> dict:
    if not HA_TOKEN:
        return {
            "status": "error",
            "message": "HA_TOKEN не настроен в assistant-mcp.",
        }
    payload = {
        "name": name,
        "data": data,
        "language": TIMER_LANGUAGE,
        "assistant": None,
        "device_id": TIMER_DEVICE_ID or None,
        "satellite_id": None,
    }
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(
                f"{HA_URL}/api/intent/handle",
                headers={
                    "Authorization": f"Bearer {HA_TOKEN}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as exc:
        return {"status": "error", "message": f"Home Assistant недоступен: {exc}"}


def _duration_text(total_seconds: int) -> str:
    hours, rem = divmod(max(0, int(total_seconds)), 3600)
    minutes, seconds = divmod(rem, 60)
    parts = []
    if hours:
        parts.append(f"{hours} ч")
    if minutes:
        parts.append(f"{minutes} мин")
    if seconds or not parts:
        parts.append(f"{seconds} с")
    return " ".join(parts)


def _active_timers() -> list[dict]:
    now = time.time()
    for key in [k for k, v in TIMERS.items() if v["ends_at"] <= now]:
        TIMERS.pop(key, None)
    return list(TIMERS.values())


def _intent_error(response: dict) -> dict | None:
    if response.get("status") == "error":
        return response
    if response.get("response_type") == "error":
        speech = ((response.get("speech") or {}).get("plain") or {}).get("speech")
        code = (response.get("data") or {}).get("code")
        return {
            "status": "error",
            "message": speech or code or "Не удалось выполнить команду таймера.",
        }
    return None


async def ha_service(service: str, data: dict, return_response: bool = False):
    if not HA_TOKEN:
        raise RuntimeError("HA_TOKEN не настроен в assistant-mcp.")
    url = f"{HA_URL}/api/services/{service}"
    if return_response:
        url += "?return_response=true"
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            url,
            headers={
                "Authorization": f"Bearer {HA_TOKEN}",
                "Content-Type": "application/json",
            },
            json=data,
        )
    r.raise_for_status()
    if return_response:
        body = r.json()
        return body.get("service_response", body)
    return r.json()


async def ha_state(entity_id: str) -> dict:
    if not HA_TOKEN:
        raise RuntimeError("HA_TOKEN не настроен в assistant-mcp.")
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.get(
            f"{HA_URL}/api/states/{entity_id}",
            headers={"Authorization": f"Bearer {HA_TOKEN}"},
        )
    r.raise_for_status()
    return r.json()


async def ha_states() -> list:
    if not HA_TOKEN:
        raise RuntimeError("HA_TOKEN не настроен в assistant-mcp.")
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(
            f"{HA_URL}/api/states",
            headers={"Authorization": f"Bearer {HA_TOKEN}"},
        )
    response.raise_for_status()
    return response.json()


def music_ready() -> dict | None:
    if not MUSIC_PLAYER or not MUSIC_CONFIG_ENTRY:
        return {
            "status": "error",
            "message": "MUSIC_PLAYER или MUSIC_CONFIG_ENTRY не настроены в assistant-mcp.",
        }
    return None


def music_message_for(state: dict) -> str:
    attrs = state.get("attributes") or {}
    title = attrs.get("media_title")
    artist = attrs.get("media_artist")
    if state.get("state") in ("playing", "paused", "buffering") and title:
        by = f" — {artist}" if artist else ""
        verb = "на паузе" if state.get("state") == "paused" else "играет"
        return f"Сейчас {verb}: «{title}»{by}."
    return "Сейчас ничего не играет."


mcp = FastMCP(
    "assistant",
    instructions=(
        "Единый семейный календарь, таймеры, музыка и веб-поиск. "
        "Создавай, изменяй и удаляй события; даты и время передавай в ISO 8601 "
        "с местным часовым поясом. Для изменения или удаления события используй "
        "uid, если он известен, иначе title и date. Для таймеров используй "
        "timer_start, timer_status и timer_cancel. Для музыки — music_play, "
        "music_search и управление. Для свежих фактов, погоды, новостей или "
        "вопросов, в которых не уверен, используй web_search."
    ),
    host="0.0.0.0",
    port=PORT,
    stateless_http=True,
)


@mcp.tool()
def calendar_events(start: str = "", end: str = "", user: str = "") -> dict:
    """Список событий за период. По умолчанию — сегодня.

    start/end: ISO 8601 (например 2026-11-26T00:00:00+03:00). Если end не задан,
    берётся конец дня start.
    """
    start_dt = parse_dt(start) if start else None
    if start_dt is None:
        start_dt = datetime.combine(datetime.now(TZ).date(), dt_time.min, tzinfo=TZ)
    end_dt = parse_dt(end) if end else None
    if end_dt is None:
        end_dt = start_dt + timedelta(days=1)
    if end_dt <= start_dt:
        return {"status": "error", "message": "end должен быть позже start."}
    events = search(start_dt, end_dt, user)
    return {
        "status": "ok",
        "calendar": calendar_label(user),
        "count": len(events),
        "events": [event_dict(ev) for ev in events],
    }


@mcp.tool()
def calendar_find(query: str, date: str = "", user: str = "") -> dict:
    """Найти события по тексту (название/описание/место), опционально за дату.

    date: ISO 8601; если задана, поиск идёт в пределах ±1 дня.
    """
    if not (query or "").strip():
        return {"status": "error", "message": "Укажите query."}
    found = find_events(query, date or None, user)
    if not found:
        return {"status": "not_found", "message": f"События по запросу «{query}» не найдены."}
    return {
        "status": "ok",
        "count": len(found),
        "events": [event_dict(ev) for ev in found[:10]],
    }


@mcp.tool()
def calendar_create(
    summary: str,
    start: str,
    end: str = "",
    all_day: bool = False,
    location: str = "",
    description: str = "",
    user: str = "",
) -> dict:
    """Создать событие. end по умолчанию = start + 1 час.

    summary — название. start/end — ISO 8601. all_day=true для события на весь день.
    """
    start_dt = parse_dt(start)
    if start_dt is None:
        return {"status": "error", "message": "Некорректная дата start."}
    if all_day:
        day = start_dt.date()
        end_day = parse_dt(end).date() if end else day + timedelta(days=1)
        dtstart = day
        dtend = end_day
    else:
        dtstart = start_dt
        dtend = parse_dt(end) if end else start_dt + timedelta(hours=1)
        if dtend <= dtstart:
            return {"status": "error", "message": "end должен быть позже start."}
    kwargs = {"summary": summary, "dtstart": dtstart, "dtend": dtend}
    if location:
        kwargs["location"] = location
    if description:
        kwargs["description"] = description
    try:
        with LOCK:
            event = calendar(user).save_event(**kwargs)
    except Exception as exc:
        return {"status": "error", "message": f"Не удалось создать событие: {exc}"}
    return {
        "status": "ok",
        "message": f"Создано событие «{summary}».",
        "event": event_dict(event),
    }


@mcp.tool()
def calendar_update(
    uid: str = "",
    title: str = "",
    date: str = "",
    summary: str = "",
    start: str = "",
    end: str = "",
    location: str = "",
    description: str = "",
    user: str = "",
) -> dict:
    """Изменить событие по uid или по title+date. Меняются только заданные поля.

    Не нужно предварительно вызывать calendar_find: передайте title и date напрямую.
    Если указан start без end, длительность сохраняется.
    Повторяющиеся события изменяются целиком (вся серия).
    """
    event, error = resolve(title, date or None, uid, user)
    if error:
        return error
    comp = component(event)
    try:
        if start:
            new_start = parse_dt(start)
            old_ds = comp.get("dtstart")
            old_de = comp.get("dtend")
            duration = None
            if old_ds is not None and old_de is not None:
                try:
                    duration = old_de.dt - old_ds.dt
                except Exception:
                    duration = None
            comp["dtstart"] = vDDDTypes(new_start)
            if end:
                comp["dtend"] = vDDDTypes(parse_dt(end))
            elif duration is not None:
                comp["dtend"] = vDDDTypes(new_start + duration)
            else:
                comp["dtend"] = vDDDTypes(new_start + timedelta(hours=1))
        elif end:
            comp["dtend"] = vDDDTypes(parse_dt(end))
        if summary:
            comp["summary"] = summary
        if location:
            comp["location"] = location
        if description:
            comp["description"] = description
        with LOCK:
            event.save()
    except Exception as exc:
        return {"status": "error", "message": f"Не удалось изменить событие: {exc}"}
    return {
        "status": "ok",
        "message": "Событие изменено.",
        "event": event_dict(event),
    }


@mcp.tool()
def calendar_delete(uid: str = "", title: str = "", date: str = "", user: str = "") -> dict:
    """Удалить событие по uid или по title+date.

    Не нужно предварительно вызывать calendar_find: передайте title и date напрямую.
    Повторяющиеся события удаляются целиком (вся серия).
    """
    event, error = resolve(title, date or None, uid, user)
    if error:
        return error
    info = event_dict(event)
    try:
        with LOCK:
            event.delete()
    except Exception as exc:
        return {"status": "error", "message": f"Не удалось удалить событие: {exc}"}
    return {
        "status": "ok",
        "message": f"Удалено событие «{info['summary']}».",
        "event": info,
    }


WEATHER_CONDITIONS = {
    "clear-night": "ясно",
    "cloudy": "облачно",
    "exceptional": "особые погодные условия",
    "fog": "туман",
    "hail": "град",
    "lightning": "гроза",
    "lightning-rainy": "гроза с дождём",
    "partlycloudy": "переменная облачность",
    "pouring": "сильный дождь",
    "rainy": "дождь",
    "snowy": "снег",
    "snowy-rainy": "снег с дождём",
    "sunny": "солнечно",
    "windy": "ветрено",
    "windy-variant": "ветрено",
}


def _weather_label(condition: str) -> str:
    return WEATHER_CONDITIONS.get((condition or "").lower(), condition or "неизвестно")


def _temperature(value) -> str:
    try:
        return f"{round(float(value))}°"
    except (TypeError, ValueError):
        return "—"


async def _todo_items(entity_id: str) -> list[dict]:
    response = await ha_service(
        "todo/get_items",
        {"entity_id": entity_id, "status": ["needs_action"]},
        return_response=True,
    )
    data = response.get(entity_id) if isinstance(response, dict) else None
    if not isinstance(data, dict):
        return []
    return [item for item in (data.get("items") or []) if isinstance(item, dict)]


def _shopping_entity(list_name: str, user: str = "") -> str | None:
    name = (list_name or "shopping").casefold()
    if "новост" in name:
        return None
    user = (user or TODO_DEFAULT_USER).strip().lower()
    return TODO_USER_MAP.get(user)


@mcp.tool()
async def todo_add(item: str, list_name: str = "shopping", user: str = "") -> dict:
    """Добавить пункт в список покупок."""
    entity_id = _shopping_entity(list_name, user)
    if not entity_id or not (item or "").strip():
        return {"status": "error", "message": "Укажите, что добавить в покупки."}
    await ha_service(
        "todo/add_item",
        {"entity_id": entity_id, "item": item.strip()},
    )
    return {"status": "ok", "message": f"Добавила «{item.strip()}» в список покупок."}


@mcp.tool()
async def todo_list(list_name: str = "shopping", user: str = "") -> dict:
    """Показать список покупок."""
    entity_id = _shopping_entity(list_name, user)
    if not entity_id:
        return {"status": "error", "message": "Такого списка нет."}
    items = [str(item.get("name") or item.get("summary") or "").strip() for item in await _todo_items(entity_id)]
    items = [item for item in items if item]
    if not items:
        return {"status": "ok", "items": [], "message": "Список покупок пуст."}
    return {
        "status": "ok",
        "count": len(items),
        "items": items,
        "message": "В списке покупок: " + ", ".join(items) + ".",
    }


@mcp.tool()
async def todo_remove(item: str, list_name: str = "shopping", user: str = "") -> dict:
    """Убрать пункт из списка покупок."""
    entity_id = _shopping_entity(list_name, user)
    needle = (item or "").strip().casefold()
    if not entity_id or not needle:
        return {"status": "error", "message": "Укажите, что убрать из покупок."}
    for entry in await _todo_items(entity_id):
        name = str(entry.get("name") or entry.get("summary") or "").strip()
        if name and needle in name.casefold():
            await ha_service(
                "todo/remove_item",
                {"entity_id": entity_id, "item": name},
            )
            return {"status": "ok", "message": f"Убрала «{name}» из списка покупок."}
    return {"status": "not_found", "message": f"В покупках нет «{item.strip()}»."}


async def _weather_data() -> dict:
    state = await ha_state(WEATHER_ENTITY)
    attrs = state.get("attributes") or {}
    forecast = []
    try:
        response = await ha_service(
            "weather/get_forecasts",
            {"entity_id": WEATHER_ENTITY, "type": "daily"},
            return_response=True,
        )
        data = response.get(WEATHER_ENTITY) if isinstance(response, dict) else None
        forecast = (data or {}).get("forecast") or []
    except Exception:
        pass
    return {"state": state, "attributes": attrs, "forecast": forecast}


@mcp.tool()
async def weather_now() -> dict:
    """Текущая погода и прогноз на сегодня."""
    data = await _weather_data()
    attrs = data["attributes"]
    condition = _weather_label(str(data["state"].get("state") or ""))
    parts = [
        f"Сейчас {condition}, {_temperature(attrs.get('temperature'))}",
    ]
    if attrs.get("humidity") is not None:
        parts.append(f"влажность {round(float(attrs['humidity']))}%")
    if attrs.get("wind_speed") is not None:
        parts.append(f"ветер {attrs['wind_speed']} {attrs.get('wind_speed_unit') or ''}".strip())
    if data["forecast"]:
        today = data["forecast"][0]
        parts.append(
            f"сегодня от {_temperature(today.get('templow'))} до {_temperature(today.get('temperature'))}"
        )
        if today.get("precipitation_probability") is not None:
            parts.append(f"осадки {round(float(today['precipitation_probability']))}%")
    return {"status": "ok", "message": ", ".join(parts) + ".", "forecast": data["forecast"][:3]}


@mcp.tool()
async def weather_forecast(days: int = 2) -> dict:
    """Прогноз погоды на несколько дней."""
    data = await _weather_data()
    count = max(1, min(5, int(days or 2)))
    lines = []
    for index, day in enumerate(data["forecast"][:count]):
        when = "Сегодня" if index == 0 else "Завтра" if index == 1 else f"Через {index} дн."
        line = f"{when}: {_weather_label(day.get('condition'))}, от {_temperature(day.get('templow'))} до {_temperature(day.get('temperature'))}"
        if day.get("precipitation_probability") is not None:
            line += f", осадки {round(float(day['precipitation_probability']))}%"
        lines.append(line)
    if not lines:
        return {"status": "error", "message": "Прогноз недоступен."}
    return {"status": "ok", "message": ". ".join(lines) + ".", "forecast": data["forecast"][:count]}


@mcp.tool()
async def daily_briefing(user: str = "") -> dict:
    """Утренний брифинг: погода, календарь, покупки и новости."""
    weather = await weather_now()
    try:
        calendar = calendar_events(user=user)
    except Exception as exc:
        print(f"briefing calendar error={exc!r}", flush=True)
        calendar = {"events": []}
    shopping = await todo_list(user=user)
    news = await web_news(limit=3)

    parts = [weather.get("message") or ""]
    events = calendar.get("events") or []
    if events:
        lines = []
        for event in events[:4]:
            summary = event.get("summary") or "событие"
            if event.get("all_day"):
                lines.append(summary)
            else:
                try:
                    start = datetime.fromisoformat(event.get("start") or "")
                    lines.append(f"{start:%H:%M} {summary}")
                except ValueError:
                    lines.append(summary)
        parts.append("Сегодня: " + "; ".join(lines) + ".")
    else:
        parts.append("В календаре на сегодня пусто.")
    if shopping.get("items"):
        parts.append(shopping.get("message") or "")
    if news.get("spoken"):
        parts.append(news["spoken"])
    return {
        "status": "ok",
        "spoken": " ".join(part for part in parts if part).strip(),
        "weather": weather.get("message"),
        "calendar": events,
        "shopping": shopping.get("items") or [],
        "news": news.get("headlines") or [],
    }


SPEAKER_DIR = os.environ.get("SPEAKER_DIR", "/wyoming-data/speaker")
SOUNDS_DIR = os.path.join(SPEAKER_DIR, "sounds")
SPEAKER_ENROLL_PATH = os.path.join(SPEAKER_DIR, "enroll.json")
SPEAKER_PROFILES_PATH = os.path.join(SPEAKER_DIR, "profiles.json")
SPEAKER_USERS = {
    item.strip()
    for item in os.environ.get("SPEAKER_USERS", "user1,user2").split(",")
    if item.strip()
}


@mcp.tool()
async def speaker_enroll_start(user: str, count: int = 3) -> dict:
    """Начать запись голосовых образцов пользователя через голосовую колонку."""
    user = (user or "").strip().lower()
    if user not in SPEAKER_USERS:
        return {"status": "error", "message": "Неизвестный пользователь."}
    count = max(1, min(5, int(count or 3)))
    os.makedirs(SPEAKER_DIR, exist_ok=True)
    with open(SPEAKER_ENROLL_PATH, "w", encoding="utf-8") as handle:
        json.dump(
            {"user": user, "remaining": count, "started_at": time.time()},
            handle,
            ensure_ascii=False,
        )
    return {
        "status": "ok",
        "message": f"Записываю голос {user}: скажите {count} короткие фразы.",
        "user": user,
        "remaining": count,
    }


@mcp.tool()
async def speaker_enroll_status() -> dict:
    """Показать состояние записи голоса."""
    try:
        with open(SPEAKER_ENROLL_PATH, encoding="utf-8") as handle:
            state = json.load(handle)
    except Exception:
        state = {}
    return {
        "status": "ok",
        "active": bool(state.get("remaining")),
        "user": state.get("user") or "",
        "remaining": int(state.get("remaining") or 0),
    }


@mcp.tool()
async def speaker_enroll_cancel() -> dict:
    """Отменить запись голоса."""
    try:
        os.remove(SPEAKER_ENROLL_PATH)
    except Exception:
        pass
    return {"status": "ok", "message": "Запись голоса отменена."}


@mcp.tool()
async def speaker_profiles() -> dict:
    """Показать, для кого записан голос."""
    try:
        with open(SPEAKER_PROFILES_PATH, encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        data = {}
    users = data.get("users") if isinstance(data.get("users"), dict) else {}
    return {
        "status": "ok",
        "users": {
            user: int((entry or {}).get("count") or 0)
            for user, entry in users.items()
        },
    }


SPEAKER_DISPLAY_NAMES = json.loads(
    os.environ.get(
        "SPEAKER_DISPLAY_NAMES",
        '{"user1": "User One", "user2": "User Two"}',
    )
)
_speaker_status_task: asyncio.Task | None = None
_speaker_status_last: dict[str, str] = {}


def _speaker_status_snapshot() -> tuple[dict[str, str], dict[str, int], bool]:
    try:
        with open(SPEAKER_PROFILES_PATH, encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        data = {}
    profiles = data.get("users") if isinstance(data.get("users"), dict) else {}
    try:
        with open(SPEAKER_ENROLL_PATH, encoding="utf-8") as handle:
            enroll = json.load(handle)
    except Exception:
        enroll = {}

    texts: dict[str, str] = {}
    numbers: dict[str, int] = {}
    for user in sorted(SPEAKER_USERS):
        count = int((profiles.get(user) or {}).get("count") or 0)
        numbers[f"input_number.voice_{user}_samples"] = count
        if count >= 3:
            status = f"Записан · {count}"
        elif count > 0:
            status = f"Мало образцов · {count}"
        else:
            status = "Не записан"
        texts[f"input_text.voice_{user}_status"] = status

    active_user = str(enroll.get("user") or "")
    remaining = int(enroll.get("remaining") or 0)
    active = bool(active_user in SPEAKER_USERS and remaining > 0)
    if active:
        name = SPEAKER_DISPLAY_NAMES.get(active_user, active_user)
        texts["input_text.voice_enrollment_status"] = (
            f"Идёт запись: {name}, осталось {remaining}"
        )
    else:
        texts["input_text.voice_enrollment_status"] = "Запись не идёт"
    return texts, numbers, active


async def _update_speaker_status() -> None:
    global _speaker_status_last
    texts, numbers, active = _speaker_status_snapshot()
    for entity_id, value in texts.items():
        if _speaker_status_last.get(entity_id) == value:
            continue
        await ha_service(
            "input_text/set_value",
            {"entity_id": entity_id, "value": value},
        )
        _speaker_status_last[entity_id] = value
    for entity_id, value in numbers.items():
        key = entity_id + ":number"
        if _speaker_status_last.get(key) == str(value):
            continue
        await ha_service(
            "input_number/set_value",
            {"entity_id": entity_id, "value": value},
        )
        _speaker_status_last[key] = str(value)
    key = "input_boolean.voice_enrollment_active"
    wanted = "on" if active else "off"
    if _speaker_status_last.get(key) != wanted:
        await ha_service(
            "input_boolean/turn_on" if active else "input_boolean/turn_off",
            {"entity_id": key},
        )
        _speaker_status_last[key] = wanted


async def _speaker_status_loop() -> None:
    await asyncio.sleep(2)
    while True:
        try:
            await _update_speaker_status()
        except Exception as exc:
            print(f"speaker status update error={exc!r}", flush=True)
        await asyncio.sleep(10)


def _ensure_speaker_status() -> None:
    global _speaker_status_task
    if _speaker_status_task is None or _speaker_status_task.done():
        _speaker_status_task = asyncio.create_task(_speaker_status_loop())


REMINDERS: dict[str, dict] = {}
REMINDER_TASKS: dict[str, asyncio.Task] = {}
_reminders_loaded = False
_sleep_task: asyncio.Task | None = None


def _load_reminders() -> None:
    global REMINDERS
    try:
        with open(REMINDERS_PATH, encoding="utf-8") as handle:
            data = json.load(handle)
        REMINDERS = {
            str(item.get("id")): item
            for item in (data.get("items") or [])
            if isinstance(item, dict) and item.get("id") and item.get("text")
        }
    except Exception:
        REMINDERS = {}


def _save_reminders() -> None:
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        temp = REMINDERS_PATH + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump({"items": list(REMINDERS.values())}, handle, ensure_ascii=False)
        os.replace(temp, REMINDERS_PATH)
    except Exception as exc:
        print(f"reminders save error={exc!r}", flush=True)


async def _fire_reminder(reminder_id: str) -> None:
    item = REMINDERS.get(reminder_id)
    if not item:
        return
    delay = float(item.get("due_at") or 0) - time.time()
    if delay > 0:
        await asyncio.sleep(delay)
    item = REMINDERS.pop(reminder_id, None)
    REMINDER_TASKS.pop(reminder_id, None)
    _save_reminders()
    if not item:
        return
    try:
        await ha_service(
            "tts/speak",
            {
                "entity_id": TTS_ENTITY,
                "media_player_entity_id": REMINDER_PLAYER,
                "message": f"Напоминание: {item.get('text')}",
            },
        )
        print(f"reminder fired {reminder_id}", flush=True)
    except Exception as exc:
        print(f"reminder tts error={exc!r}", flush=True)


def _schedule_reminder(reminder_id: str) -> None:
    task = REMINDER_TASKS.get(reminder_id)
    if task and not task.done():
        task.cancel()
    REMINDER_TASKS[reminder_id] = asyncio.create_task(_fire_reminder(reminder_id))


async def _ensure_reminders() -> None:
    global _reminders_loaded
    if _reminders_loaded:
        return
    _reminders_loaded = True
    _load_reminders()
    now = time.time()
    for reminder_id in list(REMINDERS):
        if float(REMINDERS[reminder_id].get("due_at") or 0) <= now:
            _schedule_reminder(reminder_id)
        else:
            _schedule_reminder(reminder_id)
    if REMINDERS:
        print(f"reminders loaded={len(REMINDERS)}", flush=True)


@mcp.tool()
async def reminder_set(
    text: str, minutes: int = 0, seconds: int = 0, hours: int = 0, user: str = ""
) -> dict:
    """Поставить голосовое напоминание. Укажи text и хотя бы одно время."""
    total = max(0, int(hours)) * 3600 + max(0, int(minutes)) * 60 + max(0, int(seconds))
    if not (text or "").strip() or total <= 0:
        return {"status": "error", "message": "Укажите текст и время напоминания."}
    await _ensure_reminders()
    reminder_id = str(uuid.uuid4())
    REMINDERS[reminder_id] = {
        "id": reminder_id,
        "text": text.strip(),
        "owner": (user or REMINDER_DEFAULT_USER).strip().lower(),
        "due_at": time.time() + total,
        "created_at": time.time(),
    }
    _save_reminders()
    _schedule_reminder(reminder_id)
    return {
        "status": "ok",
        "message": f"Напомню через {_duration_text(total)}: {text.strip()}.",
        "id": reminder_id,
    }


@mcp.tool()
async def reminder_list(user: str = "") -> dict:
    """Показать активные напоминания."""
    await _ensure_reminders()
    owner = (user or REMINDER_DEFAULT_USER).strip().lower()
    items = []
    for item in REMINDERS.values():
        if (item.get("owner") or REMINDER_DEFAULT_USER) != owner:
            continue
        remaining = max(0, int(float(item.get("due_at") or 0) - time.time()))
        items.append(
            {
                "id": item.get("id"),
                "text": item.get("text"),
                "remaining_seconds": remaining,
                "remaining": _duration_text(remaining),
            }
        )
    items.sort(key=lambda item: item["remaining_seconds"])
    if not items:
        return {"status": "ok", "items": [], "message": "Активных напоминаний нет."}
    return {
        "status": "ok",
        "count": len(items),
        "items": items,
        "message": "; ".join(f"«{item['text']}» через {item['remaining']}" for item in items),
    }


@mcp.tool()
async def reminder_cancel(text: str = "", user: str = "") -> dict:
    """Отменить напоминание по тексту; без текста — все."""
    await _ensure_reminders()
    owner = (user or REMINDER_DEFAULT_USER).strip().lower()
    needle = (text or "").strip().casefold()
    removed = []
    for reminder_id, item in list(REMINDERS.items()):
        if (item.get("owner") or REMINDER_DEFAULT_USER) != owner:
            continue
        if needle and needle not in str(item.get("text") or "").casefold():
            continue
        removed.append(str(item.get("text") or ""))
        task = REMINDER_TASKS.pop(reminder_id, None)
        if task:
            task.cancel()
        REMINDERS.pop(reminder_id, None)
    if not removed:
        return {"status": "not_found", "message": "Таких напоминаний нет."}
    _save_reminders()
    return {"status": "ok", "message": "Отменила: " + ", ".join(removed) + "."}


@mcp.tool()
async def music_sleep(minutes: int = 0, seconds: int = 0, hours: int = 0) -> dict:
    """Выключить музыку через заданное время."""
    global _sleep_task
    total = max(0, int(hours)) * 3600 + max(0, int(minutes)) * 60 + max(0, int(seconds))
    if total <= 0:
        return {"status": "error", "message": "Укажите, через сколько выключить музыку."}
    if _sleep_task and not _sleep_task.done():
        _sleep_task.cancel()

    async def sleeper() -> None:
        await asyncio.sleep(total)
        try:
            await ha_service(
                "media_player/media_stop", {"entity_id": MUSIC_PLAYER}
            )
            print("music sleep fired", flush=True)
        except Exception as exc:
            print(f"music sleep error={exc!r}", flush=True)

    _sleep_task = asyncio.create_task(sleeper())
    return {
        "status": "ok",
        "message": f"Выключу музыку через {_duration_text(total)}.",
    }


@mcp.tool()
async def music_sleep_cancel() -> dict:
    """Отменить таймер сна."""
    global _sleep_task
    if _sleep_task and not _sleep_task.done():
        _sleep_task.cancel()
        _sleep_task = None
        return {"status": "ok", "message": "Таймер сна отменён."}
    _sleep_task = None
    return {"status": "ok", "message": "Таймер сна не был установлен."}


@mcp.tool()
async def timer_start(
    minutes: int = 0, hours: int = 0, seconds: int = 0, name: str = ""
) -> dict:
    """Поставить таймер на колонке. Укажи хотя бы одно из hours/minutes/seconds.

    name — необязательное имя таймера (например «паста»). Таймер звенит на колонке.
    """
    total = max(0, int(hours)) * 3600 + max(0, int(minutes)) * 60 + max(0, int(seconds))
    if total <= 0:
        return {"status": "error", "message": "Укажите длительность таймера больше нуля."}
    slots: dict = {}
    if hours:
        slots["hours"] = int(hours)
    if minutes:
        slots["minutes"] = int(minutes)
    if seconds:
        slots["seconds"] = int(seconds)
    if name:
        slots["name"] = name
    response = await _intent("HassStartTimer", slots)
    error = _intent_error(response)
    if error:
        return error
    TIMERS[str(uuid.uuid4())] = {
        "name": name,
        "seconds": total,
        "ends_at": time.time() + total,
    }
    label = f" «{name}»" if name else ""
    return {
        "status": "ok",
        "message": f"Таймер{label} на {_duration_text(total)} поставлен.",
        "duration_seconds": total,
    }


@mcp.tool()
def timer_status(name: str = "") -> dict:
    """Показать активные таймеры и сколько осталось."""
    active = _active_timers()
    if name:
        needle = name.casefold()
        active = [t for t in active if needle in (t.get("name") or "").casefold()]
    if not active:
        return {"status": "ok", "message": "Активных таймеров нет.", "timers": []}
    out = []
    for timer in active:
        remaining = int(timer["ends_at"] - time.time())
        out.append(
            {
                "name": timer.get("name") or "",
                "remaining_seconds": remaining,
                "remaining": _duration_text(remaining),
            }
        )
    return {
        "status": "ok",
        "count": len(out),
        "timers": out,
        "message": "; ".join(
            f"«{t['name']}» — осталось {t['remaining']}" if t["name"] else f"Осталось {t['remaining']}"
            for t in out
        ),
    }


@mcp.tool()
async def timer_cancel(name: str = "") -> dict:
    """Отменить таймер. Без name отменяется единственный активный таймер."""
    active = _active_timers()
    if not active:
        return {"status": "ok", "message": "Активных таймеров нет."}
    if not name:
        if len(active) > 1:
            names = [t.get("name") or "без имени" for t in active]
            return {
                "status": "ambiguous",
                "message": "Активных таймеров несколько. Уточните, какой отменить.",
                "timers": names,
            }
        name = active[0].get("name") or ""
    slots = {"name": name} if name else {}
    response = await _intent("HassCancelTimer", slots)
    error = _intent_error(response)
    if error:
        return error
    for key in [
        k for k, v in TIMERS.items() if not name or (v.get("name") or "").casefold() == name.casefold()
    ]:
        TIMERS.pop(key, None)
    return {
        "status": "ok",
        "message": f"Таймер{f' «{name}»' if name else ''} отменён.",
    }


@mcp.tool()
async def timer_cancel_all() -> dict:
    """Отменить все таймеры на колонке."""
    response = await _intent("HassCancelAllTimers", {})
    error = _intent_error(response)
    if error:
        return error
    TIMERS.clear()
    return {"status": "ok", "message": "Все таймеры отменены."}


def _parse_alarm_time(value: str) -> str | None:
    text = (value or "").strip().lower().replace("ё", "е")
    match = re.search(r"(\d{1,2})\s*[:.]\s*(\d{2})", text)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2))
    else:
        match = re.search(r"(\d{1,2})", text)
        if not match:
            return None
        hour = int(match.group(1))
        minute = 0
        if re.search(r"вечер|pm|после обеда", text) and hour < 12:
            hour += 12
        elif re.search(r"дня|днем|после полудня", text) and hour < 12:
            hour += 12
        elif re.search(r"утр|am|ноч", text) and hour == 12:
            hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f"{hour:02d}:{minute:02d}:00"


def _alarm_days_from_text(text: str) -> list:
    lowered = (text or "").lower().replace("ё", "е")
    tokens = set(re.findall(r"[а-яa-z]+", lowered))
    found = []
    for code, aliases in ALARM_DAY_ALIASES:
        for alias in aliases:
            if len(alias) <= 3:
                if alias in tokens:
                    found.append(code)
                    break
            elif alias in lowered:
                found.append(code)
                break
    return [day for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") if day in found]


def _parse_alarm_repeat(repeat: str, days: str) -> tuple:
    text = f"{repeat} {days}".lower().replace("ё", "е")
    found = _alarm_days_from_text(text)
    if found:
        return "Выбранные дни", ",".join(found)
    if any(word in text for word in ("будн", "рабоч", "weekday")):
        return "По будням", ""
    if any(word in text for word in ("выход", "weekend")):
        return "По выходным", ""
    if any(word in text for word in ("кажд", "ежедн", "daily", "every day")):
        return "Каждый день", ""
    return "Один раз", ""


async def _alarm_state(entity_id: str) -> str:
    data = await ha_state(entity_id)
    return str(data.get("state") or "")


@mcp.tool()
async def alarm_set(
    time: str = "", repeat: str = "", days: str = "", label: str = ""
) -> dict:
    """Поставить будильник на голосовой колонке.

    time — время, например 07:30 или 7 утра.
    repeat — один раз, каждый день, по будням, по выходным или дни
    (например «по вторникам и четвергам»).
    label — необязательная метка, например «на работу».
    """
    parsed_time = _parse_alarm_time(time)
    if not parsed_time:
        return {
            "status": "error",
            "message": "Не понял время. Скажите, например, «на семь тридцать».",
        }
    option, days_value = _parse_alarm_repeat(repeat, days)
    label = (label or "").strip()

    if await _alarm_state(ALARM_RINGING_ENTITY) == "on":
        await ha_service("script/turn_on", {"entity_id": "script.alarm_stop"})
    await ha_service(
        "input_boolean/turn_off", {"entity_id": ALARM_SNOOZE_ACTIVE_ENTITY}
    )
    await ha_service(
        "input_datetime/set_datetime",
        {"entity_id": ALARM_TIME_ENTITY, "time": parsed_time},
    )
    await ha_service(
        "input_select/select_option",
        {"entity_id": ALARM_REPEAT_ENTITY, "option": option},
    )
    await ha_service(
        "input_text/set_value",
        {"entity_id": ALARM_DAYS_ENTITY, "value": days_value},
    )
    await ha_service(
        "input_text/set_value",
        {"entity_id": ALARM_LABEL_ENTITY, "value": label},
    )
    await ha_service(
        "input_boolean/turn_on", {"entity_id": ALARM_ENABLED_ENTITY}
    )

    if option == "Выбранные дни":
        repeat_text = "по дням: " + ", ".join(
            ALARM_DAY_LABELS.get(day, day) for day in days_value.split(",") if day
        )
    else:
        repeat_text = option.lower()
    label_text = f" «{label}»" if label else ""
    return {
        "status": "ok",
        "time": parsed_time[:5],
        "repeat": option,
        "days": days_value,
        "message": (
            f"Будильник на {parsed_time[:5]}{label_text}, {repeat_text}. "
            "Он зазвонит на колонке."
        ),
    }


@mcp.tool()
async def alarm_list() -> dict:
    """Показать текущий будильник и его состояние."""
    enabled = await _alarm_state(ALARM_ENABLED_ENTITY) == "on"
    ringing = await _alarm_state(ALARM_RINGING_ENTITY) == "on"
    snoozed = await _alarm_state(ALARM_SNOOZE_ACTIVE_ENTITY) == "on"
    time_data = await ha_state(ALARM_TIME_ENTITY)
    repeat_data = await ha_state(ALARM_REPEAT_ENTITY)
    days_data = await ha_state(ALARM_DAYS_ENTITY)
    label_data = await ha_state(ALARM_LABEL_ENTITY)
    snooze_data = await ha_state(ALARM_SNOOZE_UNTIL_ENTITY)

    time_value = str(time_data.get("state") or "")
    repeat = str(repeat_data.get("state") or "")
    days = str(days_data.get("state") or "")
    label = str(label_data.get("state") or "")
    snooze_until = str(snooze_data.get("state") or "")
    if days in ("unknown", "unavailable"):
        days = ""
    if label in ("unknown", "unavailable"):
        label = ""
    if time_value in ("unknown", "unavailable"):
        time_value = ""

    repeat_text = repeat
    if repeat == "Выбранные дни" and days:
        repeat_text += ": " + ", ".join(
            ALARM_DAY_LABELS.get(day, day) for day in days.split(",") if day
        )
    label_text = f" «{label}»" if label else ""

    if ringing:
        message = f"Будильник звонит{label_text}."
    elif enabled and time_value:
        message = (
            f"Будильник включён на {time_value[:5]}{label_text}, "
            f"{repeat_text.lower()}."
        )
    elif time_value:
        message = (
            f"Будильник выключен. Время {time_value[:5]}{label_text}, "
            f"{repeat_text.lower()}."
        )
    else:
        message = "Будильник не настроен."
    if snoozed and snooze_until:
        message += f" Отложен до {snooze_until[:5]}."

    return {
        "status": "ok",
        "enabled": enabled,
        "ringing": ringing,
        "snoozed": snoozed,
        "time": time_value[:5],
        "repeat": repeat,
        "days": days,
        "label": label,
        "snooze_until": snooze_until[:5],
        "message": message,
    }


@mcp.tool()
async def alarm_cancel() -> dict:
    """Отменить будильник и остановить звонок."""
    await ha_service(
        "input_boolean/turn_off", {"entity_id": ALARM_ENABLED_ENTITY}
    )
    await ha_service(
        "input_boolean/turn_off", {"entity_id": ALARM_SNOOZE_ACTIVE_ENTITY}
    )
    await ha_service("script/turn_on", {"entity_id": "script.alarm_stop"})
    return {"status": "ok", "message": "Будильник отменён."}


@mcp.tool()
async def alarm_stop() -> dict:
    """Остановить звонящий будильник."""
    await ha_service("script/turn_on", {"entity_id": "script.alarm_stop"})
    return {"status": "ok", "message": "Будильник выключен."}


@mcp.tool()
async def alarm_snooze() -> dict:
    """Отложить звонящий будильник на 10 минут."""
    await ha_service("script/turn_on", {"entity_id": "script.alarm_snooze"})
    return {"status": "ok", "message": "Отложил будильник на 10 минут."}


async def _music_search_results(query: str, media_type: str = "", limit: int = 10) -> dict:
    types = [media_type] if media_type else ["artist", "album", "track", "playlist"]
    return await ha_service(
        "music_assistant/search",
        {
            "config_entry_id": MUSIC_CONFIG_ENTRY,
            "name": query,
            "media_type": types,
            "limit": limit,
            "library_only": True,
        },
        return_response=True,
    )


def _music_flat_results(results: dict) -> list[dict]:
    out = []
    for key in ("artists", "albums", "tracks", "playlists"):
        for item in results.get(key) or []:
            album = item.get("album") if isinstance(item.get("album"), dict) else {}
            version = str(item.get("version") or "")
            album_name = str(album.get("name") or "")
            out.append(
                {
                    "type": item.get("media_type") or key[:-1],
                    "name": item.get("name") or "",
                    "uri": item.get("uri") or "",
                    "version": version,
                    "album": album_name,
                    "alternate": _music_alternate_text(
                        item.get("name"), version, album_name
                    ),
                    "artists": [
                        artist.get("name")
                        for artist in (item.get("artists") or [])
                        if isinstance(artist, dict) and artist.get("name")
                    ],
                }
            )
    return out


_MUSIC_STOPWORDS = {
    "the", "a", "an", "on", "my", "of", "and", "with", "for", "to", "in",
    "me", "i", "you", "it", "is", "at", "by", "from", "feat", "ft",
}


def _music_norm(text: str) -> str:
    text = (text or "").lower().replace("’", "'")
    text = re.sub(r"[^0-9a-zа-яё]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


_MUSIC_ALTERNATE_WORDS = (
    "remix", "remixed", "rmx", "edit", "sped up", "slowed",
    "instrumental", "karaoke", "live", "acoustic", "cover",
    "nightcore", "rework", "bootleg", "mashup", "extended", "demo",
)


def _music_contains_alternate(text: str) -> bool:
    words = set(_music_norm(text).split())
    return any(
        all(part in words for part in phrase.split())
        for phrase in _MUSIC_ALTERNATE_WORDS
    )


def _music_wants_alternate(query: str) -> bool:
    return _music_contains_alternate(query)


def _music_alternate_text(*parts: str) -> bool:
    return _music_contains_alternate(" ".join(str(part or "") for part in parts))


def _music_title_compact(text: str) -> str:
    """Join punctuation-split titles: FE!N -> fein, K-POP -> kpop."""
    text = (text or "").lower().replace("’", "'")
    text = re.sub(r"[!?.,'’&+\-/:;()\[\]{}\"]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _music_same_song_name(left: str, right: str) -> bool:
    a = _music_norm(_music_title_compact(left))
    b = _music_norm(_music_title_compact(right))
    if not a or not b:
        return False
    return a == b or fuzz.ratio(a, b) >= 90


def _music_prefer_normal(
    pairs: list[tuple[float, dict]], query: str, margin: float = 0.15
) -> list[tuple[float, dict]]:
    """Move an original version of the same song ahead of a remix/live/etc."""
    if _music_wants_alternate(query) or not pairs:
        return pairs
    best = max(score for score, _ in pairs)
    alternate_names = [
        entry.get("name") or ""
        for score, entry in pairs
        if entry.get("alternate") and score >= best - 0.05
    ]
    if not alternate_names:
        return pairs
    normal = [
        pair
        for pair in pairs
        if not pair[1].get("alternate")
        and pair[0] >= best - margin
        and any(
            _music_same_song_name(pair[1].get("name") or "", name)
            for name in alternate_names
        )
    ]
    if not normal:
        return pairs
    normal_ids = {id(pair[1]) for pair in normal}
    return normal + [pair for pair in pairs if id(pair[1]) not in normal_ids]


_MUSIC_COMMAND_PREFIXES = (
    "включи", "включите", "включить", "поставь", "поставьте", "поставить",
    "запусти", "запустите", "запустить", "вруби", "врубите", "врубить",
    "сыграй", "сыграйте", "сыграть", "воспроизведи", "воспроизведите",
    "воспроизвести", "play", "put on", "start playing",
)

_MUSIC_MEDIA_WORDS = (
    "трек", "треки", "песню", "песня", "песни", "композицию", "альбом",
    "музыку", "пожалуйста", "please",
)


def _music_strip_prefix(query: str) -> str:
    """Drop leading command verbs so 'включи X' and 'X' search the same."""
    text = (query or "").strip().strip("\"'«»“”").strip()
    for _ in range(3):
        low = text.lower()
        for prefix in sorted(_MUSIC_COMMAND_PREFIXES + _MUSIC_MEDIA_WORDS, key=len, reverse=True):
            if low.startswith(prefix + " "):
                rest = text[len(prefix):].lstrip(" ,.:;-")
                if len(rest.split()) >= 2:
                    text = rest
                    break
        else:
            break
    return text


def _music_tokens(query: str, limit: int = 4) -> list[str]:
    words = [
        word
        for word in _music_norm(query).split()
        if len(word) >= 4 and word not in _MUSIC_STOPWORDS
    ]
    return sorted(dict.fromkeys(words), key=len, reverse=True)[:limit]


def _music_similarity(query: str, item: dict, media_type: str = "") -> float:
    query_norm = _music_norm(query)
    name_norm = _music_norm(item.get("name"))
    score = SequenceMatcher(None, query_norm, name_norm).ratio()
    artists = [_music_norm(artist) for artist in (item.get("artists") or [])]
    if any(artist and artist in query_norm for artist in artists):
        score += 0.15
    query_words = set(query_norm.split())
    name_words = set(name_norm.split())
    if query_words and name_words:
        score += 0.2 * len(query_words & name_words) / len(query_words | name_words)
    distinctive = {
        word
        for word in name_words
        if len(word) >= 4 and word not in _MUSIC_STOPWORDS
    }
    if len(distinctive) >= 2:
        score += 0.25 * len(distinctive & query_words) / len(distinctive)
    if item.get("type") == "artist":
        # "Tyler The Creator <track words>" means a track, not the whole artist.
        extras = {
            word
            for word in query_words
            if len(word) >= 4
            and word not in _MUSIC_STOPWORDS
            and word not in name_words
        }
        score -= 0.15 * len(extras)
    if media_type and item.get("type") == media_type:
        score += 0.1
    return max(0.0, min(score, 1.0))


_MUSIC_INDEX_STOPWORDS = _MUSIC_STOPWORDS | {
    "maj", "moy", "moya", "moe", "eto", "ona", "oni", "kak", "chto",
    "kto", "gde", "kogda", "skolko", "v", "na", "ya",
}

_MUSIC_INDEX_DIR = os.environ.get("MUSIC_INDEX_DIR", "/app/cache")
# Bump the filename when the entry schema changes; old caches are ignored.
_MUSIC_INDEX_PATH = os.path.join(_MUSIC_INDEX_DIR, "music_index_v3.json")
_MUSIC_INDEX_TTL = 6 * 3600
_MUSIC_INDEX_REFRESH = int(os.environ.get("MUSIC_INDEX_REFRESH_SECONDS", "3600"))
_MUSIC_INDEX_MIN_REFRESH = int(os.environ.get("MUSIC_INDEX_MIN_REFRESH_SECONDS", "60"))
_music_index_lock = asyncio.Lock()
_music_index_entries: list[dict] = []
_music_index_built_at = 0.0
_music_index_loaded = False
_music_index_task: asyncio.Task | None = None
_music_index_rebuilding = False
_music_index_last_attempt = 0.0


def _music_strip_possessive(text: str) -> str:
    text = (text or "").lower().replace("’", "'")
    return re.sub(r"\b([a-zа-я]+)'s\b", r"\1", text)


def _music_latin(text: str) -> str:
    text = _music_norm(_music_strip_possessive(text))
    if re.search(r"[а-яё]", text):
        text = _music_norm(cyrtranslit.to_latin(text, "ru"))
    return text


def _music_phonetic(text: str) -> tuple[str, ...]:
    return tuple(key for key in doublemetaphone(_music_latin(text)) if key)


def _music_latin_en(text: str) -> str:
    """English-oriented transliteration for Russian phonetic renderings."""
    value = cyrtranslit.to_latin((text or "").lower().replace("’", "'"), "ru")
    value = _music_norm(value)
    value = re.sub(r"ej", "ay", value)
    value = re.sub(r"oj", "oy", value)
    value = re.sub(r"aj", "ay", value)
    value = re.sub(r"ij", "iy", value)
    value = re.sub(r"\bze\b", "the", value)
    value = re.sub(r"\bsv", "sw", value)
    value = re.sub(r"\bui", "wi", value)
    return _music_norm(value)


def _music_phonetic_en(text: str) -> tuple[str, ...]:
    return tuple(key for key in doublemetaphone(_music_latin_en(text)) if key)


def _music_title_tokens_latin(lat: str) -> list[str]:
    return [word for word in (lat or "").split() if len(word) >= 4 or word.isdigit()]


def _music_compact_title_tokens_latin(lat: str) -> list[str]:
    return [word for word in (lat or "").split() if len(word) >= 3 or word.isdigit()]


def _music_index_tokens(text: str) -> list[str]:
    return [
        word
        for word in _music_latin(text).split()
        if len(word) >= 2 and word not in _MUSIC_INDEX_STOPWORDS
    ]


def _music_index_tokens_keep_digits(text: str) -> list[str]:
    return [
        word
        for word in _music_latin(text).split()
        if (len(word) >= 2 or word.isdigit())
        and word not in _MUSIC_INDEX_STOPWORDS
    ]


def _music_index_title_tokens(text: str) -> list[str]:
    return [
        word
        for word in _music_index_tokens(text)
        if len(word) >= 4 or word.isdigit()
    ]


def _music_index_compact_title_tokens(text: str) -> list[str]:
    return [
        word
        for word in _music_latin(_music_title_compact(text)).split()
        if len(word) >= 3 or word.isdigit()
    ]


def _music_index_token_match(left: str, right: str) -> bool:
    if left == right:
        return True
    orthographic = fuzz.ratio(left, right)
    left_phon = "|".join(_music_phonetic(left))
    right_phon = "|".join(_music_phonetic(right))
    if left_phon and right_phon:
        if left_phon == right_phon:
            # Accept phonetic equality only with enough spelling evidence.
            if orthographic >= 85:
                return True
            if min(len(left), len(right)) >= 5 and orthographic >= 60:
                return True
            if (
                min(len(left), len(right)) >= 4
                and orthographic >= 75
                and left[:1] == right[:1]
            ):
                return True
        elif fuzz.ratio(left_phon, right_phon) >= 88 and orthographic >= 80:
            return True
    return orthographic >= 88


def _music_pair_score(
    query_lat: str, query_phon: str, name_lat: str, name_phon: str
) -> float:
    latin_score = max(
        fuzz.ratio(query_lat, name_lat),
        fuzz.token_sort_ratio(query_lat, name_lat),
    ) / 100
    score = latin_score
    if query_phon and name_phon:
        if query_phon == name_phon:
            score = max(score, 0.97)
        else:
            phon_ratio = fuzz.ratio(query_phon, name_phon)
            if phon_ratio >= 85 and latin_score >= 0.7:
                score = max(score, 0.85 + 0.15 * (phon_ratio - 85) / 15)
    return min(score, 1.0)


def _music_full_score(
    query: str,
    name_lat: str,
    name_phon: str,
    name_lat_en: str = "",
    name_phon_en: str = "",
) -> float:
    query_lat = _music_latin(query)
    query_lat_en = _music_latin_en(query)
    query_phon = "|".join(_music_phonetic(query))
    query_phon_en = "|".join(_music_phonetic_en(query))
    scores = [
        _music_pair_score(query_lat, query_phon, name_lat or "", name_phon or "")
    ]
    if name_lat_en or name_phon_en:
        scores.append(
            _music_pair_score(
                query_lat,
                query_phon,
                name_lat_en or "",
                name_phon_en or "",
            )
        )
    if query_lat_en:
        scores.append(
            _music_pair_score(
                query_lat_en,
                query_phon_en,
                name_lat or "",
                name_phon or "",
            )
        )
        if name_lat_en or name_phon_en:
            scores.append(
                _music_pair_score(
                    query_lat_en,
                    query_phon_en,
                    name_lat_en or "",
                    name_phon_en or "",
                )
            )
    return max(scores)


def _music_token_f1(tokens: list[str], title_tokens: set[str]) -> float:
    if not tokens or not title_tokens:
        return 0.0
    used: set[str] = set()
    matched = 0
    for token in tokens:
        for other in title_tokens:
            if other in used:
                continue
            if _music_index_token_match(token, other):
                used.add(other)
                matched += 1
                break
    query_cov = matched / len(tokens)
    item_cov = matched / max(1, len(title_tokens))
    if not query_cov + item_cov:
        return 0.0
    f1 = 2 * query_cov * item_cov / (query_cov + item_cov)
    return 0.55 + 0.4 * f1


def _music_title_score(query: str, entry: dict) -> float:
    wants_alternate = _music_wants_alternate(query)
    if wants_alternate:
        normal_lat = entry.get("title_match_lat") or entry.get("title_lat") or ""
        normal_phon = entry.get("title_match_phon") or entry.get("title_phon") or ""
        normal_lat_en = (
            entry.get("_title_match_lat_en") or entry.get("_title_lat_en") or ""
        )
        normal_phon_en = (
            entry.get("_title_match_phon_en") or entry.get("_title_phon_en") or ""
        )
        compact_lat = (
            entry.get("title_match_compact_lat")
            or entry.get("title_compact_lat")
            or ""
        )
        compact_phon = (
            entry.get("title_match_compact_phon")
            or entry.get("title_compact_phon")
            or ""
        )
        compact_lat_en = (
            entry.get("_title_match_compact_lat_en")
            or entry.get("_title_compact_lat_en")
            or ""
        )
        compact_phon_en = (
            entry.get("_title_match_compact_phon_en")
            or entry.get("_title_compact_phon_en")
            or ""
        )
        compact_title_tokens = entry.get("_title_match_compact_set") or set()
        compact_title_tokens_en = entry.get("_title_match_compact_set_en") or set()
    else:
        normal_lat = entry.get("title_lat") or ""
        normal_phon = entry.get("title_phon") or ""
        normal_lat_en = entry.get("_title_lat_en") or ""
        normal_phon_en = entry.get("_title_phon_en") or ""
        compact_lat = entry.get("title_compact_lat") or ""
        compact_phon = entry.get("title_compact_phon") or ""
        compact_lat_en = entry.get("_title_compact_lat_en") or ""
        compact_phon_en = entry.get("_title_compact_phon_en") or ""
        compact_title_tokens = entry.get("_title_compact_set") or set()
        compact_title_tokens_en = entry.get("_title_compact_set_en") or set()

    score = _music_full_score(
        query,
        normal_lat,
        normal_phon,
        normal_lat_en,
        normal_phon_en,
    )

    compact_query = _music_title_compact(query)
    if compact_lat:
        score = max(
            score,
            _music_full_score(
                compact_query,
                compact_lat,
                compact_phon,
                compact_lat_en,
                compact_phon_en,
            ),
        )

    token_bonus = 0.0
    query_tokens = _music_index_title_tokens(query)
    compact_query_tokens = _music_index_compact_title_tokens(compact_query)
    if compact_title_tokens:
        token_bonus = max(
            token_bonus,
            _music_token_f1(compact_query_tokens, compact_title_tokens),
        )
    else:
        title_tokens = (
            entry.get("_title_set") or set(entry.get("title_tokens") or [])
        )
        token_bonus = max(token_bonus, _music_token_f1(query_tokens, title_tokens))

    compact_query_en = _music_latin_en(compact_query)
    compact_query_tokens_en = _music_compact_title_tokens_latin(compact_query_en)
    if compact_title_tokens_en:
        token_bonus = max(
            token_bonus,
            _music_token_f1(compact_query_tokens_en, compact_title_tokens_en),
        )
    elif compact_title_tokens:
        token_bonus = max(
            token_bonus,
            _music_token_f1(compact_query_tokens_en, compact_title_tokens),
        )
    score = max(score, token_bonus)
    if token_bonus >= 0.9:
        score = min(1.0, score + 0.02)
    return min(score, 1.0)


def _music_artist_score(query: str, entry: dict) -> float:
    score = 0.0
    lats = entry.get("artist_lats") or []
    phons = entry.get("artist_phons") or []
    lats_en = entry.get("_artist_lats_en") or []
    phons_en = entry.get("_artist_phons_en") or []
    for index, (name_lat, name_phon) in enumerate(zip(lats, phons)):
        name_lat_en = lats_en[index] if index < len(lats_en) else ""
        name_phon_en = phons_en[index] if index < len(phons_en) else ""
        score = max(
            score,
            _music_full_score(
                query,
                name_lat,
                name_phon,
                name_lat_en,
                name_phon_en,
            ),
        )
    query_tokens = _music_index_tokens(query)
    artist_tokens = entry.get("_artist_set") or set(entry.get("artist_tokens") or [])
    score = max(score, _music_token_f1(query_tokens, artist_tokens))
    artist_tokens_en = entry.get("_artist_set_en") or set()
    if artist_tokens_en:
        query_tokens_en = _music_index_tokens(_music_latin_en(query))
        score = max(score, _music_token_f1(query_tokens_en, artist_tokens_en))
    return min(score, 1.0)


def _music_index_entry(media_type: str, item: dict) -> dict:
    title = item.get("name") or ""
    version = str(item.get("version") or "")
    album = item.get("album") if isinstance(item.get("album"), dict) else {}
    album_name = str(album.get("name") or "")
    match_title = f"{title} {version}".strip()
    compact_title = _music_title_compact(title)
    compact_match = f"{compact_title} {version}".strip()
    artists = [
        artist.get("name")
        for artist in (item.get("artists") or [])
        if isinstance(artist, dict) and artist.get("name")
    ]
    artist_uris = [
        artist.get("uri")
        for artist in (item.get("artists") or [])
        if isinstance(artist, dict) and artist.get("uri")
    ]
    entry_type = item.get("media_type") or media_type
    artist_names = artists if entry_type != "artist" else []
    return {
        "type": entry_type,
        "name": title,
        "uri": item.get("uri") or "",
        "version": version,
        "album": album_name,
        "alternate": (
            False
            if entry_type == "artist"
            else _music_alternate_text(title, version, album_name)
        ),
        "artists": artist_names,
        "artist_uris": artist_uris if entry_type != "artist" else [item.get("uri") or ""],
        "title_lat": _music_latin(title),
        "title_phon": "|".join(_music_phonetic(title)),
        "title_match_lat": _music_latin(match_title),
        "title_match_phon": "|".join(_music_phonetic(match_title)),
        "title_compact_lat": _music_latin(compact_title),
        "title_compact_phon": "|".join(_music_phonetic(compact_title)),
        "title_match_compact_lat": _music_latin(compact_match),
        "title_match_compact_phon": "|".join(_music_phonetic(compact_match)),
        "artist_lats": [_music_latin(name) for name in artist_names],
        "artist_phons": ["|".join(_music_phonetic(name)) for name in artist_names],
        "title_tokens": sorted(set(_music_index_title_tokens(title))),
        "title_compact_tokens": sorted(
            set(_music_index_compact_title_tokens(compact_title))
        ),
        "title_match_tokens": sorted(set(_music_index_title_tokens(match_title))),
        "title_match_compact_tokens": sorted(
            set(_music_index_compact_title_tokens(compact_match))
        ),
        "artist_tokens": sorted(
            {token for name in artist_names for token in _music_index_tokens(name)}
        ),
    }


def _music_index_item(entry: dict) -> dict:
    return {
        "type": entry.get("type") or "",
        "name": entry.get("name") or "",
        "uri": entry.get("uri") or "",
        "version": entry.get("version") or "",
        "album": entry.get("album") or "",
        "alternate": bool(entry.get("alternate")),
        "artists": entry.get("artists") or [],
    }


def _music_index_prepare(entries: list[dict]) -> list[dict]:
    for entry in entries:
        entry["_title_set"] = set(entry.get("title_tokens") or [])
        entry["_title_compact_set"] = set(entry.get("title_compact_tokens") or [])
        entry["_title_match_set"] = set(
            entry.get("title_match_tokens") or entry.get("title_tokens") or []
        )
        entry["_title_match_compact_set"] = set(
            entry.get("title_match_compact_tokens")
            or entry.get("title_match_tokens")
            or entry.get("title_tokens")
            or []
        )
        entry["_artist_set"] = set(entry.get("artist_tokens") or [])

        title = entry.get("name") or ""
        version = entry.get("version") or ""
        match_title = f"{title} {version}".strip()
        compact_title = _music_title_compact(title)
        compact_match = f"{compact_title} {version}".strip()
        title_lat_en = _music_latin_en(title)
        match_lat_en = _music_latin_en(match_title)
        compact_lat_en = _music_latin_en(compact_title)
        compact_match_lat_en = _music_latin_en(compact_match)
        entry["_title_lat_en"] = title_lat_en
        entry["_title_phon_en"] = "|".join(_music_phonetic_en(title))
        entry["_title_match_lat_en"] = match_lat_en
        entry["_title_match_phon_en"] = "|".join(_music_phonetic_en(match_title))
        entry["_title_compact_lat_en"] = compact_lat_en
        entry["_title_compact_phon_en"] = "|".join(_music_phonetic_en(compact_title))
        entry["_title_match_compact_lat_en"] = compact_match_lat_en
        entry["_title_match_compact_phon_en"] = "|".join(
            _music_phonetic_en(compact_match)
        )
        entry["_title_set_en"] = set(_music_title_tokens_latin(title_lat_en))
        entry["_title_compact_set_en"] = set(
            _music_compact_title_tokens_latin(compact_lat_en)
        )
        entry["_title_match_set_en"] = set(_music_title_tokens_latin(match_lat_en))
        entry["_title_match_compact_set_en"] = set(
            _music_compact_title_tokens_latin(compact_match_lat_en)
        )

        artist_names = [
            str(name) for name in (entry.get("artists") or []) if name
        ]
        artist_lats_en = [_music_latin_en(name) for name in artist_names]
        entry["_artist_lats_en"] = artist_lats_en
        entry["_artist_phons_en"] = [
            "|".join(_music_phonetic_en(name)) for name in artist_names
        ]
        entry["_artist_set_en"] = {
            token
            for name in artist_lats_en
            for token in name.split()
            if len(token) >= 2
        }

        # Recompute from version/album so old index files get the fixed
        # word-boundary logic too ("Deluxe Edition" is not an "edit").
        if entry.get("type") != "artist":
            entry["alternate"] = _music_alternate_text(
                entry.get("name"), entry.get("version"), entry.get("album")
            )
        # Artist entries are also searched by their own name.
        if entry.get("type") == "artist":
            entry["artist_tokens"] = sorted(set(_music_index_tokens(entry.get("name") or "")))
            entry["_artist_set"] = set(entry["artist_tokens"])
            entry["_artist_set_en"] = set(
                _music_index_tokens(_music_latin_en(entry.get("name") or ""))
            )
    return entries


def _music_index_load() -> tuple[list[dict], float]:
    try:
        with open(_MUSIC_INDEX_PATH, encoding="utf-8") as handle:
            data = json.load(handle)
        return data.get("items") or [], float(data.get("ts") or 0)
    except Exception:
        return [], 0.0


def _music_index_save(entries: list[dict]) -> None:
    try:
        os.makedirs(_MUSIC_INDEX_DIR, exist_ok=True)
        serializable = [
            {key: value for key, value in entry.items() if not key.startswith("_")}
            for entry in entries
        ]
        temp_path = _MUSIC_INDEX_PATH + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump({"ts": time.time(), "items": serializable}, handle, ensure_ascii=False)
        os.replace(temp_path, _MUSIC_INDEX_PATH)
    except Exception as exc:
        print(f"music index save error={exc!r}", flush=True)


async def _music_index_fetch(media_type: str) -> list[dict]:
    page = 500
    offset = 0
    items: list[dict] = []
    while True:
        response = await ha_service(
            "music_assistant/get_library",
            {
                "config_entry_id": MUSIC_CONFIG_ENTRY,
                "media_type": media_type,
                "limit": page,
                "offset": offset,
            },
            return_response=True,
        )
        batch = response.get("items") or []
        items.extend(batch)
        if len(batch) < page:
            break
        offset += page
    return items


async def _music_index_rebuild(reason: str) -> bool:
    global _music_index_entries, _music_index_built_at
    global _music_index_rebuilding, _music_index_last_attempt
    if _music_index_rebuilding:
        print(f"music index rebuild skipped ({reason}, already running)", flush=True)
        return False
    _music_index_rebuilding = True
    _music_index_last_attempt = time.time()
    started = time.time()
    try:
        async with _music_index_lock:
            built: list[dict] = []
            for media_type in ("artist", "album", "track"):
                try:
                    raw = await _music_index_fetch(media_type)
                except Exception as exc:
                    print(
                        f"music index fetch error {media_type}={exc!r}; keeping old index",
                        flush=True,
                    )
                    return False
                built.extend(_music_index_entry(media_type, item) for item in raw)
                print(f"music index {media_type}={len(raw)}", flush=True)
            if not built:
                print("music index rebuild produced no entries; keeping old index", flush=True)
                return False
            prepared = _music_index_prepare(built)
            _music_index_entries = prepared
            _music_index_built_at = time.time()
            _music_index_save(prepared)
            print(
                f"music index rebuilt reason={reason} items={len(prepared)} "
                f"seconds={time.time() - started:.1f}",
                flush=True,
            )
            return True
    except Exception as exc:
        print(f"music index rebuild error={exc!r}; keeping old index", flush=True)
        return False
    finally:
        _music_index_rebuilding = False


async def _music_index_refresher(initial_delay: float) -> None:
    try:
        if initial_delay > 0:
            await asyncio.sleep(initial_delay)
        while True:
            await _music_index_rebuild("scheduled")
            await asyncio.sleep(max(60, _MUSIC_INDEX_REFRESH))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        print(f"music index refresher error={exc!r}", flush=True)


def _music_index_ensure_task(initial_delay: float) -> None:
    global _music_index_task
    if _music_index_task is not None and not _music_index_task.done():
        return
    try:
        _music_index_task = asyncio.create_task(_music_index_refresher(initial_delay))
        print(
            f"music index refresher started first_delay={initial_delay:.0f}s "
            f"interval={_MUSIC_INDEX_REFRESH}s",
            flush=True,
        )
    except RuntimeError as exc:
        print(f"music index refresher start error={exc!r}", flush=True)


async def _music_index_start() -> list[dict]:
    global _music_index_entries, _music_index_built_at, _music_index_loaded
    if _music_index_loaded:
        _music_index_ensure_task(0)
        return _music_index_entries
    _music_index_loaded = True
    items, timestamp = _music_index_load()
    delay = 0.0
    if items:
        _music_index_entries = _music_index_prepare(items)
        _music_index_built_at = timestamp
        age = max(0.0, time.time() - timestamp)
        delay = max(0.0, min(_MUSIC_INDEX_REFRESH, _MUSIC_INDEX_TTL - age))
        print(
            f"music index loaded items={len(_music_index_entries)} age={age:.0f}s",
            flush=True,
        )
    else:
        print("music index cache missing; building in background", flush=True)
    _music_index_ensure_task(delay)
    return _music_index_entries


async def _music_get_index() -> list[dict]:
    await _music_index_start()
    return _music_index_entries


# ---------------------------------------------------------------------------
# Jellyfin new-media watcher: trigger a Music Assistant sync and refresh the
# local music index as soon as Jellyfin reports a newly added audio item.
# ---------------------------------------------------------------------------

JELLYFIN_WATCH_ENABLED = os.environ.get("JELLYFIN_WATCH_ENABLED", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
JELLYFIN_WATCH_INTERVAL = max(15, int(os.environ.get("JELLYFIN_WATCH_INTERVAL", "60")))
JELLYFIN_WATCH_SETTLE = max(0, int(os.environ.get("JELLYFIN_WATCH_SETTLE", "20")))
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

_jellyfin_watch_task: asyncio.Task | None = None
_jellyfin_watch_sync_task: asyncio.Task | None = None
_jellyfin_watch_state: dict = {}
_jellyfin_watch_last_result: dict = {}
_jellyfin_watch_wake = asyncio.Event()


def _jellyfin_auth_header(token: str = "") -> str:
    parts = [
        'Client="assistant-mcp"',
        'Device="music-sync-watcher"',
        'DeviceId="assistant-mcp-sync-watcher"',
        'Version="1.0"',
    ]
    if token:
        parts.append(f'Token="{token}"')
    return "MediaBrowser " + ", ".join(parts)


def _jellyfin_credentials() -> tuple[str, str, str] | None:
    if JELLYFIN_WATCH_URL and JELLYFIN_WATCH_USERNAME:
        return (
            JELLYFIN_WATCH_URL,
            JELLYFIN_WATCH_USERNAME,
            JELLYFIN_WATCH_PASSWORD,
        )
    try:
        with open(
            "/music-assistant-data/settings.json", encoding="utf-8"
        ) as handle:
            settings = json.load(handle)
        provider = (settings.get("providers") or {}).get(
            MUSIC_ASSISTANT_PROVIDER
        ) or {}
        setup = provider.get("setup_data") or {}
        key = settings.get("encryption_key") or ""
        if not key:
            return None
        from cryptography.fernet import Fernet

        fernet = Fernet(key.encode())

        def decrypt(value: object) -> str:
            if not isinstance(value, str):
                return ""
            if value.startswith("_encrypted_"):
                return fernet.decrypt(
                    value.replace("_encrypted_", "", 1).encode()
                ).decode()
            return value

        url = decrypt(setup.get("url")).rstrip("/")
        username = decrypt(setup.get("username"))
        password = decrypt(setup.get("password"))
        if url and username:
            return url, username, password
    except Exception as exc:
        print(f"jellyfin watch credentials error={exc!r}", flush=True)
    return None


def _jellyfin_load_state() -> dict:
    try:
        with open(JELLYFIN_WATCH_STATE, encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            _jellyfin_watch_state.update(data)
    except Exception:
        pass
    return _jellyfin_watch_state


def _jellyfin_save_state(item: dict) -> None:
    _jellyfin_watch_state.clear()
    _jellyfin_watch_state.update(
        {
            "date_created": item.get("DateCreated") or "",
            "item_id": item.get("Id") or "",
            "name": item.get("Name") or "",
            "path": item.get("Path") or "",
            "updated_at": time.time(),
        }
    )
    try:
        os.makedirs(os.path.dirname(JELLYFIN_WATCH_STATE) or ".", exist_ok=True)
        temp_path = JELLYFIN_WATCH_STATE + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(_jellyfin_watch_state, handle, ensure_ascii=False)
        os.replace(temp_path, JELLYFIN_WATCH_STATE)
    except Exception as exc:
        print(f"jellyfin watch state save error={exc!r}", flush=True)


def _jellyfin_newer(created: str, previous: str) -> bool:
    if not previous:
        return False
    try:
        return dtparse.isoparse(created) > dtparse.isoparse(previous)
    except Exception:
        return created > previous


async def _jellyfin_login(
    client: httpx.AsyncClient, url: str, username: str, password: str
) -> tuple[str, str]:
    response = await client.post(
        f"{url}/Users/AuthenticateByName",
        json={"Username": username, "Pw": password},
        headers={
            "Content-Type": "application/json",
            "Authorization": _jellyfin_auth_header(),
        },
    )
    response.raise_for_status()
    data = response.json()
    return data["AccessToken"], (data.get("User") or {}).get("Id") or ""


async def _jellyfin_latest_audio(
    client: httpx.AsyncClient, url: str, token: str
) -> dict | None:
    response = await client.get(
        f"{url}/Items",
        params={
            "IncludeItemTypes": "Audio",
            "Recursive": "true",
            "SortBy": "DateCreated",
            "SortOrder": "Descending",
            "Limit": 1,
            "Fields": "DateCreated,Path",
            "ImageTypeLimit": 0,
        },
        headers={"Authorization": _jellyfin_auth_header(token)},
    )
    response.raise_for_status()
    items = response.json().get("Items") or []
    return items[0] if items else None


async def _music_assistant_api(
    command: str, args: dict | None = None, timeout: float = 60
) -> object:
    if not MUSIC_ASSISTANT_URL or not MUSIC_ASSISTANT_TOKEN:
        raise RuntimeError("Music Assistant API is not configured")
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{MUSIC_ASSISTANT_URL}/api",
            json={"command": command, "args": args or {}},
            headers={"Authorization": f"Bearer {MUSIC_ASSISTANT_TOKEN}"},
        )
        response.raise_for_status()
        return response.json()


async def _music_sync_and_refresh(reason: str, item: dict | None = None) -> dict:
    global _jellyfin_watch_last_result
    if item:
        print(
            "jellyfin new media "
            f"name={item.get('Name')!r} date={item.get('DateCreated')} "
            f"id={item.get('Id')} reason={reason}",
            flush=True,
        )
    result: dict = {"ok": False, "reason": reason, "started_at": time.time()}
    try:
        if not MUSIC_ASSISTANT_PROVIDER:
            raise RuntimeError("MUSIC_ASSISTANT_PROVIDER is not configured")
        if JELLYFIN_WATCH_SETTLE:
            await asyncio.sleep(JELLYFIN_WATCH_SETTLE)
        tasks = await _music_assistant_api(
            "music/sync", {"providers": [MUSIC_ASSISTANT_PROVIDER]}
        )
        task_ids = [
            task.get("id") or task.get("task_id")
            for task in tasks or []
            if isinstance(task, dict) and (task.get("id") or task.get("task_id"))
        ]
        print(
            f"music assistant sync started provider={MUSIC_ASSISTANT_PROVIDER} "
            f"tasks={task_ids}",
            flush=True,
        )
        result["tasks"] = task_ids
        deadline = time.monotonic() + 900
        pending = list(task_ids)
        while pending and time.monotonic() < deadline:
            await asyncio.sleep(10)
            still_pending = []
            for task_id in pending:
                try:
                    task = await _music_assistant_api(
                        "tasks/get", {"task_id": task_id}, timeout=30
                    )
                except Exception:
                    still_pending.append(task_id)
                    continue
                status = (task or {}).get("status")
                if status in ("pending", "running", "idle", None):
                    still_pending.append(task_id)
            pending = still_pending
        if task_ids and pending:
            print(f"music assistant sync still running tasks={pending}", flush=True)
        await asyncio.sleep(5)
        rebuilt = await _music_index_rebuild("jellyfin-new-media")
        # Persist the new watermark only after the library sync and index
        # rebuild have run.  If the container restarts mid-sync the item is
        # detected again and the (idempotent) sync is retried.
        if item:
            _jellyfin_save_state(item)
        result.update({"ok": True, "pending": pending, "index_rebuilt": rebuilt})
    except Exception as exc:
        result["error"] = repr(exc)
        print(f"jellyfin music sync error reason={reason} error={exc!r}", flush=True)
    finally:
        result["finished_at"] = time.time()
        _jellyfin_watch_last_result = result
    return result


def _jellyfin_sync_start(reason: str, item: dict | None = None) -> bool:
    global _jellyfin_watch_sync_task
    if _jellyfin_watch_sync_task is not None and not _jellyfin_watch_sync_task.done():
        print(f"jellyfin sync skipped ({reason}, already running)", flush=True)
        return False
    _jellyfin_watch_sync_task = asyncio.create_task(
        _music_sync_and_refresh(reason, item)
    )
    return True


async def _jellyfin_watch_pause() -> None:
    try:
        await asyncio.wait_for(
            _jellyfin_watch_wake.wait(), timeout=JELLYFIN_WATCH_INTERVAL
        )
    except asyncio.TimeoutError:
        pass
    _jellyfin_watch_wake.clear()


async def _jellyfin_watch_loop() -> None:
    state = _jellyfin_load_state()
    client = httpx.AsyncClient(timeout=30)
    token = ""
    print(
        "jellyfin watch started "
        f"interval={JELLYFIN_WATCH_INTERVAL}s settle={JELLYFIN_WATCH_SETTLE}s "
        f"state={JELLYFIN_WATCH_STATE}",
        flush=True,
    )
    try:
        while True:
            try:
                credentials = _jellyfin_credentials()
                if not credentials:
                    print(
                        "jellyfin watch waiting for credentials",
                        flush=True,
                    )
                    await _jellyfin_watch_pause()
                    continue
                url, username, password = credentials
                if not token:
                    token, _ = await _jellyfin_login(
                        client, url, username, password
                    )
                try:
                    item = await _jellyfin_latest_audio(client, url, token)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code not in (401, 403):
                        raise
                    token, _ = await _jellyfin_login(
                        client, url, username, password
                    )
                    item = await _jellyfin_latest_audio(client, url, token)
                if item:
                    created = item.get("DateCreated") or ""
                    item_id = item.get("Id") or ""
                    previous_created = state.get("date_created") or ""
                    previous_id = state.get("item_id") or ""
                    if not previous_created:
                        _jellyfin_save_state(item)
                        print(
                            "jellyfin watch baseline "
                            f"name={item.get('Name')!r} date={created}",
                            flush=True,
                        )
                    elif _jellyfin_newer(created, previous_created) or (
                        created == previous_created and item_id != previous_id
                    ):
                        _jellyfin_sync_start("jellyfin-item-added", item)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"jellyfin watch error={exc!r}", flush=True)
            await _jellyfin_watch_pause()
    finally:
        await client.aclose()


def _jellyfin_watch_start() -> None:
    global _jellyfin_watch_task
    if not JELLYFIN_WATCH_ENABLED:
        return
    if _jellyfin_watch_task is not None and not _jellyfin_watch_task.done():
        return
    try:
        _jellyfin_watch_task = asyncio.create_task(_jellyfin_watch_loop())
        print("jellyfin watch task started", flush=True)
    except RuntimeError as exc:
        print(f"jellyfin watch start error={exc!r}", flush=True)


def _music_find_artist(query: str, entries: list[dict]) -> tuple[float, dict, list[str]] | None:
    query_tokens = _music_index_tokens(query)
    best: tuple[float, dict, list[str]] | None = None
    best_key: tuple[float, int, float] | None = None
    for entry in entries:
        if entry.get("type") != "artist":
            continue
        artist_tokens = entry.get("_artist_set") or set()
        matched = [
            token
            for token in artist_tokens
            if any(_music_index_token_match(token, heard) for heard in query_tokens)
        ]
        positions = [
            index
            for index, heard in enumerate(query_tokens)
            if any(_music_index_token_match(token, heard) for token in artist_tokens)
        ]
        coverage = len(matched) / len(artist_tokens) if artist_tokens else 0.0
        full = _music_full_score(
            query,
            entry.get("title_lat") or "",
            entry.get("title_phon") or "",
            entry.get("_title_lat_en") or "",
            entry.get("_title_phon_en") or "",
        )
        # A whole-name phonetic match is a strong artist signal even when the
        # literal transliteration does not produce an exact token.
        if not matched and full < 0.85:
            continue
        position_rank = (
            -min(positions) if coverage >= 0.999 and positions else 0
        )
        effective = max(coverage, 0.9 if full >= 0.85 else 0.0)
        confidence = effective + 0.1 * full
        key = (effective, position_rank, full)
        if best is None or best_key is None or key > best_key:
            best = (confidence, entry, matched)
            best_key = key
    if best is None or best_key is None or best_key[0] < 0.5:
        return None
    return best


def _music_score_artist_tracks(
    artist_uri: str,
    title_query: str,
    entries: list[dict],
    extra_title_query: str = "",
) -> list[tuple[float, dict]]:
    scored: list[tuple[float, dict]] = []
    for entry in entries:
        if entry.get("type") != "track":
            continue
        if artist_uri not in (entry.get("artist_uris") or []):
            continue
        score = _music_title_score(title_query, entry)
        if extra_title_query and extra_title_query != title_query:
            score = max(score, _music_title_score(extra_title_query, entry))
        scored.append((score, entry))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored


def _music_resolve_artist_tracks(
    query: str, artist_entry: dict, entries: list[dict], limit: int
) -> list[tuple[float, dict]]:
    artist_tokens = artist_entry.get("_artist_set") or set()
    remaining = [
        token
        for token in _music_index_tokens_keep_digits(_music_latin_en(query))
        if not any(_music_index_token_match(token, artist) for artist in artist_tokens)
    ]
    full_title_query = " ".join(remaining)
    title_tokens = _music_index_title_tokens(full_title_query)
    title_query = " ".join(title_tokens)
    had_title = bool(full_title_query)
    artist_uri = artist_entry.get("uri") or ""
    artist_fallback = [
        (max(0.9, min(1.0, 0.9 + 0.1 * len(artist_tokens))), artist_entry)
    ]

    scored = (
        _music_score_artist_tracks(
            artist_uri,
            title_query or full_title_query,
            entries,
            full_title_query,
        )
        if full_title_query
        else []
    )
    top_score = scored[0][0] if scored else 0.0

    # Tokenisation can split the artist ("трэви" -> "tre vi") or drop the
    # punctuation of the title ("fe!n" -> "fe").  Retry with the last spoken
    # word verbatim; it preserves both spelling and punctuation.
    words = (query or "").split()
    last_word = words[-1] if words else ""
    last_is_artist = bool(last_word) and any(
        _music_index_token_match(last_word, artist) for artist in artist_tokens
    )
    if (not scored or top_score < 0.70) and last_word and not last_is_artist:
        fallback = _music_score_artist_tracks(artist_uri, last_word, entries)
        fallback_top = fallback[0][0] if fallback else 0.0
        if fallback_top >= 0.85 and fallback_top > top_score:
            scored = fallback
            top_score = fallback_top

    if not scored:
        return artist_fallback if not had_title else []

    scored = _music_prefer_normal(scored, query)
    unique: list[tuple[float, dict]] = []
    seen: set[str] = set()
    for score, entry in scored:
        key = _music_norm(entry.get("name") or "")
        if key in seen:
            continue
        seen.add(key)
        unique.append((score, entry))
    if not unique:
        return artist_fallback if not had_title else []

    top_score, top_entry = unique[0]
    second_score = unique[1][0] if len(unique) > 1 else 0.0
    if top_score >= 0.70 and top_score - second_score >= 0.08:
        return [(0.90, top_entry)] + unique[1:limit]
    if top_score >= 0.70:
        return [(0.78, top_entry)] + unique[1:limit]
    return [(0.60, top_entry)] + unique[1:limit]


async def _music_index_resolve(
    query: str, media_type: str = "", limit: int = 10
) -> list[tuple[float, dict]]:
    entries = await _music_get_index()
    artist_tracks: list[tuple[float, dict]] | None = None
    artist_matched: list[str] = []
    if not media_type or media_type == "track":
        artist_hit = _music_find_artist(query, entries)
        if artist_hit is not None:
            _, artist_entry, matched = artist_hit
            artist_matched = matched
            tracks = _music_resolve_artist_tracks(query, artist_entry, entries, limit)
            if tracks:
                # For a track-only lookup, a bare artist name is not an answer.
                if not (media_type == "track" and tracks[0][1].get("type") == "artist"):
                    artist_tracks = tracks

    if artist_tracks:
        top_score, top_entry = artist_tracks[0]
        if top_entry.get("type") == "artist":
            # A true bare artist answer needs token evidence.  A full-score-only
            # false artist must compete with track titles ("f.o.r.e.v.e.r").
            if artist_matched:
                return artist_tracks[:limit]
            artist_tracks = None
        elif top_score >= 0.85 and (
            not media_type or top_entry.get("type") == media_type
        ):
            return artist_tracks[:limit]

    scored: list[tuple[float, dict]] = []
    for entry in entries:
        if media_type and entry.get("type") != media_type:
            continue
        if entry.get("type") == "artist":
            score = _music_title_score(query, entry)
        else:
            title = _music_title_score(query, entry)
            artist = _music_artist_score(query, entry)
            score = max(title, 0.75 * title + 0.25 * artist)
            if artist >= 0.9 and title < 0.4:
                score = min(score, 0.70)
        if media_type and entry.get("type") == media_type:
            score += 0.05
        scored.append((min(score, 1.0), entry))
    # On equal scores a track is a better answer than an album with the same
    # name when the user did not ask for an album.
    scored.sort(
        key=lambda pair: (pair[0], pair[1].get("type") == "track"),
        reverse=True,
    )
    scored = _music_prefer_normal(scored, query)
    if artist_tracks and (not scored or artist_tracks[0][0] >= scored[0][0]):
        return artist_tracks[:limit]
    return scored[:limit]


async def _music_resolve(
    query: str, media_type: str = "", limit: int = 10
) -> tuple[dict | None, list[dict], float]:
    """Find the closest library item, tolerating STT typos in the query."""
    query = _music_strip_prefix(query)
    index_hits: list[tuple[float, dict]] = []
    try:
        index_hits = await _music_index_resolve(query, media_type, limit)
    except Exception as exc:
        print(f"music index resolve error={exc!r}", flush=True)
    play_threshold = 0.65 if _music_wants_alternate(query) else 0.85
    if index_hits and index_hits[0][0] >= play_threshold:
        items = [_music_index_item(entry) for _, entry in index_hits]
        print(
            f"music index match={items[0]['name']!r} score={index_hits[0][0]:.2f}",
            flush=True,
        )
        return items[0], items[:limit], index_hits[0][0]

    exact = _music_flat_results(
        await _music_search_results(query, media_type, limit=limit)
    )
    if exact:
        if not _music_wants_alternate(query):
            scored_exact = [
                (_music_similarity(query, item, media_type), item) for item in exact
            ]
            best_similarity = max(score for score, _ in scored_exact)
            alternate_names = [
                item.get("name") or ""
                for score, item in scored_exact
                if item.get("alternate") and score >= best_similarity - 0.05
            ]
            if alternate_names:
                for index, item in enumerate(exact):
                    if not item.get("alternate") and any(
                        _music_same_song_name(item.get("name") or "", name)
                        for name in alternate_names
                    ):
                        if index:
                            exact.insert(0, exact.pop(index))
                        break
        return exact[0], exact[:limit], 1.0
    if index_hits and index_hits[0][0] >= 0.65:
        items = [_music_index_item(entry) for _, entry in index_hits]
        print(
            f"music index match={items[0]['name']!r} score={index_hits[0][0]:.2f}",
            flush=True,
        )
        return items[0], items[:limit], index_hits[0][0]

    pool: list[dict] = []
    tokens = _music_tokens(query)

    async def collect(media: str) -> list[dict]:
        found: list[dict] = []
        for token in tokens:
            try:
                found.extend(
                    _music_flat_results(
                        await _music_search_results(token, media, limit=25)
                    )
                )
            except Exception:
                continue
        return found

    pool.extend(await collect(media_type))
    if media_type:
        best_typed = max(
            (_music_similarity(query, item, media_type) for item in pool), default=0.0
        )
        if best_typed < 0.75:
            # The caller may have guessed the media type wrong.
            pool.extend(await collect(""))

    deduped: dict[str, dict] = {}
    for item in pool:
        if item.get("uri"):
            deduped.setdefault(item["uri"], item)
    if not deduped:
        return None, [], 0.0

    ranked = sorted(
        ((_music_similarity(query, item, media_type), item) for item in deduped.values()),
        key=lambda pair: pair[0],
        reverse=True,
    )
    ranked = _music_prefer_normal(ranked, query)
    return ranked[0][1], [item for _, item in ranked[:limit]], ranked[0][0]


async def _music_resolve_with_tail(
    query: str, media_type: str = "", limit: int = 5
) -> tuple[dict | None, list[dict], float]:
    item, candidates, score = await _music_resolve(query, media_type, limit)
    if item is not None and score >= 0.85:
        return item, candidates, score
    if media_type and media_type != "track":
        return item, candidates, score
    words = (query or "").split()
    for count in (3, 2):
        if len(words) <= count:
            continue
        tail = " ".join(words[-count:])
        if tail == query:
            continue
        try:
            alt_item, alt_candidates, alt_score = await _music_resolve(
                tail, media_type, limit
            )
        except Exception:
            continue
        if alt_item is not None and alt_score >= 0.85:
            print(
                f"music_play tail fallback={tail!r} score={alt_score:.2f}",
                flush=True,
            )
            return alt_item, alt_candidates, alt_score
    return item, candidates, score


@mcp.tool()
async def music_play(query: str = "", media_type: str = "") -> dict:
    """Включить музыку из Jellyfin на колонке в гостиной.

    Без query — случайная очередь из 50 треков. С query — исполнитель, альбом,
    трек или плейлист по названию. media_type: artist/album/track/playlist.
    Если пользователь сказал просто «включи музыку», вызывай без query и не
    спрашивай, что включить.
    """
    if err := music_ready():
        return err
    print(f"music_play query={query!r} media_type={media_type!r}", flush=True)
    if not query.strip():
        try:
            response = await ha_service(
                "music_assistant/get_library",
                {
                    "config_entry_id": MUSIC_CONFIG_ENTRY,
                    "media_type": "track",
                    "order_by": "random",
                    "limit": MUSIC_RANDOM_LIMIT,
                    "offset": 0,
                },
                return_response=True,
            )
            uris = [item["uri"] for item in (response.get("items") or []) if item.get("uri")]
            if not uris:
                return {"status": "error", "message": "В библиотеке Jellyfin не нашлось треков."}
            await ha_service(
                "music_assistant/play_media",
                {
                    "entity_id": MUSIC_PLAYER,
                    "media_id": uris,
                    "media_type": "track",
                    "enqueue": "replace",
                },
            )
        except Exception as exc:
            return {"status": "error", "message": f"Не удалось включить музыку: {exc}"}
        return {
            "status": "ok",
            "message": "Включаю случайную музыку из Jellyfin в гостиной.",
            "tracks": len(uris),
        }

    query = _music_strip_prefix(query)
    try:
        item, candidates, score = await _music_resolve_with_tail(
            query, media_type, limit=5
        )
        if item is None or score < 0.65:
            print(f"music_play not_found score={score:.2f}", flush=True)
            return {"status": "not_found", "message": f"Не нашёл «{query}» в Jellyfin."}
        ambiguous_threshold = 0.65 if _music_wants_alternate(query) else 0.85
        if score < ambiguous_threshold:
            names = [c["name"] for c in candidates[:3]]
            print(
                f"music_play ambiguous score={score:.2f} candidates={names!r}",
                flush=True,
            )
            return {
                "status": "ambiguous",
                "message": (
                    f"Не уверен, что включить: {', '.join(names)}. Что поставить?"
                    if names
                    else f"Не уверен, что имелось в виду под «{query}»."
                ),
                "candidates": candidates,
            }
        await ha_service(
            "music_assistant/play_media",
            {
                "entity_id": MUSIC_PLAYER,
                "media_id": item["uri"],
                "media_type": item["type"],
                "enqueue": "replace",
            },
        )
        print(
            f"music_play played={item['name']!r} score={score:.2f}", flush=True
        )
    except Exception as exc:
        print(f"music_play error={exc!r}", flush=True)
        return {"status": "error", "message": f"Не удалось включить «{query}»: {exc}"}
    return {
        "status": "ok",
        "message": f"Включаю «{item['name']}» в гостиной.",
        "played": item,
        "corrected": score < 0.99,
    }


MUSIC_DB_DIR = os.environ.get("MUSIC_DB_DIR", "/music-assistant-data")


def _music_db_copy() -> str:
    """Copy the Music Assistant library DB and WAL to a writable temp path."""
    source = os.path.join(MUSIC_DB_DIR, "library.db")
    if not os.path.isfile(source):
        raise FileNotFoundError(f"Music Assistant database not found: {source}")
    temp_dir = tempfile.mkdtemp(prefix="ma-db-")
    target = os.path.join(temp_dir, "library.db")
    shutil.copyfile(source, target)
    for suffix in ("-wal", "-shm"):
        extra = source + suffix
        if os.path.isfile(extra):
            shutil.copyfile(extra, target + suffix)
    return target


async def _latest_release(artist: str, kind: str = "album") -> dict | None:
    """Find the newest release by year for an artist.

    kind:
      album       — >= 3 tracks (album or EP)
      maxi_single — exactly 2 tracks
      single/track— exactly 1 track
    """
    artist_query = (artist or "").strip()
    if not artist_query:
        return None

    entries = await _music_get_index()
    hit = _music_find_artist(artist_query, entries)
    artist_name = hit[1].get("name") if hit else artist_query
    artist_uri = hit[1].get("uri") if hit else ""

    db_path = _music_db_copy()
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            artist_id = None
            if artist_uri.startswith("library://artist/"):
                try:
                    artist_id = int(artist_uri.rsplit("/", 1)[-1])
                except ValueError:
                    artist_id = None

            row = None
            if artist_id is not None:
                row = conn.execute(
                    "SELECT item_id, name FROM artists WHERE item_id = ?",
                    (artist_id,),
                ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT item_id, name FROM artists "
                    "WHERE lower(name) = lower(?) LIMIT 1",
                    (artist_name,),
                ).fetchone()
            if row is None:
                search_name = re.sub(r"[^0-9a-zа-яё]+", "", artist_name.lower())
                row = conn.execute(
                    "SELECT item_id, name FROM artists "
                    "WHERE search_name = ? LIMIT 1",
                    (search_name,),
                ).fetchone()
            if row is None:
                return None
            artist_id = int(row["item_id"])
            artist_name = row["name"]

            rows = conn.execute(
                """
                SELECT a.item_id, a.name, a.version, a.album_type, a.year,
                       (SELECT COUNT(*) FROM album_tracks at
                        WHERE at.album_id = a.item_id) AS track_count,
                       a.timestamp_added
                FROM albums a
                JOIN album_artists aa ON aa.album_id = a.item_id
                WHERE aa.artist_id = ?
                ORDER BY COALESCE(a.year, 0) DESC,
                         COALESCE(a.timestamp_added, 0) DESC,
                         a.name
                """,
                (artist_id,),
            ).fetchall()

            if kind == "album":
                wanted = lambda count: count >= 3
            elif kind == "maxi_single":
                wanted = lambda count: count == 2
            elif kind in ("single", "track"):
                wanted = lambda count: count == 1
            else:
                return None

            for album in rows:
                track_count = int(album["track_count"] or 0)
                if not wanted(track_count):
                    continue
                album_id = int(album["item_id"])
                result = {
                    "kind": kind,
                    "artist": artist_name,
                    "album": {
                        "type": "album",
                        "name": album["name"] or "",
                        "uri": f"library://album/{album_id}",
                        "version": album["version"] or "",
                        "album_type": album["album_type"] or "",
                        "year": album["year"],
                        "artists": [artist_name],
                    },
                    "tracks": track_count,
                    "track": None,
                }
                if kind in ("single", "track"):
                    track = conn.execute(
                        """
                        SELECT t.item_id, t.name
                        FROM tracks t
                        JOIN album_tracks at ON at.track_id = t.item_id
                        WHERE at.album_id = ?
                        ORDER BY at.disc_number, at.track_number, t.name
                        LIMIT 1
                        """,
                        (album_id,),
                    ).fetchone()
                    if track is None:
                        continue
                    result["track"] = {
                        "type": "track",
                        "name": track["name"] or "",
                        "uri": f"library://track/{int(track['item_id'])}",
                    }
                return result
            return None
        finally:
            conn.close()
    finally:
        shutil.rmtree(os.path.dirname(db_path), ignore_errors=True)


@mcp.tool()
async def music_play_latest_album(artist: str = "") -> dict:
    """Включить последний альбом или EP исполнителя (3 и более треков)."""
    if err := music_ready():
        return err
    print(f"music_play_latest_album artist={artist!r}", flush=True)
    try:
        candidate = await _latest_release(artist, "album")
    except Exception as exc:
        print(f"music_play_latest_album error={exc!r}", flush=True)
        return {"status": "error", "message": f"Не удалось найти альбом: {exc}"}
    if not candidate:
        return {
            "status": "not_found",
            "message": f"Не нашёл альбом или EP у «{artist}».",
        }
    album = candidate["album"]
    await ha_service(
        "music_assistant/play_media",
        {
            "entity_id": MUSIC_PLAYER,
            "media_id": album["uri"],
            "media_type": "album",
            "enqueue": "replace",
        },
    )
    return {
        "status": "ok",
        "message": (
            f"Включаю последний альбом {candidate['artist']} — «{album['name']}»."
        ),
        "album": album,
        "tracks": candidate["tracks"],
    }


@mcp.tool()
async def music_play_latest_track(artist: str = "", kind: str = "track") -> dict:
    """Включить последний трек, сингл или макси-сингл исполнителя.

    kind:
      track/single — ровно 1 трек
      maxi_single  — ровно 2 трека
    """
    if err := music_ready():
        return err
    kind = (kind or "track").strip().lower()
    if kind not in ("track", "single", "maxi_single"):
        kind = "track"
    print(
        f"music_play_latest_track artist={artist!r} kind={kind!r}",
        flush=True,
    )
    try:
        candidate = await _latest_release(artist, kind)
    except Exception as exc:
        print(f"music_play_latest_track error={exc!r}", flush=True)
        return {"status": "error", "message": f"Не удалось найти трек: {exc}"}
    if not candidate:
        label = "макси-сингл" if kind == "maxi_single" else "сингл"
        return {
            "status": "not_found",
            "message": f"Не нашёл {label} у «{artist}».",
        }
    album = candidate["album"]
    if kind == "maxi_single":
        await ha_service(
            "music_assistant/play_media",
            {
                "entity_id": MUSIC_PLAYER,
                "media_id": album["uri"],
                "media_type": "album",
                "enqueue": "replace",
            },
        )
        message = (
            f"Включаю последний макси-сингл {candidate['artist']} — "
            f"«{album['name']}»."
        )
        track = None
    else:
        track = candidate["track"]
        await ha_service(
            "music_assistant/play_media",
            {
                "entity_id": MUSIC_PLAYER,
                "media_id": track["uri"],
                "media_type": "track",
                "enqueue": "replace",
            },
        )
        label = "трек" if kind == "track" else "сингл"
        message = (
            f"Включаю последний {label} {candidate['artist']} — "
            f"«{track['name']}»."
        )
    return {
        "status": "ok",
        "message": message,
        "album": album,
        "track": track,
        "tracks": candidate["tracks"],
    }


@mcp.tool()
async def music_search(query: str, media_type: str = "") -> dict:
    """Найти музыку в Jellyfin по названию (исполнитель/альбом/трек/плейлист)."""
    if err := music_ready():
        return err
    print(f"music_search query={query!r} media_type={media_type!r}", flush=True)
    if not query.strip():
        return {"status": "error", "message": "Укажите название."}
    try:
        best, candidates, score = await _music_resolve(query, media_type, limit=10)
    except Exception as exc:
        return {"status": "error", "message": f"Поиск не удался: {exc}"}
    if best is None:
        return {"status": "not_found", "message": f"В Jellyfin ничего не найдено по «{query}»."}
    return {
        "status": "ok",
        "count": len(candidates),
        "results": candidates,
        "corrected": score < 0.99,
        "message": "; ".join(f"{x['name']} ({x['type']})" for x in candidates[:5]),
    }


@mcp.tool()
async def music_status() -> dict:
    """Что сейчас играет на колонке в гостиной."""
    if err := music_ready():
        return err
    try:
        state = await ha_state(MUSIC_PLAYER)
    except Exception as exc:
        return {"status": "error", "message": f"Не удалось получить состояние: {exc}"}
    attrs = state.get("attributes") or {}
    return {
        "status": "ok",
        "state": state.get("state"),
        "title": attrs.get("media_title"),
        "artist": attrs.get("media_artist"),
        "album": attrs.get("media_album_name"),
        "volume": attrs.get("volume_level"),
        "message": music_message_for(state),
    }


@mcp.tool()
async def music_pause() -> dict:
    """Поставить музыку в гостиной на паузу."""
    if err := music_ready():
        return err
    await ha_service("media_player/media_pause", {"entity_id": MUSIC_PLAYER})
    return {"status": "ok", "message": "Пауза."}


@mcp.tool()
async def music_resume() -> dict:
    """Продолжить музыку в гостиной."""
    if err := music_ready():
        return err
    await ha_service("media_player/media_play", {"entity_id": MUSIC_PLAYER})
    return {"status": "ok", "message": "Продолжаю."}


@mcp.tool()
async def music_stop() -> dict:
    """Остановить музыку в гостиной."""
    if err := music_ready():
        return err
    await ha_service("media_player/media_stop", {"entity_id": MUSIC_PLAYER})
    return {"status": "ok", "message": "Музыка остановлена."}


@mcp.tool()
async def music_next() -> dict:
    """Следующий трек в гостиной."""
    if err := music_ready():
        return err
    await ha_service("media_player/media_next_track", {"entity_id": MUSIC_PLAYER})
    return {"status": "ok", "message": "Следующий трек."}


@mcp.tool()
async def music_previous() -> dict:
    """Предыдущий трек в гостиной."""
    if err := music_ready():
        return err
    await ha_service("media_player/media_previous_track", {"entity_id": MUSIC_PLAYER})
    return {"status": "ok", "message": "Предыдущий трек."}


async def _news_todo_sources() -> list | None:
    """Read the HA news todo list, or None when it is not configured.

    Each active item is "Name | https://rss-url". Completed items are
    disabled. An existing but empty list means "all sources off". A missing
    list (or an unreachable HA) returns None so the legacy toggles/env
    fallback can be used.
    """
    if not NEWS_TODO_ENTITY:
        return None
    try:
        response = await ha_service(
            "todo/get_items",
            {
                "entity_id": NEWS_TODO_ENTITY,
                "status": ["needs_action", "completed"],
            },
            return_response=True,
        )
    except Exception as exc:
        print("news todo unavailable", exc, flush=True)
        return None
    if not isinstance(response, dict):
        return None
    data = response.get(NEWS_TODO_ENTITY)
    if not isinstance(data, dict) or "items" not in data:
        return None

    sources = []
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("status") or "") != "needs_action":
            continue
        summary = str(item.get("summary") or "").strip()
        match = re.search(r"https?://\S+", summary, re.IGNORECASE)
        if not match:
            continue
        url = match.group(0).rstrip(").,;]>\"'")
        name = summary[: match.start()].strip()
        name = name.strip("| -—–:,").strip()
        sources.append({"key": "", "url": url, "name": name})

    seen = set()
    unique = []
    for source in sources:
        if source["url"] in seen:
            continue
        seen.add(source["url"])
        unique.append(source)
    return unique


async def _news_sources_from_ha() -> list:
    """Build the active feed list from the HA todo list or legacy toggles."""
    todo_sources = await _news_todo_sources()
    if todo_sources is not None:
        return todo_sources

    try:
        states = await ha_states()
    except Exception as exc:
        print("news sources: HA unavailable, using env defaults", exc, flush=True)
        return [{"key": "", "url": url, "name": ""} for url in NEWS_FEEDS]

    by_id = {
        state["entity_id"]: state
        for state in states
        if isinstance(state, dict) and state.get("entity_id")
    }
    toggles = [
        entity_id
        for entity_id in by_id
        if entity_id.startswith(NEWS_BOOL_PREFIX)
    ]
    if not toggles:
        return [{"key": "", "url": url, "name": ""} for url in NEWS_FEEDS]

    sources = []
    for entity_id in toggles:
        state = by_id.get(entity_id) or {}
        if str(state.get("state") or "").lower() != "on":
            continue
        key = entity_id[len(NEWS_BOOL_PREFIX):]
        url_state = by_id.get(f"{NEWS_URL_PREFIX}{key}{NEWS_URL_SUFFIX}") or {}
        url = str(url_state.get("state") or "").strip()
        if not url:
            url = str((NEWS_SOURCES.get(key) or {}).get("url") or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            continue
        name_state = by_id.get(f"{NEWS_URL_PREFIX}{key}{NEWS_NAME_SUFFIX}") or {}
        name = str(name_state.get("state") or "").strip()
        if not name:
            name = str((NEWS_SOURCES.get(key) or {}).get("label") or "")
        sources.append({"key": key, "url": url, "name": name})

    seen = set()
    unique = []
    for source in sources:
        if source["url"] in seen:
            continue
        seen.add(source["url"])
        unique.append(source)
    return unique


def _strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _feed_source(root, url: str, preferred: str = "") -> str:
    if preferred:
        return preferred
    host = url.split("//", 1)[-1].split("/", 1)[0].lower()
    for key, name in NEWS_SOURCE_NAMES.items():
        if key in host:
            return name
    atom = "{http://www.w3.org/2005/Atom}"
    title = root.findtext("channel/title") or root.findtext(f"{atom}title") or ""
    title = _strip_html(title)
    return title.split(":", 1)[0].strip() or host


def _parse_news_feed(body: bytes, url: str, preferred: str = "") -> list:
    root = ET.fromstring(body)
    source = _feed_source(root, url, preferred)
    atom = "{http://www.w3.org/2005/Atom}"
    rows = []

    for node in root.findall(".//item"):
        title = _strip_html(node.findtext("title") or "")
        if not title:
            continue
        rows.append(
            {
                "source": source,
                "title": title,
                "link": (node.findtext("link") or "").strip(),
                "summary": _strip_html(node.findtext("description") or ""),
                "published": (node.findtext("pubDate") or "").strip(),
            }
        )

    for node in root.findall(f".//{atom}entry"):
        title = _strip_html(node.findtext(f"{atom}title") or "")
        if not title:
            continue
        link_node = node.find(f"{atom}link")
        rows.append(
            {
                "source": source,
                "title": title,
                "link": (link_node.get("href") if link_node is not None else "") or "",
                "summary": _strip_html(
                    node.findtext(f"{atom}summary")
                    or node.findtext(f"{atom}content")
                    or ""
                ),
                "published": (
                    node.findtext(f"{atom}updated")
                    or node.findtext(f"{atom}published")
                    or ""
                ).strip(),
            }
        )

    for row in rows:
        try:
            parsed = dtparse.parse(row["published"]) if row["published"] else None
            row["_ts"] = parsed.timestamp() if parsed else 0.0
        except Exception:
            row["_ts"] = 0.0
    return rows


async def _fetch_news_feed(client: httpx.AsyncClient, source: dict) -> list:
    url = source["url"]
    try:
        response = await client.get(url)
        response.raise_for_status()
        return _parse_news_feed(
            response.content, url, source.get("name") or ""
        )
    except Exception as exc:
        print("news feed failed", url, exc, flush=True)
        return []


def _news_spoken(items: list) -> str:
    if not items:
        return ""
    parts = [f"{item['source']}: {item['title'].rstrip(' .')}" for item in items]
    return "Последние новости. " + ". ".join(parts) + "."


async def _load_news() -> tuple[list, list]:
    sources = await _news_sources_from_ha()
    if not sources:
        return [], []

    cache_key = "|".join(
        f"{source.get('name', '')}|{source['url']}" for source in sources
    )
    now = time.time()
    with NEWS_LOCK:
        cached = list(NEWS_CACHE["items"])
        cached_at = NEWS_CACHE["ts"]
        cached_key = NEWS_CACHE["key"]
    if cached and cached_key == cache_key and now - cached_at < NEWS_TTL:
        return sources, cached

    async with httpx.AsyncClient(
        timeout=NEWS_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": "soulsync-voice-news/1.0"},
    ) as client:
        batches = await asyncio.gather(
            *[_fetch_news_feed(client, source) for source in sources],
            return_exceptions=True,
        )

    rows = []
    for batch in batches:
        if isinstance(batch, list):
            rows.extend(batch)

    seen = set()
    unique = []
    per_source = {}
    for row in sorted(rows, key=lambda item: item.get("_ts", 0.0), reverse=True):
        key = row["title"].casefold()
        if key in seen:
            continue
        source = row["source"]
        if per_source.get(source, 0) >= NEWS_PER_SOURCE:
            continue
        seen.add(key)
        per_source[source] = per_source.get(source, 0) + 1
        unique.append(row)

    with NEWS_LOCK:
        NEWS_CACHE["ts"] = now
        NEWS_CACHE["key"] = cache_key
        NEWS_CACHE["items"] = unique
    return sources, unique


def _balance_by_source(items: list, count: int) -> list:
    """Take news round-robin so every enabled source is represented."""
    by_source = {}
    for item in items:
        by_source.setdefault(item["source"], []).append(item)
    for source_items in by_source.values():
        source_items.sort(key=lambda item: item.get("_ts", 0.0), reverse=True)

    selected = []
    while len(selected) < count:
        round_items = []
        for source_items in by_source.values():
            if source_items:
                round_items.append(source_items.pop(0))
        if not round_items:
            break
        round_items.sort(key=lambda item: item.get("_ts", 0.0), reverse=True)
        selected.extend(round_items[: count - len(selected)])
    return selected


@mcp.tool()
async def web_news(limit: int = 4, topic: str = "") -> dict:
    """Последние новости из RSS-лент.

    Используй для «какие новости», «что нового», «последние новости» и
    «новости про ...». Возвращает заголовки и поле spoken для озвучивания.
    Не выдумывай новости: если status=error, скажи, что не удалось их получить.
    """
    try:
        sources, items = await _load_news()
    except Exception as exc:
        return {"status": "error", "message": f"Не удалось получить новости: {exc}"}
    if not sources:
        return {
            "status": "off",
            "message": "Все источники новостей выключены.",
        }
    if not items:
        return {"status": "error", "message": "Не удалось получить новости."}

    if topic:
        words = [
            word for word in re.findall(r"\w+", topic.casefold()) if len(word) >= 3
        ]
        if words:
            filtered = [
                item
                for item in items
                if all(
                    word in (item["title"] + " " + item["summary"]).casefold()
                    for word in words
                )
            ]
            if not filtered:
                return {
                    "status": "ok",
                    "count": 0,
                    "headlines": [],
                    "spoken": f"По теме «{topic}» свежих новостей не нашёл.",
                }
            items = filtered

    count = max(1, min(8, int(limit or NEWS_LIMIT)))
    top = _balance_by_source(items, count)
    headlines = [
        {
            "source": item["source"],
            "title": item["title"],
            "link": item["link"],
            "summary": item["summary"],
            "published": item["published"],
        }
        for item in top
    ]
    return {
        "status": "ok",
        "count": len(headlines),
        "headlines": headlines,
        "spoken": _news_spoken(top),
    }


@mcp.tool()
async def web_search(query: str) -> dict:
    """Найти в интернете свежие факты, погоду, новости, цены или ответ на вопрос.

    Используй, когда нужны актуальные данные или ты не уверен в факте.
    Возвращает краткий ответ и источники.
    """
    if not OPENROUTER_API_KEY:
        return {
            "status": "error",
            "message": "OPENROUTER_API_KEY не настроен в assistant-mcp.",
        }
    payload = {
        "model": OPENROUTER_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a web search and fact-checking assistant. "
                    "Search the web for the user's query and answer concisely "
                    "in the user's language. Do not use markdown. "
                    "Give only the key facts; sources may be listed separately."
                ),
            },
            {"role": "user", "content": query},
        ],
        "plugins": [{"id": "web"}],
        "stream": False,
        "temperature": 0.2,
    }
    models = [OPENROUTER_MODEL]
    if OPENROUTER_FALLBACK_MODEL and OPENROUTER_FALLBACK_MODEL != OPENROUTER_MODEL:
        models.append(OPENROUTER_FALLBACK_MODEL)
    try:
        r = None
        for model_name in models:
            payload["model"] = model_name
            async with httpx.AsyncClient(timeout=90) as client:
                for attempt in range(2):
                    r = await client.post(
                        "https://openrouter.ai/api/v1/chat/completions",
                        headers={
                            "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                            "Content-Type": "application/json",
                            "HTTP-Referer": os.environ.get("PUBLIC_BASE_URL", "http://assistant-mcp:8600"),
                            "X-Title": "Home Assistant Voice",
                        },
                        json=payload,
                    )
                    if r.status_code == 429 and attempt < 1:
                        await asyncio.sleep(1.5)
                        continue
                    break
            if r.status_code != 429:
                break
        r.raise_for_status()
        data = r.json()
    except Exception as exc:
        return {"status": "error", "message": f"Веб-поиск не удался: {exc}"}
    message = ((data.get("choices") or [{}])[0].get("message") or {})
    answer = (message.get("content") or "").strip()
    sources = []
    for annotation in message.get("annotations") or []:
        url = ((annotation.get("url_citation") or {}).get("url") or "").strip()
        if url and url not in sources:
            sources.append(url)
    if not answer:
        return {"status": "error", "message": "Веб-поиск не вернул ответ."}
    return {
        "status": "ok",
        "query": query,
        "answer": answer,
        "sources": sources[:5],
    }


class BearerAuth(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if not _reminders_loaded:
            asyncio.create_task(_ensure_reminders())
        _ensure_speaker_status()
        _jellyfin_watch_start()
        if (
            API_KEY
            and request.url.path not in ("/health", "/alarm-ring.flac")
            and not request.url.path.startswith("/sounds/")
            and not request.url.path.startswith("/jellyfin/")
        ):
            if request.headers.get("authorization", "") != f"Bearer {API_KEY}":
                return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)


app = mcp.streamable_http_app()
app.add_middleware(BearerAuth)


async def health(request):
    return JSONResponse(
        {
            "ok": True,
            "calendar": CALENDAR_LABEL,
            "jellyfin_watch": {
                "enabled": JELLYFIN_WATCH_ENABLED,
                "state": _jellyfin_watch_state,
                "last": _jellyfin_watch_last_result,
            },
        }
    )


async def alarm_sound(request):
    return FileResponse(ALARM_SOUND_PATH, media_type="audio/flac")


async def speaker_sound(request):
    name = request.path_params.get("name", "")
    if name not in {"spotter_start.mp3", "spotter_cancel.mp3"}:
        return JSONResponse({"error": "not found"}, status_code=404)
    path = os.path.join(SOUNDS_DIR, name)
    if not os.path.isfile(path):
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(path, media_type="audio/mpeg")


async def music_index_refresh(request):
    await _music_index_start()
    wait = request.query_params.get("wait", "").lower() in ("1", "true", "yes")
    now = time.time()
    if _music_index_rebuilding:
        return JSONResponse(
            {
                "ok": True,
                "status": "running",
                "items": len(_music_index_entries),
                "built_at": _music_index_built_at,
            }
        )
    if (
        not wait
        and _music_index_entries
        and now - _music_index_last_attempt < _MUSIC_INDEX_MIN_REFRESH
    ):
        return JSONResponse(
            {
                "ok": True,
                "status": "throttled",
                "retry_after": round(
                    _MUSIC_INDEX_MIN_REFRESH - (now - _music_index_last_attempt), 1
                ),
                "items": len(_music_index_entries),
                "built_at": _music_index_built_at,
            }
        )
    if wait:
        ok = await _music_index_rebuild("manual")
        return JSONResponse(
            {
                "ok": ok,
                "status": "rebuilt" if ok else "failed",
                "items": len(_music_index_entries),
                "built_at": _music_index_built_at,
            }
        )
    asyncio.create_task(_music_index_rebuild("manual"))
    return JSONResponse(
        {
            "ok": True,
            "status": "started",
            "items": len(_music_index_entries),
            "built_at": _music_index_built_at,
        }
    )


async def jellyfin_sync(request):
    provided = (
        request.headers.get("X-API-Key")
        or request.query_params.get("api_key")
        or ""
    )
    if API_KEY and provided != API_KEY:
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    started = _jellyfin_sync_start("manual")
    return JSONResponse(
        {"ok": True, "status": "started" if started else "already_running"}
    )


async def jellyfin_item_added(request):
    provided = (
        request.headers.get("X-Webhook-Secret")
        or request.query_params.get("secret")
        or ""
    )
    if JELLYFIN_WEBHOOK_SECRET and provided != JELLYFIN_WEBHOOK_SECRET:
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    _jellyfin_watch_wake.set()
    return JSONResponse({"ok": True, "status": "checking"})


app.router.routes.append(Route("/health", health))
app.router.routes.append(Route("/alarm-ring.flac", alarm_sound))
app.router.routes.append(Route("/sounds/{name}", speaker_sound))
app.router.routes.append(
    Route("/music-index/refresh", music_index_refresh, methods=["GET", "POST"])
)
app.router.routes.append(
    Route("/jellyfin/sync", jellyfin_sync, methods=["GET", "POST"])
)
app.router.routes.append(
    Route("/jellyfin/item-added", jellyfin_item_added, methods=["POST"])
)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="info")
