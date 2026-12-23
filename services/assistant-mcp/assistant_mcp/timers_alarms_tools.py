"""timers alarms tools"""

import re
import time
import uuid

from .config import ALARM_DAYS_ENTITY, ALARM_DAY_ALIASES, ALARM_DAY_LABELS, ALARM_ENABLED_ENTITY, ALARM_LABEL_ENTITY, ALARM_REPEAT_ENTITY, ALARM_RINGING_ENTITY, ALARM_SNOOZE_ACTIVE_ENTITY, ALARM_SNOOZE_UNTIL_ENTITY, ALARM_TIME_ENTITY
from .ha import _duration_text, _intent, _intent_error, ha_service, ha_state
from .runtime import mcp


TIMERS: dict[str, dict] = {}

def _active_timers() -> list[dict]:
    now = time.time()
    for key in [k for k, v in TIMERS.items() if v["ends_at"] <= now]:
        TIMERS.pop(key, None)
    return list(TIMERS.values())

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

_RU_UNITS = {
    "ноль": 0, "один": 1, "одна": 1, "два": 2, "две": 2, "три": 3,
    "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8,
    "девять": 9,
}
_RU_TEENS = {
    "десять": 10, "одиннадцать": 11, "двенадцать": 12,
    "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15,
    "шестнадцать": 16, "семнадцать": 17, "восемнадцать": 18,
    "девятнадцать": 19,
}
_RU_TENS = {"двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50}


def _read_ru_number(tokens: list[str], index: int):
    if index >= len(tokens):
        return None, index
    word = tokens[index]
    if word in _RU_TEENS:
        return _RU_TEENS[word], index + 1
    if word in _RU_TENS:
        value = _RU_TENS[word]
        index += 1
        if index < len(tokens) and tokens[index] in _RU_UNITS:
            unit = _RU_UNITS[tokens[index]]
            if 1 <= unit <= 9:
                value += unit
                index += 1
        return value, index
    if word in _RU_UNITS:
        return _RU_UNITS[word], index + 1
    return None, index


def _parse_ru_time(words: list[str]):
    index = 0
    while index < len(words):
        hour, next_index = _read_ru_number(words, index)
        if hour is not None and 0 <= hour <= 23:
            minute = 0
            minute_value, after_minute = _read_ru_number(words, next_index)
            if minute_value is not None and 0 <= minute_value <= 59:
                minute = minute_value
            return hour, minute
        index += 1
    return None


def _parse_alarm_time(value: str) -> str | None:
    text = (value or "").strip().lower().replace("ё", "е")
    match = re.search(r"(\d{1,2})\s*[:.]\s*(\d{2})", text)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2))
    else:
        match = re.search(r"(\d{1,2})", text)
        if match:
            hour = int(match.group(1))
            minute = 0
        else:
            words = re.findall(r"[а-я]+", text)
            parsed = _parse_ru_time(words)
            if parsed is None:
                return None
            hour, minute = parsed
        if hour < 12 and re.search(r"вечер|pm|после обеда|дня|днем|после полудня", text):
            hour += 12
        elif hour == 12 and re.search(r"утр|am|ноч", text):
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
