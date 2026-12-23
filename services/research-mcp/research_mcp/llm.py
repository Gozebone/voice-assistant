"""OpenAI-compatible model client for research synthesis."""

import asyncio
import json
import re

import httpx

from .config import (
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_FALLBACK_MODEL,
    LLM_MAX_TOKENS,
    LLM_MODEL,
    LLM_TEMPERATURE,
    LLM_TIMEOUT,
)


def llm_configured() -> bool:
    return bool(LLM_BASE_URL and LLM_API_KEY)


async def chat_completion(
    messages: list[dict],
    *,
    model: str | None = None,
    max_tokens: int | None = None,
    temperature: float | None = None,
    timeout: float | None = None,
) -> str:
    if not llm_configured():
        raise RuntimeError("LLM is not configured")
    base = LLM_BASE_URL.rstrip("/")
    url = f"{base}/chat/completions"
    payload = {
        "model": model or LLM_MODEL,
        "messages": messages,
        "stream": False,
        "temperature": LLM_TEMPERATURE if temperature is None else temperature,
        "max_tokens": max_tokens or LLM_MAX_TOKENS,
    }
    headers = {
        "Authorization": f"Bearer {LLM_API_KEY}",
        "Content-Type": "application/json",
    }
    models = [payload["model"]]
    if LLM_FALLBACK_MODEL and LLM_FALLBACK_MODEL != payload["model"]:
        models.append(LLM_FALLBACK_MODEL)
    last_exc: Exception | None = None
    async with httpx.AsyncClient(timeout=timeout or LLM_TIMEOUT) as client:
        for current_model in models:
            payload["model"] = current_model
            for attempt in range(2):
                try:
                    response = await client.post(url, headers=headers, json=payload)
                    if response.status_code == 429 and attempt == 0:
                        await asyncio.sleep(1.5)
                        continue
                    response.raise_for_status()
                    data = response.json()
                    content = (
                        (((data.get("choices") or [{}])[0].get("message") or {})
                         .get("content") or "")
                    )
                    if isinstance(content, list):
                        content = " ".join(
                            str(part.get("text") or "")
                            for part in content
                            if isinstance(part, dict)
                        )
                    content = str(content).strip()
                    if not content:
                        raise RuntimeError("empty model response")
                    return content
                except Exception as exc:
                    last_exc = exc
                    break
    raise RuntimeError(f"LLM request failed: {last_exc}")


def _parse_json_list(text: str) -> list[str]:
    cleaned = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.MULTILINE).strip()
    candidates = [cleaned]
    match = re.search(r"\[.*\]", cleaned, flags=re.DOTALL)
    if match:
        candidates.insert(0, match.group(0))
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except Exception:
            continue
        if isinstance(data, list):
            out = []
            for item in data:
                if isinstance(item, str):
                    value = item.strip().strip('"')
                elif isinstance(item, dict):
                    value = str(
                        item.get("query") or item.get("question") or item.get("q") or ""
                    ).strip()
                else:
                    value = ""
                if value and len(value) <= 300 and value not in out:
                    out.append(value)
            if out:
                return out
    # Fallback: numbered/bulleted lines
    lines = []
    for line in (text or "").splitlines():
        value = re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", line).strip().strip('"')
        if value and len(value) <= 300 and value not in lines:
            lines.append(value)
    return lines


async def plan_research_queries(question: str, mode: str) -> list[str]:
    fallback = [question.strip()]
    if mode == "academic":
        system = (
            "You are a research librarian. Return only a JSON array of 2-4 "
            "concise academic search queries (English and/or the user's language) "
            "that cover the question from complementary angles."
        )
        user = f"Research question:\n{question}\n\nMode: academic literature"
    elif mode == "web":
        system = (
            "You are a research planner. Return only a JSON array of 2-4 "
            "concise web search queries that cover the question from complementary angles."
        )
        user = f"Research question:\n{question}\n\nMode: web research"
    else:
        system = (
            "You are a research planner. Return only a JSON array of 2-4 "
            "concise search queries mixing general web and academic literature angles."
        )
        user = f"Research question:\n{question}\n\nMode: web + academic"
    try:
        text = await chat_completion(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=350,
            temperature=0.3,
        )
        queries = _parse_json_list(text)
        if queries:
            return queries[:4]
    except Exception:
        pass
    return fallback
