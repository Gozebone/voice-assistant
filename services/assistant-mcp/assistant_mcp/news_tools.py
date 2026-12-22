"""news tools"""

import asyncio
import html
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
import httpx
from dateutil import parser as dtparse

from .config import NEWS_BOOL_PREFIX, NEWS_FEEDS, NEWS_LIMIT, NEWS_NAME_SUFFIX, NEWS_PER_SOURCE, NEWS_SOURCES, NEWS_SOURCE_NAMES, NEWS_TIMEOUT, NEWS_TODO_ENTITY, NEWS_TTL, NEWS_URL_PREFIX, NEWS_URL_SUFFIX, OPENROUTER_API_KEY, OPENROUTER_FALLBACK_MODEL, OPENROUTER_MODEL
from .ha import ha_service, ha_states
from .runtime import mcp


NEWS_CACHE: dict = {"ts": 0.0, "key": "", "items": []}

NEWS_LOCK = threading.Lock()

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
