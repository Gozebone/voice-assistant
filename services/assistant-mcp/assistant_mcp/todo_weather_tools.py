"""todo weather tools"""

from datetime import datetime

from .calendar_tools import calendar_events
from .config import TODO_DEFAULT_USER, TODO_USER_MAP, WEATHER_ENTITY
from .ha import ha_service, ha_state
from .news_tools import web_news
from .runtime import mcp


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
