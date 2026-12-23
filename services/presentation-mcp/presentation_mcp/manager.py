"""Deck storage, asset handling and public URLs for freeform Typst decks."""

import base64
import binascii
import json
import re
import secrets
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .config import (
    DECKS_DIR,
    MAX_ASSET_BYTES,
    MAX_TOTAL_ASSET_BYTES,
    PUBLIC_BASE_URL,
)
from .renderer import compile_deck, validate_typst_source

DECK_ID_RE = re.compile(r"^[a-f0-9]{32}$")
SLIDE_FILE_RE = re.compile(r"^slide-\d+\.png$")
ALLOWED_ASSET_RE = re.compile(
    r"^[A-Za-z0-9._-]+\.(png|jpg|jpeg|svg|webp|gif)$", re.IGNORECASE
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_deck_id(deck_id: str) -> str:
    deck_id = (deck_id or "").strip()
    if not DECK_ID_RE.match(deck_id):
        raise ValueError("invalid deck id")
    return deck_id


def deck_dir(deck_id: str) -> Path:
    return DECKS_DIR / validate_deck_id(deck_id)


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _decode_assets(assets_json: str | dict | None) -> dict[str, bytes]:
    if not assets_json:
        return {}
    if isinstance(assets_json, str):
        try:
            assets = json.loads(assets_json)
        except json.JSONDecodeError as exc:
            raise ValueError(f"assets_json is not valid JSON: {exc}") from exc
    else:
        assets = assets_json
    if not isinstance(assets, dict):
        raise ValueError("assets_json must be a JSON object")
    decoded: dict[str, bytes] = {}
    total = 0
    for name, encoded in assets.items():
        if not isinstance(name, str) or not ALLOWED_ASSET_RE.match(name):
            raise ValueError(f"unsafe asset filename: {name!r}")
        if not isinstance(encoded, str):
            raise ValueError(f"asset {name}: expected base64 string")
        if "," in encoded and encoded.strip().startswith("data:"):
            encoded = encoded.split(",", 1)[1]
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"asset {name}: invalid base64") from exc
        if len(data) > MAX_ASSET_BYTES:
            raise ValueError(f"asset {name}: exceeds size limit")
        total += len(data)
        if total > MAX_TOTAL_ASSET_BYTES:
            raise ValueError("total assets exceed size limit")
        decoded[name] = data
    return decoded


def preview_urls(deck_id: str, token: str, page_count: int) -> dict:
    base = f"{PUBLIC_BASE_URL}/preview/{deck_id}/{token}"
    return {
        "preview_url": base,
        "pdf_url": f"{base}/deck.pdf",
        "meta_url": f"{base}/meta",
        "slides": [
            f"{base}/slides/slide-{index}.png"
            for index in range(1, page_count + 1)
        ],
    }


def _deck_title(meta: dict, source: str = "") -> str:
    title = str(meta.get("title") or "").strip()
    if title and title != "Presentation":
        return title
    return "Presentation"


def public_summary(meta: dict, source: str = "") -> dict:
    urls = preview_urls(meta["id"], meta["preview_token"], meta.get("page_count") or 0)
    return {
        "deck_id": meta["id"],
        "title": _deck_title(meta, source),
        "page_count": meta.get("page_count") or 0,
        "created_at": meta.get("created_at") or "",
        "updated_at": meta.get("updated_at") or "",
        "warnings": meta.get("warnings") or [],
        **urls,
        "markdown_link": f"[Открыть презентацию]({urls['preview_url']})",
    }


def list_decks() -> list[dict]:
    if not DECKS_DIR.exists():
        return []
    decks = []
    for path in sorted(DECKS_DIR.iterdir()):
        if not path.is_dir() or not DECK_ID_RE.match(path.name):
            continue
        meta = _read_json(path / "meta.json")
        if meta:
            decks.append(public_summary(meta))
    decks.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return decks


def get_deck(deck_id: str) -> dict | None:
    try:
        directory = deck_dir(deck_id)
    except ValueError:
        return None
    meta = _read_json(directory / "meta.json")
    if not meta:
        return None
    source = ""
    try:
        source = (directory / "deck.typ").read_text(encoding="utf-8")
    except OSError:
        pass
    summary = public_summary(meta, source)
    return {**summary, "typst_source": source}


def get_public_preview(deck_id: str, token: str) -> dict | None:
    try:
        directory = deck_dir(deck_id)
    except ValueError:
        return None
    meta = _read_json(directory / "meta.json")
    if not meta:
        return None
    expected = str(meta.get("preview_token") or "")
    if not expected or not secrets.compare_digest(str(token or ""), expected):
        return None
    return public_summary(meta)


async def create_deck(
    typst_source: str,
    assets_json=None,
    title: str = "",
) -> dict:
    source = validate_typst_source(typst_source)
    assets = _decode_assets(assets_json)
    deck_id = uuid.uuid4().hex
    directory = DECKS_DIR / deck_id
    (directory / "assets").mkdir(parents=True, exist_ok=True)
    (directory / "out").mkdir(parents=True, exist_ok=True)
    for name, data in assets.items():
        (directory / "assets" / name).write_bytes(data)
    meta = {
        "id": deck_id,
        "preview_token": secrets.token_urlsafe(24),
        "title": (title or "").strip() or "Presentation",
        "page_count": 0,
        "warnings": [],
        "created_at": _now(),
        "updated_at": _now(),
    }
    try:
        render = await compile_deck(directory, source)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    meta["page_count"] = render["page_count"]
    meta["updated_at"] = _now()
    _write_json(directory / "meta.json", meta)
    return public_summary(meta)


async def compile_presentation(deck_id: str) -> dict:
    directory = deck_dir(deck_id)
    meta = _read_json(directory / "meta.json")
    if not meta:
        raise ValueError("deck not found")
    source_path = directory / "deck.typ"
    if not source_path.is_file():
        raise ValueError("deck source not found")
    source = source_path.read_text(encoding="utf-8")
    render = await compile_deck(directory, source)
    meta["page_count"] = render["page_count"]
    meta["updated_at"] = _now()
    _write_json(directory / "meta.json", meta)
    return public_summary(meta)


def delete_deck(deck_id: str) -> bool:
    try:
        directory = deck_dir(deck_id)
    except ValueError:
        return False
    if not directory.exists():
        return False
    shutil.rmtree(directory, ignore_errors=True)
    return True


def artifact_path(deck_id: str, relative: str) -> Path | None:
    try:
        directory = deck_dir(deck_id).resolve()
    except ValueError:
        return None
    candidate = (directory / relative).resolve()
    if directory not in candidate.parents and candidate != directory:
        return None
    if not candidate.is_file():
        return None
    return candidate
