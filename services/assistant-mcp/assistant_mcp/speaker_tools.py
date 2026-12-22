"""speaker tools"""

import asyncio
import json
import os
import time

from .config import SPEAKER_DIR, SPEAKER_DISPLAY_NAMES, SPEAKER_ENROLL_PATH, SPEAKER_PROFILES_PATH, SPEAKER_USERS
from .ha import ha_service
from .runtime import mcp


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
