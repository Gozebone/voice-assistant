"""Validation and normalization for presentation deck specifications."""

import json
import re

from .config import ALLOWED_LANGUAGES, ALLOWED_THEMES, MAX_SLIDES

SLIDE_TYPES = (
    "title",
    "section",
    "bullets",
    "two_column",
    "quote",
    "image",
    "table",
    "evidence_table",
    "code",
    "math",
    "references",
    "closing",
)
ALLOWED_ASSET_RE = re.compile(r"^[A-Za-z0-9._-]+\.(png|jpg|jpeg|svg|webp|gif)$", re.IGNORECASE)


class DeckValidationError(ValueError):
    """Invalid deck specification."""


def _text(value, field: str, max_len: int = 5000, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    if required and not value:
        raise DeckValidationError(f"{field} is required")
    if len(value) > max_len:
        raise DeckValidationError(f"{field} exceeds {max_len} characters")
    return value


def _string_list(value, field: str, max_items: int = 30, max_len: int = 1000) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise DeckValidationError(f"{field} must be a list")
    if len(value) > max_items:
        raise DeckValidationError(f"{field} has too many items (max {max_items})")
    return [_text(item, f"{field}[{index}]", max_len=max_len, required=True)
            for index, item in enumerate(value)]


def _normalize_side(value, field: str) -> dict:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise DeckValidationError(f"{field} must be an object")
    out = {
        "heading": _text(value.get("heading"), f"{field}.heading", max_len=300),
        "bullets": _string_list(value.get("bullets"), f"{field}.bullets", max_items=12),
        "text": _text(value.get("text"), f"{field}.text", max_len=3000),
    }
    if not (out["heading"] or out["bullets"] or out["text"]):
        raise DeckValidationError(f"{field} must contain heading, bullets or text")
    return out


def _normalize_table(value, field: str) -> tuple[list[str], list[list[str]]]:
    columns = value.get("columns")
    rows = value.get("rows")
    if not isinstance(columns, list) or not columns:
        raise DeckValidationError(f"{field}.columns must be a non-empty list")
    if len(columns) > 10:
        raise DeckValidationError(f"{field}.columns supports at most 10 columns")
    norm_columns = [
        _text(col, f"{field}.columns[{i}]", max_len=120, required=True)
        for i, col in enumerate(columns)
    ]
    if not isinstance(rows, list):
        raise DeckValidationError(f"{field}.rows must be a list")
    if len(rows) > 20:
        raise DeckValidationError(f"{field}.rows supports at most 20 rows")
    norm_rows = []
    for r_index, row in enumerate(rows):
        if not isinstance(row, list):
            raise DeckValidationError(f"{field}.rows[{r_index}] must be a list")
        if len(row) > len(norm_columns):
            raise DeckValidationError(f"{field}.rows[{r_index}] has too many cells")
        cells = [
            _text(cell, f"{field}.rows[{r_index}][{c_index}]", max_len=900)
            for c_index, cell in enumerate(row)
        ]
        cells.extend([""] * (len(norm_columns) - len(cells)))
        norm_rows.append(cells)
    return norm_columns, norm_rows


def _normalize_evidence_table(value, field: str, language: str) -> tuple[list[str], list[list[str]]]:
    rows = value.get("rows")
    if not isinstance(rows, list) or not rows:
        raise DeckValidationError(f"{field}.rows must be a non-empty list")
    if len(rows) > 12:
        raise DeckValidationError(f"{field}.rows supports at most 12 rows")
    if language == "en":
        columns = ["Year", "Study", "Design", "Key finding", "Cited"]
    else:
        columns = ["Год", "Исследование", "Дизайн", "Вывод", "Цит."]
    norm_rows = []
    for index, row in enumerate(rows):
        if isinstance(row, dict):
            title = row.get("title") or row.get("study") or ""
            year = row.get("year") or ""
            design = row.get("study_design") or row.get("design") or ""
            finding = row.get("finding") or row.get("summary") or ""
            citations = row.get("citation_count", row.get("citations", ""))
            norm_rows.append(
                [
                    _text(year, f"{field}.rows[{index}].year", max_len=20),
                    _text(title, f"{field}.rows[{index}].title", max_len=220),
                    _text(design, f"{field}.rows[{index}].design", max_len=120),
                    _text(finding, f"{field}.rows[{index}].finding", max_len=320),
                    _text(citations, f"{field}.rows[{index}].citations", max_len=30),
                ]
            )
        elif isinstance(row, list):
            cells = [
                _text(cell, f"{field}.rows[{index}]", max_len=400)
                for cell in row[: len(columns)]
            ]
            cells.extend([""] * (len(columns) - len(cells)))
            norm_rows.append(cells)
        else:
            raise DeckValidationError(f"{field}.rows[{index}] must be an object or list")
    return columns, norm_rows


def normalize_slide(raw: dict, index: int, language: str) -> dict:
    field = f"slides[{index}]"
    if not isinstance(raw, dict):
        raise DeckValidationError(f"{field} must be an object")
    slide_type = _text(raw.get("type"), f"{field}.type", max_len=40, required=True).lower()
    if slide_type not in SLIDE_TYPES:
        raise DeckValidationError(
            f"{field}.type must be one of: {', '.join(SLIDE_TYPES)}"
        )
    slide = {"type": slide_type}
    title = _text(raw.get("title"), f"{field}.title", max_len=300)
    if title:
        slide["title"] = title
    notes = _text(raw.get("notes"), f"{field}.notes", max_len=3000)
    if notes:
        slide["notes"] = notes
    if slide_type == "title":
        slide["title"] = _text(raw.get("title") or raw.get("text"), f"{field}.title", max_len=300, required=True)
        slide["subtitle"] = _text(raw.get("subtitle"), f"{field}.subtitle", max_len=400)
        slide["author"] = _text(raw.get("author"), f"{field}.author", max_len=300)
    elif slide_type in ("section", "closing"):
        slide["title"] = _text(raw.get("title"), f"{field}.title", max_len=300, required=True)
        slide["subtitle"] = _text(raw.get("subtitle"), f"{field}.subtitle", max_len=400)
    elif slide_type == "bullets":
        slide["title"] = _text(raw.get("title"), f"{field}.title", max_len=300)
        slide["bullets"] = _string_list(raw.get("bullets"), f"{field}.bullets", max_items=12)
        if not slide["bullets"]:
            raise DeckValidationError(f"{field}.bullets must not be empty")
    elif slide_type == "two_column":
        slide["title"] = _text(raw.get("title"), f"{field}.title", max_len=300)
        slide["left"] = _normalize_side(raw.get("left"), f"{field}.left")
        slide["right"] = _normalize_side(raw.get("right"), f"{field}.right")
    elif slide_type == "quote":
        slide["title"] = _text(raw.get("title"), f"{field}.title", max_len=300)
        slide["text"] = _text(raw.get("text"), f"{field}.text", max_len=2000, required=True)
        slide["source"] = _text(raw.get("source"), f"{field}.source", max_len=300)
    elif slide_type == "image":
        slide["title"] = _text(raw.get("title"), f"{field}.title", max_len=300)
        asset = _text(raw.get("asset") or raw.get("image"), f"{field}.asset", max_len=160, required=True)
        if not ALLOWED_ASSET_RE.match(asset):
            raise DeckValidationError(
                f"{field}.asset must be a safe filename ending in png/jpg/jpeg/svg/webp/gif"
            )
        slide["asset"] = asset
        slide["caption"] = _text(raw.get("caption"), f"{field}.caption", max_len=500)
    elif slide_type in ("table", "evidence_table"):
        slide["title"] = _text(raw.get("title"), f"{field}.title", max_len=300)
        if slide_type == "evidence_table" and isinstance(raw.get("rows"), list) and raw["rows"] and isinstance(raw["rows"][0], dict):
            columns, rows = _normalize_evidence_table(raw, field, language)
        elif slide_type == "evidence_table":
            columns, rows = _normalize_table(raw, field)
        else:
            columns, rows = _normalize_table(raw, field)
        slide["columns"] = columns
        slide["rows"] = rows
    elif slide_type == "code":
        slide["title"] = _text(raw.get("title"), f"{field}.title", max_len=300)
        slide["code"] = _text(raw.get("code"), f"{field}.code", max_len=8000, required=True)
        slide["lang"] = _text(raw.get("lang"), f"{field}.lang", max_len=30) or "text"
    elif slide_type == "math":
        slide["title"] = _text(raw.get("title"), f"{field}.title", max_len=300)
        formula = _text(raw.get("formula"), f"{field}.formula", max_len=800, required=True)
        if "#" in formula:
            raise DeckValidationError(f"{field}.formula must not contain #")
        slide["formula"] = formula
        slide["explanation"] = _text(raw.get("explanation"), f"{field}.explanation", max_len=1500)
    elif slide_type == "references":
        slide["title"] = _text(raw.get("title"), f"{field}.title", max_len=300) or (
            "References" if language == "en" else "Источники"
        )
        slide["items"] = _string_list(raw.get("items"), f"{field}.items", max_items=30, max_len=800)
        if not slide["items"]:
            raise DeckValidationError(f"{field}.items must not be empty")
    return slide


def normalize_spec(raw) -> tuple[dict, list[str]]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DeckValidationError(f"spec is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise DeckValidationError("deck spec must be a JSON object")
    warnings: list[str] = []
    title = _text(raw.get("title"), "title", max_len=300, required=True)
    subtitle = _text(raw.get("subtitle"), "subtitle", max_len=400)
    author = _text(raw.get("author"), "author", max_len=300)
    language = _text(raw.get("language"), "language", max_len=10).lower() or "ru"
    if language not in ALLOWED_LANGUAGES:
        raise DeckValidationError(f"language must be one of: {', '.join(ALLOWED_LANGUAGES)}")
    theme = _text(raw.get("theme"), "theme", max_len=30).lower() or "research"
    if theme not in ALLOWED_THEMES:
        raise DeckValidationError(f"theme must be one of: {', '.join(ALLOWED_THEMES)}")
    aspect = _text(raw.get("aspect"), "aspect", max_len=20) or "16:9"
    if aspect != "16:9":
        raise DeckValidationError("only 16:9 aspect ratio is supported")
    raw_slides = raw.get("slides")
    if not isinstance(raw_slides, list) or not raw_slides:
        raise DeckValidationError("slides must be a non-empty list")
    if len(raw_slides) > MAX_SLIDES:
        raise DeckValidationError(f"slides supports at most {MAX_SLIDES} slides")
    slides = [normalize_slide(slide, index, language) for index, slide in enumerate(raw_slides)]
    for index, slide in enumerate(slides):
        if slide["type"] == "bullets" and len(slide.get("bullets") or []) > 8:
            warnings.append(f"slide {index + 1}: more than 8 bullets may overflow")
        if slide["type"] == "table" and len(slide.get("rows") or []) > 8:
            warnings.append(f"slide {index + 1}: large table may be too dense")
        if slide.get("title") and len(slide["title"]) > 110:
            warnings.append(f"slide {index + 1}: title is long and may wrap")
    spec = {
        "title": title,
        "subtitle": subtitle,
        "author": author,
        "language": language,
        "theme": theme,
        "aspect": aspect,
        "slides": slides,
    }
    return spec, warnings


def spec_from_outline(
    markdown: str,
    *,
    title: str = "",
    theme: str = "research",
    language: str = "ru",
    author: str = "",
) -> dict:
    """Convert a simple Markdown outline/report to a DeckSpec."""
    text = (markdown or "").strip()
    if not text:
        raise DeckValidationError("markdown outline is empty")
    lines = text.splitlines()
    deck_title = title.strip()
    slides: list[dict] = []
    current_title: str | None = None
    current_bullets: list[str] = []
    paragraphs: list[str] = []
    pending_table: list[list[str]] = []
    table_columns: list[str] = []

    def flush_bullets() -> None:
        nonlocal current_title, current_bullets, paragraphs, pending_table, table_columns
        if pending_table and table_columns:
            slides.append({"type": "table", "title": current_title or "", "columns": table_columns, "rows": pending_table})
        if current_bullets:
            slides.append({"type": "bullets", "title": current_title or deck_title or "Slide", "bullets": current_bullets})
        elif paragraphs and current_title:
            joined = " ".join(paragraphs).strip()
            if joined:
                slides.append({"type": "bullets", "title": current_title, "bullets": [joined]})
        current_title = None
        current_bullets = []
        paragraphs = []
        pending_table = []
        table_columns = []

    def clean_inline(text: str) -> str:
        text = re.sub(r"\*\*(.+?)\*\*", r"\1", text or "")
        text = re.sub(r"`([^`]+)`", r"\1", text)
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
        return text.strip()

    for raw_line in lines:
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if re.fullmatch(r"(?:-{3,}|\*{3,}|_{3,})", stripped):
            continue
        heading = re.match(r"^(#{1,4})\s+(.+?)\s*$", stripped)
        if heading:
            level = len(heading.group(1))
            heading_text = clean_inline(heading.group(2).strip())
            if level == 1 and not slides:
                if not deck_title:
                    deck_title = heading_text
                continue
            flush_bullets()
            current_title = heading_text
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", cell or "") for cell in cells):
                continue
            if not table_columns:
                table_columns = cells
            else:
                pending_table.append(cells)
            continue
        bullet = re.match(r"^[-*•]\s+(.+)$", stripped)
        if bullet:
            current_bullets.append(clean_inline(bullet.group(1)))
            continue
        numbered = re.match(r"^\d+[.)]\s+(.+)$", stripped)
        if numbered:
            current_bullets.append(clean_inline(numbered.group(1)))
            continue
        paragraphs.append(clean_inline(stripped))
    flush_bullets()
    if not slides:
        slides.append({"type": "bullets", "title": deck_title or "Slide", "bullets": [text[:500]]})
    spec = {
        "title": deck_title or title or "Presentation",
        "subtitle": "",
        "author": author,
        "language": language,
        "theme": theme,
        "aspect": "16:9",
        "slides": slides,
    }
    return normalize_spec(spec)[0]
