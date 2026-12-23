import asyncio
import json

from fastapi.testclient import TestClient

from app import engine, main


def rule_by_id(rule_id):
    return next(rule for rule in engine.INTENT_RULES if rule["id"] == rule_id)


def test_parser_combinator_custom_rule():
    rule = {
        "id": "custom_parser_test",
        "enabled": True,
        "priority": 1,
        "match": {"type": "any", "values": ["тест"]},
        "entry": "apply",
        "params": {},
        "examples": [],
        "visual": [],
        "nodes": [
            {"id": "apply", "type": "parser_apply", "field": "word", "parser_entry": "seq", "required": True},
            {"id": "seq", "type": "parser_sequence"},
            {"id": "lit", "type": "parser_literal", "value": "тест "},
            {"id": "cap", "type": "parser_capture", "field": "word"},
            {"id": "re", "type": "parser_regex", "pattern": "[а-я]+", "group": "0"},
            {"id": "reply", "type": "reply", "message": {"field": "word"}},
        ],
        "edges": [
            {"from": "apply", "to": "reply"},
            {"from": "seq", "to": "lit", "port": "item:0"},
            {"from": "seq", "to": "cap", "port": "item:1"},
            {"from": "cap", "to": "re", "port": "item:0"},
        ],
    }
    normalized = engine.normalize_intent_rules({"rules": [rule]})
    content = asyncio.run(engine.execute_intent_rule(normalized[0], "тест привет"))
    assert content == "привет"
    preview = engine.preview_rule_execution(normalized[0], "тест привет")
    assert preview["fields"]["word"] == "привет"
    assert preview["would_execute"] is True


def test_parser_library_duration_and_router():
    timer = rule_by_id("timer")
    fields = engine.preview_graph_fields(timer, "поставь таймер на полтора часа")
    assert fields["duration"] == 5400
    assert fields["operation"] == "start"

    preview = engine.preview_rule_execution(timer, "поставь таймер на полтора часа")
    assert preview["final"]["tool"] == "timer_start"
    assert preview["final"]["args"] == {"hours": 1, "minutes": 30, "seconds": 0}


def test_default_rules_execute_with_mock_mcp(monkeypatch):
    calls = []

    async def fake_mcp(server, tool, arguments):
        calls.append((tool, arguments))
        if tool == "web_news":
            return json.dumps({"status": "ok", "spoken": "news"})
        return json.dumps({"status": "ok", "message": "ok"})

    monkeypatch.setattr(engine, "mcp_call", fake_mcp)

    content = asyncio.run(
        engine.execute_intent_rule(rule_by_id("timer"), "поставь таймер на полтора часа")
    )
    assert content == "ok"
    assert calls[-1] == ("timer_start", {"hours": 1, "minutes": 30, "seconds": 0})

    content = asyncio.run(engine.execute_intent_rule(rule_by_id("weather"), "какая погода"))
    assert content == "ok"
    assert calls[-1][0] == "weather_now"

    content = asyncio.run(engine.execute_intent_rule(rule_by_id("news"), "какие новости"))
    assert content == "news"
    assert calls[-1][0] == "web_news"


def test_admin_dry_run_has_no_side_effects():
    client = TestClient(main.app)
    assert client.get("/health").status_code == 200
    assert client.get("/admin").status_code == 200
    assert client.get("/admin/cytoscape.min.js").status_code == 200
    headers = {"Authorization": f"Bearer {engine.BRIDGE_KEY}"}
    response = client.post(
        "/admin/api/test",
        headers=headers,
        json={"text": "поставь таймер на 2 минуты"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["matched"] == "timer"
    assert payload["preview"]["final"]["tool"] == "timer_start"
    assert payload["preview"]["final"]["args"]["minutes"] == 2


def test_timer_and_alarm_voice_phrases():
    timer = rule_by_id("timer")
    preview = engine.preview_rule_execution(timer, "Поставь таймер на минуту.")
    assert preview["fields"]["duration"] == 60
    assert preview["fields"]["name"] == ""
    assert preview["final"]["tool"] == "timer_start"
    assert preview["final"]["args"] == {
        "hours": 0,
        "minutes": 1,
        "seconds": 0,
    }

    alarm = rule_by_id("alarm_set")
    preview = engine.preview_rule_execution(
        alarm, "Поставь будильник на семь утра. Пожалуйста."
    )
    assert preview["fields"]["time"] == "семь утра"
    assert preview["fields"]["operation"] == "set"
    assert preview["final"]["tool"] == "alarm_set"
    assert preview["final"]["args"]["time"] == "семь утра"


def test_music_query_does_not_steal_timer_or_alarm():
    music = rule_by_id("music_query")
    assert not engine.intent_rule_matches(
        music, engine.normalize_intent_text("поставь таймер на минуту")
    )
    assert not engine.intent_rule_matches(
        music, engine.normalize_intent_text("поставь будильник на семь утра")
    )
    assert engine.intent_rule_matches(
        music, engine.normalize_intent_text("включи династию")
    )
