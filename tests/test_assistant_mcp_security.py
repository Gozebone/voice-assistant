import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "services" / "assistant-mcp"))

from assistant_mcp import config, server  # noqa: E402


def test_validate_config_requires_credentials():
    base = {
        "CALENDAR_MCP_API_KEY": "real-secret",
        "HA_TOKEN": "ha-token",
        "CALDAV_URL": "https://caldav.example",
        "CALDAV_USERNAME": "user",
        "CALDAV_PASSWORD": "password",
    }
    config.validate_config(base)

    with pytest.raises(config.ConfigError):
        config.validate_config({**base, "CALENDAR_MCP_API_KEY": ""})
    with pytest.raises(config.ConfigError):
        config.validate_config({**base, "CALENDAR_MCP_API_KEY": "change-me"})
    with pytest.raises(config.ConfigError):
        config.validate_config({**base, "HA_TOKEN": ""})


def test_json_object_env_rejects_invalid_mapping(monkeypatch):
    monkeypatch.setenv("TEST_MAP", "[]")
    with pytest.raises(ValueError):
        config._json_object_env("TEST_MAP", "{}")


def test_mcp_auth_fails_closed(monkeypatch):
    client = TestClient(server.app)
    assert client.get("/health").status_code == 200

    monkeypatch.setattr(server, "API_KEY", "")
    response = client.get("/mcp")
    assert response.status_code == 503

    monkeypatch.setattr(server, "API_KEY", "test-secret")
    response = client.get("/mcp")
    assert response.status_code == 401

    response = client.get("/mcp", headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401


def test_jellyfin_endpoints_fail_closed(monkeypatch):
    client = TestClient(server.app)
    monkeypatch.setattr(server, "API_KEY", "")
    monkeypatch.setattr(server, "JELLYFIN_WEBHOOK_SECRET", "")
    assert client.post("/jellyfin/sync").status_code == 503
    assert client.post("/jellyfin/item-added").status_code == 503

    monkeypatch.setattr(server, "API_KEY", "test-secret")
    monkeypatch.setattr(server, "JELLYFIN_WEBHOOK_SECRET", "hook-secret")
    assert client.post("/jellyfin/sync").status_code == 401
    assert client.post("/jellyfin/item-added").status_code == 401
