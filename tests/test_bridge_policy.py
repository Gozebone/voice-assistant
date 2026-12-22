import asyncio
import json

from app import engine


def test_personal_request_detection():
    assert engine.is_personal_request("покажи мой календарь")
    assert engine.is_personal_request("добавь в список покупок")
    assert engine.is_personal_request("включи мой плейлист")
    assert engine.is_personal_request("поставь лайк")
    assert not engine.is_personal_request("какая погода")
    assert not engine.is_personal_request("поставь таймер на 5 минут")


def test_guest_cannot_call_personal_tools(monkeypatch):
    previous = engine.CURRENT_USER
    engine.CURRENT_USER = "unknown"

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
        engine.CURRENT_USER = previous


def test_authenticated_user_is_injected_only_into_personal_tools(monkeypatch):
    previous = engine.CURRENT_USER
    engine.CURRENT_USER = "user1"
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
        engine.CURRENT_USER = previous
