"""ha"""

import httpx

from .config import HA_TOKEN, HA_URL, MUSIC_CONFIG_ENTRY, MUSIC_PLAYER, TIMER_DEVICE_ID, TIMER_LANGUAGE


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
