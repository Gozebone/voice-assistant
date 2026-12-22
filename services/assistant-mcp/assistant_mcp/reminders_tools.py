"""reminders tools"""

import asyncio
import json
import os
import time
import uuid

from .config import CACHE_DIR, MUSIC_PLAYER, REMINDERS_PATH, REMINDER_DEFAULT_USER, REMINDER_PLAYER, TTS_ENTITY
from .ha import _duration_text, ha_service
from .runtime import mcp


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
