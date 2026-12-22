"""calendar tools"""

import re
import threading
from datetime import date, datetime, time as dt_time, timedelta
import caldav
from dateutil import parser as dtparse
from icalendar.prop import vDDDTypes

from .config import CALDAV_PASSWORD, CALDAV_URL, CALDAV_USERNAME, CALENDAR_DEFAULT_USER, CALENDAR_USER_MAP, TZ
from .runtime import mcp


LOCK = threading.Lock()

_CLIENT = None

_CALENDARS: dict[str, caldav.Calendar] = {}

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
