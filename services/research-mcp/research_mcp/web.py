"""Web search and page reading helpers with SSRF protection."""

import asyncio
import html
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlparse

import httpx

from .config import (
    ALLOW_PRIVATE_FETCH,
    FETCH_MAX_BYTES,
    FETCH_TIMEOUT,
    MAX_PAGE_CHARS,
    SEARCH_TIMEOUT,
    SEARXNG_LANGUAGE,
    SEARXNG_URL,
    USER_AGENT,
)
from .models import Source


def _clean_text(value: str) -> str:
    value = html.unescape(value or "")
    return re.sub(r"\s+", " ", value).strip()


class _PageExtractor(HTMLParser):
    """Extract title and visible text while dropping scripts/styles."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "iframe"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = True
        elif tag in {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "article", "section", "tr"}:
            self.text_parts.append(" ")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in {"p", "div", "li", "h1", "h2", "h3", "h4", "article", "section", "tr"}:
            self.text_parts.append(" ")

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)
        elif self._skip_depth == 0:
            self.text_parts.append(data)

    @property
    def title(self) -> str:
        return _clean_text(" ".join(self.title_parts))

    @property
    def text(self) -> str:
        return _clean_text(" ".join(self.text_parts))


def extract_page(html_text: str) -> tuple[str, str]:
    parser = _PageExtractor()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        pass
    text = parser.text or _clean_text(re.sub(r"<[^>]+>", " ", html_text or ""))
    return parser.title, text


def strip_html(value: str) -> str:
    return _clean_text(re.sub(r"<[^>]+>", " ", html.unescape(value or "")))


class _DuckDuckGoParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results: list[dict] = []
        self._current: dict | None = None
        self._capture: str | None = None
        self._buffer: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return
        attrs_map = dict(attrs)
        classes = (attrs_map.get("class") or "").split()
        href = attrs_map.get("href") or ""
        if "result__a" in classes and href:
            if self._current:
                self.results.append(self._current)
            self._current = {"title": "", "url": _decode_ddg_url(href), "snippet": ""}
            self._capture = "title"
            self._buffer = []
        elif "result__snippet" in classes and self._current is not None:
            self._capture = "snippet"
            self._buffer = []

    def handle_data(self, data):
        if self._capture:
            self._buffer.append(data)

    def handle_endtag(self, tag):
        if tag.lower() != "a" or not self._capture:
            return
        text = _clean_text(" ".join(self._buffer))
        if self._current is not None:
            self._current[self._capture] = text
        self._capture = None
        self._buffer = []

    def close(self):
        super().close()
        if self._current:
            self.results.append(self._current)
            self._current = None


def _decode_ddg_url(href: str) -> str:
    href = html.unescape(href or "").strip()
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        if target:
            return target
    return href


def parse_ddg_html(html_text: str, limit: int = 5) -> list[Source]:
    parser = _DuckDuckGoParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:
        pass
    out: list[Source] = []
    for item in parser.results:
        url = (item.get("url") or "").strip()
        title = (item.get("title") or "").strip()
        if not url.startswith(("http://", "https://")) or not title:
            continue
        out.append(
            Source(
                title=title,
                url=url,
                snippet=item.get("snippet") or "",
                provider="duckduckgo",
                kind="web",
            )
        )
        if len(out) >= limit:
            break
    return out


def parse_searxng(payload: dict, limit: int = 5) -> list[Source]:
    out: list[Source] = []
    for item in (payload or {}).get("results") or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        title = _clean_text(str(item.get("title") or ""))
        if not url.startswith(("http://", "https://")) or not title:
            continue
        out.append(
            Source(
                title=title,
                url=url,
                snippet=_clean_text(
                    str(item.get("content") or item.get("snippet") or "")
                ),
                provider="searxng",
                kind="web",
            )
        )
        if len(out) >= limit:
            break
    return out


def _host_is_private(host: str) -> bool:
    if not host:
        return True
    if host.lower() in {"localhost", "localhost.localdomain"}:
        return True
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            return True
    return False


def validate_public_url(url: str) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError("only http/https URLs are allowed")
    if not parsed.hostname:
        raise ValueError("URL has no host")
    if not ALLOW_PRIVATE_FETCH and _host_is_private(parsed.hostname):
        raise ValueError("private/loopback hosts are blocked")
    return parsed.geturl()


async def search_web(query: str, limit: int = 5) -> tuple[list[Source], list[str]]:
    query = (query or "").strip()
    if not query:
        return [], []
    errors: list[str] = []
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json,text/html"}
    async with httpx.AsyncClient(
        timeout=SEARCH_TIMEOUT, follow_redirects=True, headers=headers
    ) as client:
        if SEARXNG_URL:
            try:
                response = await client.get(
                    f"{SEARXNG_URL}/search",
                    params={
                        "q": query,
                        "format": "json",
                        "language": SEARXNG_LANGUAGE,
                    },
                )
                response.raise_for_status()
                return parse_searxng(response.json(), limit), errors
            except Exception as exc:
                errors.append(f"searxng: {exc}")
        try:
            response = await client.post(
                "https://html.duckduckgo.com/html/",
                data={"q": query},
            )
            response.raise_for_status()
            return parse_ddg_html(response.text, limit), errors
        except Exception as exc:
            errors.append(f"duckduckgo: {exc}")
    return [], errors


async def fetch_url(
    client: httpx.AsyncClient, url: str, max_chars: int = MAX_PAGE_CHARS
) -> dict:
    safe_url = validate_public_url(url)
    async with client.stream("GET", safe_url) as response:
        response.raise_for_status()
        content_type = (response.headers.get("content-type") or "").lower()
        if "pdf" in content_type:
            return {
                "url": safe_url,
                "title": "",
                "text": "",
                "content_type": content_type,
                "skipped": "pdf_not_extracted",
            }
        chunks = []
        total = 0
        async for chunk in response.aiter_bytes():
            if not chunk:
                continue
            chunks.append(chunk)
            total += len(chunk)
            if total >= FETCH_MAX_BYTES:
                break
        raw = b"".join(chunks)[:FETCH_MAX_BYTES]
    text_raw = raw.decode(response.encoding or "utf-8", errors="replace")
    if "html" in content_type or "<html" in text_raw[:2000].lower():
        title, text = extract_page(text_raw)
    else:
        title, text = "", _clean_text(text_raw)
    return {
        "url": str(response.url),
        "title": title,
        "text": text[:max_chars],
        "content_type": content_type,
        "skipped": "",
    }


async def read_sources(
    sources: list[Source], max_pages: int = 5
) -> list[str]:
    """Fetch page text for web sources; returns non-fatal errors."""
    errors: list[str] = []
    targets = [s for s in sources if s.kind == "web" and s.url][:max_pages]
    if not targets:
        return errors
    semaphore = asyncio.Semaphore(3)
    async with httpx.AsyncClient(
        timeout=FETCH_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        async def read_one(source: Source) -> None:
            async with semaphore:
                try:
                    page = await fetch_url(client, source.url)
                    if page.get("title") and not source.title:
                        source.title = page["title"]
                    if page.get("text"):
                        source.content = page["text"]
                except Exception as exc:
                    errors.append(f"fetch {source.url}: {exc}")

        await asyncio.gather(*(read_one(source) for source in targets))
    return errors


def source_domain(url: str) -> str:
    try:
        return urlparse(url).netloc.lower().removeprefix("www.")
    except Exception:
        return ""
