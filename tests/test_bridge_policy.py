import asyncio
import json

import pytest

from app import config as bridge_config, engine, main


def test_personal_request_detection():
    assert engine.is_personal_request("покажи мой календарь")
    assert engine.is_personal_request("добавь в список покупок")
    assert engine.is_personal_request("включи мой плейлист")
    assert engine.is_personal_request("поставь лайк")
    assert not engine.is_personal_request("какая погода")
    assert not engine.is_personal_request("поставь таймер на 5 минут")


def test_guest_cannot_call_personal_tools(monkeypatch):
    previous = engine.get_current_user()
    engine.set_current_user("unknown")

    async def fake_mcp(server, tool, arguments):
        raise AssertionError("guest must not reach MCP")

    monkeypatch.setattr(engine, "mcp_call", fake_mcp)
    try:
        for name in (
            "assistant_calendar_events",
            "assistant_todo_list",
            "assistant_reminder_list",
            "calendar_events",
            "todo_list",
            "reminder_list",
        ):
            call = {"function": {"name": name, "arguments": "{}"}}
            result = json.loads(asyncio.run(engine.execute_tool_call(call)))
            assert result["status"] == "forbidden", name
    finally:
        engine.set_current_user(previous)


def test_authenticated_user_is_injected_only_into_personal_tools(monkeypatch):
    previous = engine.get_current_user()
    engine.set_current_user("user1")
    calls = []

    async def fake_mcp(server, tool, arguments):
        calls.append((server, tool, arguments))
        return json.dumps({"status": "ok", "message": "ok"})

    monkeypatch.setattr(engine, "mcp_call", fake_mcp)
    monkeypatch.setitem(
        engine.MCP_SERVERS,
        "assistant",
        ("http://assistant-mcp:8600/mcp", "test-key"),
    )
    try:
        for name, tool in (
            ("assistant_calendar_events", "calendar_events"),
            ("assistant_todo_list", "todo_list"),
            ("assistant_reminder_list", "reminder_list"),
        ):
            call = {"function": {"name": name, "arguments": "{}"}}
            asyncio.run(engine.execute_tool_call(call))
            assert calls[-1] == ("assistant", tool, {"user": "user1"})

        call = {"function": {"name": "assistant_music_play", "arguments": '{"query": "test"}'}}
        asyncio.run(engine.execute_tool_call(call))
        assert calls[-1] == ("assistant", "music_play", {"query": "test"})
    finally:
        engine.set_current_user(previous)


def test_missing_configured_users_file_fails_closed(monkeypatch):
    monkeypatch.delenv("USERS_JSON", raising=False)
    monkeypatch.setenv("USERS_FILE", "/does/not/exist/users.json")
    with pytest.raises(ValueError, match="USERS_FILE does not exist"):
        bridge_config._load_users()


def test_bridge_auth_fails_closed(monkeypatch):
    from fastapi.testclient import TestClient

    client = TestClient(main.app)
    for key in ("", "change-me"):
        monkeypatch.setattr(engine, "BRIDGE_KEY", key)
        response = client.get("/admin/api/rules")
        assert response.status_code == 503

    monkeypatch.setattr(engine, "BRIDGE_KEY", "test-key")
    assert client.get("/admin/api/rules").status_code == 401
    response = client.get(
        "/admin/api/rules",
        headers={"Authorization": "Bearer wrong"},
    )
    assert response.status_code == 401
    response = client.get(
        "/admin/api/rules",
        headers={"Authorization": "Bearer test-key"},
    )
    assert response.status_code == 200


def test_user_context_is_isolated_between_async_tasks():
    async def worker(user_id):
        engine.set_current_user(user_id)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return engine.get_current_user()

    async def run():
        return await asyncio.gather(worker("user1"), worker("user2"))

    assert asyncio.run(run()) == ["user1", "user2"]


def test_last_reply_is_kept_per_user():
    async def check():
        engine.set_current_user("user1")
        engine.set_last_reply("one")
        engine.set_current_user("user2")
        engine.set_last_reply("two")
        user2_reply = engine.get_last_reply()
        engine.set_current_user("user1")
        return engine.get_last_reply(), user2_reply

    assert asyncio.run(check()) == ("one", "two")
