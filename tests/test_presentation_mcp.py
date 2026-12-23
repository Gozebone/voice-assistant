import asyncio
import base64
import shutil
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "services" / "presentation-mcp"))

from presentation_mcp import config, manager, renderer, schema, server  # noqa: E402

HAS_TYPST = bool(shutil.which(config.TYPST_BIN))


def sample_spec():
    return {
        "title": "Research deck",
        "subtitle": "Russian & English",
        "author": "Test Author",
        "language": "ru",
        "theme": "research",
        "slides": [
            {"type": "title", "title": "Привет мир", "subtitle": "Демо"},
            {"type": "section", "title": "Раздел 1", "subtitle": "Обзор"},
            {
                "type": "bullets",
                "title": "Ключевые выводы",
                "bullets": ["Первый пункт [1]", "Второй пункт", "Third bullet"],
                "notes": "Speaker notes",
            },
            {
                "type": "two_column",
                "title": "Сравнение",
                "left": {"heading": "A", "bullets": ["one", "two"]},
                "right": {"heading": "B", "text": "Some text"},
            },
            {
                "type": "table",
                "title": "Таблица",
                "columns": ["Год", "Исследование"],
                "rows": [["2024", "Paper A"], ["2025", "Paper B"]],
            },
            {
                "type": "evidence_table",
                "title": "Evidence",
                "rows": [
                    {
                        "year": 2024,
                        "title": "Paper A",
                        "study_design": "Randomized controlled trial",
                        "finding": "Improved outcome.",
                        "citation_count": 12,
                    }
                ],
            },
            {
                "type": "code",
                "title": "Код",
                "lang": "python",
                "code": 'print("hello")\nx = 1',
            },
            {
                "type": "math",
                "title": "Формула",
                "formula": "x^2 + y^2 = z^2",
                "explanation": "Теорема Пифагора",
            },
            {"type": "quote", "title": "Цитата", "text": "Текст цитаты", "source": "Источник"},
            {"type": "references", "items": ["[1] Paper A — https://example.org"]},
            {"type": "closing", "title": "Спасибо", "subtitle": "Вопросы?"},
        ],
    }


def test_schema_validation_and_outline():
    spec, warnings = schema.normalize_spec(sample_spec())
    assert spec["aspect"] == "16:9"
    assert spec["language"] == "ru"
    assert isinstance(warnings, list)

    with pytest.raises(schema.DeckValidationError):
        schema.normalize_spec({**sample_spec(), "theme": "unknown"})
    with pytest.raises(schema.DeckValidationError):
        schema.normalize_spec({**sample_spec(), "aspect": "4:3"})
    with pytest.raises(schema.DeckValidationError):
        schema.normalize_spec(
            {
                "title": "x",
                "slides": [{"type": "math", "formula": "#read(\"/etc/passwd\")"}],
            }
        )
    with pytest.raises(schema.DeckValidationError):
        schema.normalize_spec(
            {
                "title": "x",
                "slides": [{"type": "image", "asset": "../secret.png"}],
            }
        )

    outline = """# Исследование

---

## Введение
**Жирный заголовок**

- Первый пункт
- Второй пункт

## Таблица
| Год | Работа |
| --- | --- |
| 2024 | Paper A |
"""
    spec = schema.spec_from_outline(outline, theme="lecture", language="ru")
    assert spec["title"] == "Исследование"
    assert spec["theme"] == "lecture"
    assert len(spec["slides"]) == 2
    assert spec["slides"][0]["type"] == "bullets"
    assert spec["slides"][0]["bullets"] == ["Первый пункт", "Второй пункт"]
    assert spec["slides"][1]["type"] == "table"
    titled = schema.spec_from_outline(
        "# Report title\n\n---\n\n## Slide one\n- a",
        title="Chosen title",
    )
    assert titled["title"] == "Chosen title"
    assert len(titled["slides"]) == 1


def test_typst_source_escaping():
    source = renderer.build_typst_source(
        schema.normalize_spec(sample_spec())[0]
    )
    assert "#let deck =" in source
    assert "Привет мир" in source


def test_asset_decoding_and_validation(monkeypatch):
    decoded = manager._decode_assets({"test.svg": base64.b64encode(b"<svg/>").decode()})
    assert decoded["test.svg"] == b"<svg/>"
    with pytest.raises(schema.DeckValidationError):
        manager._decode_assets({"../evil.png": "AAAA"})
    with pytest.raises(schema.DeckValidationError):
        manager._decode_assets({"evil.txt": "AAAA"})


def test_config_validation():
    with pytest.raises(config.ConfigError):
        config.validate_config({})
    with pytest.raises(config.ConfigError):
        config.validate_config({"PRESENTATION_MCP_API_KEY": "change-me"})
    if HAS_TYPST:
        config.validate_config({"PRESENTATION_MCP_API_KEY": "secret-key"})


@pytest.mark.skipif(not HAS_TYPST, reason="typst binary is required for compile tests")
def test_create_deck_and_preview_api(tmp_path, monkeypatch):
    monkeypatch.setattr(manager, "DECKS_DIR", tmp_path / "decks")
    monkeypatch.setattr(manager, "PUBLIC_BASE_URL", "http://localhost:8602")
    monkeypatch.setattr(server, "API_KEY", "test-secret")
    client = TestClient(server.app)

    assert client.get("/health").status_code == 200
    assert client.get("/api/decks").status_code == 401

    headers = {"Authorization": "Bearer test-secret"}
    response = client.post(
        "/api/decks",
        headers=headers,
        json={"spec": sample_spec()},
    )
    assert response.status_code == 201, response.text
    summary = response.json()
    assert summary["status"] == "ok"
    assert summary["page_count"] >= 10
    deck_id = summary["deck_id"]
    assert summary["preview_url"].startswith("http://localhost:8602/preview/")

    # preview URL is token-based and public
    preview_url = summary["preview_url"]
    preview_path = preview_url.replace("http://localhost:8602", "")
    assert client.get(preview_path).status_code == 200
    meta = client.get(preview_path + "/meta").json()
    assert meta["title"] == "Research deck"
    assert len(meta["slides"]) == summary["page_count"]
    slide_path = meta["slides"][0].replace("http://localhost:8602", "")
    assert client.get(slide_path).status_code == 200
    pdf_path = summary["pdf_url"].replace("http://localhost:8602", "")
    pdf = client.get(pdf_path)
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF")

    # wrong token rejected
    assert client.get(f"/preview/{deck_id}/wrong/meta").status_code == 404

    # API artifact access is protected
    assert client.get(f"/api/decks/{deck_id}/pdf").status_code == 401
    assert client.get(f"/api/decks/{deck_id}/pdf", headers=headers).status_code == 200

    # outline endpoint
    outline_response = client.post(
        "/api/decks/from-outline",
        headers=headers,
        json={"markdown": "## Slide\n- one\n- two", "theme": "talk"},
    )
    assert outline_response.status_code == 201, outline_response.text
    assert outline_response.json()["theme"] == "talk"

    # delete
    assert client.delete(f"/api/decks/{deck_id}", headers=headers).status_code == 200
    assert client.get(f"/api/decks/{deck_id}", headers=headers).status_code == 404


@pytest.mark.skipif(not HAS_TYPST, reason="typst binary is required for compile tests")
def test_image_asset_compile(tmp_path, monkeypatch):
    monkeypatch.setattr(manager, "DECKS_DIR", tmp_path / "decks")
    monkeypatch.setattr(manager, "PUBLIC_BASE_URL", "http://localhost:8602")
    spec = {
        "title": "Image deck",
        "slides": [
            {"type": "image", "title": "Figure", "asset": "pic.svg", "caption": "Test"}
        ],
    }
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="#0f766e"/></svg>'
    assets = {"pic.svg": base64.b64encode(svg.encode()).decode()}
    summary = asyncio.run(manager.create_deck(spec, assets))
    assert summary["page_count"] == 1
