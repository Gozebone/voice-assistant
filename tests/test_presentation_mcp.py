import asyncio
import base64
import shutil
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "services" / "presentation-mcp"))

from presentation_mcp import config, manager, mcp_app, renderer, runtime, server, tools  # noqa: E402

TYPST_VERSION = renderer.typst_version()
HAS_TYPST_015 = bool(shutil.which(config.TYPST_BIN)) and "0.15" in TYPST_VERSION


def test_source_validation_and_touying_packages():
    source = renderer.validate_typst_source(
        '#import "@preview/touying:0.8.1": *\n#import themes.simple: *\n= Slide'
    )
    assert "@preview/touying:0.8.1" in source

    with pytest.raises(ValueError):
        renderer.validate_typst_source("")
    with pytest.raises(ValueError):
        renderer.validate_typst_source('#import "@preview/cetz:0.5.3": *')
    with pytest.raises(ValueError):
        renderer.validate_typst_source('#import "@local/foo:1.0.0": *')


def test_touying_help_examples_for_all_themes():
    for theme in ("simple", "metropolis", "dewdrop", "university", "aqua", "stargazer"):
        help_data = tools.build_help(theme)
        assert help_data["selected_theme"] == theme
        assert "touying:0.8.1" in help_data["starter_example"]
        assert f"themes.{theme}" in help_data["starter_example"]
    with pytest.raises(ValueError):
        tools.build_help("unknown")


def test_asset_decoding_and_validation():
    decoded = manager._decode_assets({"test.svg": base64.b64encode(b"<svg/>").decode()})
    assert decoded["test.svg"] == b"<svg/>"
    with pytest.raises(ValueError):
        manager._decode_assets({"../evil.png": "AAAA"})
    with pytest.raises(ValueError):
        manager._decode_assets({"evil.txt": "AAAA"})


def test_config_validation():
    with pytest.raises(config.ConfigError):
        config.validate_config({})
    with pytest.raises(config.ConfigError):
        config.validate_config({"PRESENTATION_MCP_API_KEY": "change-me"})
    if HAS_TYPST_015:
        config.validate_config({"PRESENTATION_MCP_API_KEY": "secret-key"})


def test_mcp_app_resource_metadata_and_tools(monkeypatch):
    monkeypatch.setattr(mcp_app, "PUBLIC_BASE_URL", "https://presentation.example.com")
    meta = mcp_app.app_meta()
    assert meta["ui"]["resourceUri"] == mcp_app.APP_URI
    assert meta["ui"]["csp"]["resourceDomains"] == ["https://presentation.example.com"]
    assert meta["ui"]["csp"]["connectDomains"] == ["https://presentation.example.com"]
    assert mcp_app.tool_meta()["ui"]["resourceUri"] == mcp_app.APP_URI

    async def inspect():
        tools_list = {tool.name: tool for tool in await runtime.mcp.list_tools()}
        for name in (
            "create_presentation",
            "get_presentation",
            "get_presentation_preview",
            "compile_presentation",
        ):
            assert tools_list[name].meta["ui"]["resourceUri"] == mcp_app.APP_URI
        assert tools_list["export_presentation"].meta is None

        resources = await runtime.mcp.list_resources()
        resource = next(r for r in resources if str(r.uri) == mcp_app.APP_URI)
        assert resource.mimeType == "text/html;profile=mcp-app"
        assert resource.meta["ui"]["csp"]["resourceDomains"]

        contents = list(await runtime.mcp.read_resource(mcp_app.APP_URI))
        assert len(contents) == 1
        content = contents[0]
        assert content.mime_type == "text/html;profile=mcp-app"
        assert content.meta["ui"]["csp"]["resourceDomains"]
        html = content.content
        assert "__MCP_APP_CTOR__" not in html
        assert "/*__MCP_APP_SDK__*/" not in html
        assert "app.ontoolresult" in html
        assert "const app = new " in html
        assert html.rstrip().endswith("</html>")

    asyncio.run(inspect())


def test_mcp_app_requires_known_public_origin(monkeypatch):
    monkeypatch.setattr(mcp_app, "PUBLIC_BASE_URL", "not-a-url")
    assert "csp" not in mcp_app.app_meta()["ui"]


@pytest.mark.skipif(not HAS_TYPST_015, reason="Typst 0.15+ is required for Touying tests")
def test_touying_theme_starters_compile(tmp_path):
    for theme in ("simple", "metropolis", "dewdrop", "university", "aqua", "stargazer"):
        deck_dir = tmp_path / theme
        source = tools.build_help(theme)["starter_example"]
        render = asyncio.run(renderer.compile_deck(deck_dir, source))
        assert render["page_count"] >= 2
        assert (deck_dir / "out" / "deck.pdf").read_bytes().startswith(b"%PDF")


@pytest.mark.skipif(not HAS_TYPST_015, reason="Typst 0.15+ is required for compile tests")
def test_create_deck_and_preview_api(tmp_path, monkeypatch):
    monkeypatch.setattr(manager, "DECKS_DIR", tmp_path / "decks")
    monkeypatch.setattr(manager, "PUBLIC_BASE_URL", "http://localhost:8602")
    monkeypatch.setattr(server, "API_KEY", "test-secret")
    client = TestClient(server.app)

    assert client.get("/health").status_code == 200
    assert client.get("/api/decks").status_code == 401

    headers = {"Authorization": "Bearer test-secret"}
    help_response = client.get("/api/help?theme=metropolis", headers=headers)
    assert help_response.status_code == 200
    assert help_response.json()["themes"] == list(config.TOUYING_THEMES)

    source = tools.build_help("simple")["starter_example"]
    response = client.post(
        "/api/decks",
        headers=headers,
        json={"typst_source": source, "title": "Touying demo"},
    )
    assert response.status_code == 201, response.text
    summary = response.json()
    assert summary["status"] == "ok"
    assert summary["page_count"] >= 2
    deck_id = summary["deck_id"]
    assert summary["preview_url"].startswith("http://localhost:8602/preview/")

    preview_path = summary["preview_url"].replace("http://localhost:8602", "")
    assert client.get(preview_path).status_code == 200
    meta = client.get(preview_path + "/meta").json()
    assert meta["title"] == "Touying demo"
    assert len(meta["slides"]) == summary["page_count"]
    slide_path = meta["slides"][0].replace("http://localhost:8602", "")
    assert client.get(slide_path).status_code == 200
    pdf_path = summary["pdf_url"].replace("http://localhost:8602", "")
    pdf = client.get(pdf_path)
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF")

    assert client.get(f"/preview/{deck_id}/wrong/meta").status_code == 404
    assert client.get(f"/api/decks/{deck_id}/pdf").status_code == 401
    assert client.get(f"/api/decks/{deck_id}/pdf", headers=headers).status_code == 200
    assert client.get(f"/api/decks/{deck_id}/source", headers=headers).status_code == 200

    response = client.post(
        "/api/decks",
        headers=headers,
        json={"typst_source": '#import "@preview/cetz:0.5.3": *\n= Nope'},
    )
    assert response.status_code == 400

    assert client.delete(f"/api/decks/{deck_id}", headers=headers).status_code == 200
    assert client.get(f"/api/decks/{deck_id}", headers=headers).status_code == 404


@pytest.mark.skipif(not HAS_TYPST_015, reason="Typst 0.15+ is required for compile tests")
def test_image_asset_compile(tmp_path, monkeypatch):
    monkeypatch.setattr(manager, "DECKS_DIR", tmp_path / "decks")
    monkeypatch.setattr(manager, "PUBLIC_BASE_URL", "http://localhost:8602")
    source = """#set page(width: 25.4cm, height: 14.2875cm, margin: 1.2cm)
#align(center)[#image("assets/pic.svg", width: 50%)]
"""
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="#0f766e"/></svg>'
    assets = {"pic.svg": base64.b64encode(svg.encode()).decode()}
    summary = asyncio.run(manager.create_deck(source, assets, title="Image deck"))
    assert summary["page_count"] == 1
