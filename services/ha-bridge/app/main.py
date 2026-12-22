"""FastAPI app for the visual voice-assistant bridge."""

import json
import os
import re
import time
import uuid

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    StreamingResponse,
)

from . import engine
from .config import (
    ALIAS_MODEL,
    ALLOWED_USERS,
    FORCE_MODEL,
    HA_TOKEN,
    HA_URL,
    INTENTS_FILE,
    PARSERS_FILE,
    DEBUG_USER_TEXT,
    SPEAKER_ENTITY,
    TOOL_IDS,
    TOOL_MODE,
)
from .engine import (
    EXTRACTOR_SCHEMAS,
    LOCAL_ACTION_HANDLERS,
    NODE_TYPES,
    SELECTORS,
    TRANSFORMS,
    clean_voice_text,
    is_personal_request,
    load_intent_rules,
    local_reply,
    match_intent_rule,
    mcp_call,
    native_answer,
    normalize_intent_rules,
    normalize_intent_text,
    owui_chat,
    owui_models,
    parse_speaker_admin_command,
    parse_speaker_enroll_command,
    preview_graph_fields,
    preview_rule_execution,
    require_bridge_auth,
    resolve_intent_rules,
    save_intent_rules,
    save_parser_programs,
    voice_system,
)

app = FastAPI(title="Voice Assistant Bridge")


@app.get("/health")
async def health():
    return {"ok": True, "tool_ids": TOOL_IDS}


@app.get("/admin/cytoscape.min.js")
async def admin_cytoscape():
    return FileResponse(
        engine.CYTOSCAPE_JS_PATH,
        media_type="application/javascript",
    )


@app.get("/admin", response_class=HTMLResponse)
async def admin_page():
    try:
        with open(engine.ADMIN_HTML_PATH, encoding="utf-8") as handle:
            return HTMLResponse(handle.read())
    except OSError:
        return HTMLResponse("<h1>admin.html not found</h1>", status_code=500)


@app.get("/admin/api/rules")
async def admin_get_rules(request: Request):
    require_bridge_auth(request)
    return JSONResponse(
        {
            "version": 1,
            "rules": engine.INTENT_RULES,
            "extractors": EXTRACTOR_SCHEMAS,
            "transforms": sorted(TRANSFORMS),
            "selectors": sorted(SELECTORS),
            "node_types": list(NODE_TYPES),
            "local_handlers": sorted(LOCAL_ACTION_HANDLERS),
            "parser_programs": engine.PARSER_PROGRAMS,
            "parser_programs_error": engine.PARSER_PROGRAMS_ERROR,
            "parsers_file": PARSERS_FILE,
            "parsers_defaults": not os.path.exists(PARSERS_FILE),
            "file": INTENTS_FILE,
            "error": engine.INTENT_RULES_ERROR,
            "defaults": not os.path.exists(INTENTS_FILE),
        }
    )


@app.put("/admin/api/rules")
async def admin_put_rules(request: Request):
    require_bridge_auth(request)
    payload = await request.json()
    try:
        rules = save_intent_rules(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"save failed: {exc}")
    return JSONResponse(
        {
            "ok": True,
            "rules": rules,
            "file": INTENTS_FILE,
            "error": engine.INTENT_RULES_ERROR,
        }
    )


@app.get("/admin/api/parsers")
async def admin_get_parsers(request: Request):
    require_bridge_auth(request)
    return JSONResponse(
        {
            "version": 1,
            "parsers": engine.PARSER_PROGRAMS,
            "file": PARSERS_FILE,
            "error": engine.PARSER_PROGRAMS_ERROR,
            "defaults": not os.path.exists(PARSERS_FILE),
        }
    )


@app.put("/admin/api/parsers")
async def admin_put_parsers(request: Request):
    require_bridge_auth(request)
    payload = await request.json()
    try:
        programs = save_parser_programs(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"save failed: {exc}")
    return JSONResponse(
        {
            "ok": True,
            "parsers": programs,
            "file": PARSERS_FILE,
            "error": engine.PARSER_PROGRAMS_ERROR,
        }
    )


@app.post("/admin/api/reload")
async def admin_reload(request: Request):
    require_bridge_auth(request)
    rules = load_intent_rules()
    return JSONResponse(
        {
            "ok": True,
            "rules": rules,
            "extractors": EXTRACTOR_SCHEMAS,
            "transforms": sorted(TRANSFORMS),
            "selectors": sorted(SELECTORS),
            "node_types": list(NODE_TYPES),
            "local_handlers": sorted(LOCAL_ACTION_HANDLERS),
            "parser_programs": engine.PARSER_PROGRAMS,
            "parser_programs_error": engine.PARSER_PROGRAMS_ERROR,
            "error": engine.INTENT_RULES_ERROR,
        }
    )


@app.post("/admin/api/test")
async def admin_test(request: Request):
    require_bridge_auth(request)
    payload = await request.json()
    text = str(payload.get("text", ""))
    candidate = payload.get("rules")
    if candidate is not None:
        try:
            rules = normalize_intent_rules({"rules": candidate})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    else:
        rules = engine.INTENT_RULES
    rule = match_intent_rule(text, rules)
    response = {
        "normalized": normalize_intent_text(text),
        "matched": rule.get("id") if rule else None,
        "entry": rule.get("entry") if rule else None,
        "would_llm": rule is None,
    }
    if rule:
        response["params"] = rule.get("params") or {}
        response["fields"] = preview_graph_fields(rule, text)
        response["nodes"] = [
            {"id": node.get("id"), "type": node.get("type")}
            for node in rule.get("nodes") or []
        ]
        response["preview"] = preview_rule_execution(rule, text)
    return JSONResponse(response)


@app.get("/v1/models")
async def models(request: Request):
    require_bridge_auth(request)
    async with httpx.AsyncClient() as client:
        try:
            data = await owui_models(client)
        except Exception:
            data = []
    if not data:
        return {
            "object": "list",
            "data": [
                {
                    "id": ALIAS_MODEL,
                    "object": "model",
                    "created": 0,
                    "owned_by": "openwebui",
                }
            ],
        }
    return {"object": "list", "data": data}


@app.post("/v1/chat/completions")
async def chat(request: Request):
    require_bridge_auth(request)
    body = await request.json()
    messages = body.get("messages") or []
    if not messages:
        raise HTTPException(status_code=400, detail="messages is required")

    original_user_text = next(
        (
            m.get("content")
            for m in reversed(messages)
            if m.get("role") == "user" and isinstance(m.get("content"), str)
        ),
        "",
    )
    user_text = next(
        (
            m.get("content")
            for m in reversed(messages)
            if m.get("role") == "user" and isinstance(m.get("content"), str)
        ),
        "",
    )
    if DEBUG_USER_TEXT:
        print("user", repr(original_user_text), flush=True)

    marker = re.match(
        r"^\s*\[\[(user|enroll):([a-z0-9_]+)(?::(\d+))?\]\]\s*",
        user_text or "",
        re.IGNORECASE,
    )
    marker_kind = ""
    marker_user = "unknown"
    marker_remaining = 0
    if marker:
        marker_kind = marker.group(1).lower()
        marker_user = marker.group(2).lower()
        marker_remaining = int(marker.group(3) or 0)
        user_text = (user_text or "")[marker.end():].strip()
        for message in messages:
            if message.get("role") == "user" and isinstance(message.get("content"), str):
                message["content"] = re.sub(
                    r"^\s*\[\[(user|enroll):[a-z0-9_]+(?::\d+)?\]\]\s*",
                    "",
                    message["content"],
                    count=1,
                    flags=re.IGNORECASE,
                )
        print(
            f"speaker marker kind={marker_kind} user={marker_user} "
            f"remaining={marker_remaining}",
            flush=True,
        )
    if marker_kind == "user" and marker_user in ALLOWED_USERS:
        engine.set_current_user(marker_user)
    else:
        engine.set_current_user("unknown")

    if marker_kind == "enroll":
        if marker_remaining > 0:
            content = f"Образец записан. Осталось {marker_remaining}."
        else:
            content = f"Голос {marker_user} записан."
        data, chunks = local_reply(content, "local-enroll")
        if body.get("stream"):
            return StreamingResponse(chunks(), media_type="text/event-stream")
        return JSONResponse(content=data)

    enroll_user = parse_speaker_enroll_command(user_text)
    if enroll_user:
        if enroll_user == "missing":
            content = "Кого запомнить: " + ", ".join(sorted(ALLOWED_USERS)) + "?"
        else:
            try:
                parsed = json.loads(
                    await mcp_call(
                        "assistant",
                        "speaker_enroll_start",
                        {"user": enroll_user, "count": 3},
                    )
                )
                content = parsed.get("message") or ""
            except Exception as exc:
                print("local enroll error", exc, flush=True)
                content = ""
        if content:
            data, chunks = local_reply(content, "local-enroll")
            if body.get("stream"):
                return StreamingResponse(chunks(), media_type="text/event-stream")
            return JSONResponse(content=data)

    speaker_admin = parse_speaker_admin_command(user_text)
    if speaker_admin:
        try:
            tool = "speaker_enroll_cancel" if speaker_admin == "cancel" else "speaker_profiles"
            parsed = json.loads(await mcp_call("assistant", tool, {}))
            if speaker_admin == "profiles":
                users = parsed.get("users") or {}
                content = (
                    "Записаны: " + ", ".join(f"{u} ({n})" for u, n in users.items())
                    if users
                    else "Голоса ещё не записаны."
                )
            else:
                content = parsed.get("message") or "Запись голоса отменена."
        except Exception as exc:
            print("local speaker admin error", exc, flush=True)
            content = ""
        if content:
            data, chunks = local_reply(content, "local-enroll")
            if body.get("stream"):
                return StreamingResponse(chunks(), media_type="text/event-stream")
            return JSONResponse(content=data)

    if engine.get_current_user() == "unknown" and is_personal_request(user_text):
        data, chunks = local_reply(
            "Не могу определить пользователя. Личные календари и списки недоступны.",
            "local-personal",
        )
        if body.get("stream"):
            return StreamingResponse(chunks(), media_type="text/event-stream")
        return JSONResponse(content=data)

    if HA_TOKEN:
        try:
            async with httpx.AsyncClient() as client:
                await client.post(
                    f"{HA_URL}/api/services/media_player/volume_mute",
                    headers={
                        "Authorization": f"Bearer {HA_TOKEN}",
                        "Content-Type": "application/json",
                    },
                    json={"entity_id": SPEAKER_ENTITY, "is_volume_muted": False},
                    timeout=10,
                )
        except httpx.HTTPError:
            pass

    local_rule, content = await resolve_intent_rules(user_text)
    if local_rule and content:
        rule_id = local_rule.get("id")
        print("local rule", rule_id, flush=True)
        data, chunks = local_reply(content, f"local-{rule_id}")
        if body.get("stream"):
            return StreamingResponse(chunks(), media_type="text/event-stream")
        return JSONResponse(content=data)

    async with httpx.AsyncClient() as client:
        try:
            models_list = await owui_models(client)
        except Exception:
            models_list = []
        model = FORCE_MODEL or body.get("model")
        if not model or model == ALIAS_MODEL:
            model = models_list[0]["id"] if models_list else None
        print("model", model, flush=True)
        if not model:
            raise HTTPException(
                status_code=503,
                detail="No model configured in Open WebUI yet. Add a model in Open WebUI first.",
            )

        user_messages = [m for m in messages if m.get("role") != "system"]
        voice_messages = [{"role": "system", "content": voice_system()}] + user_messages
        try:
            if TOOL_MODE == "legacy":
                data = await owui_chat(client, model, voice_messages, "legacy")
            else:
                data = await native_answer(client, model, voice_messages)
        except HTTPException:
            raise
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"Open WebUI error: {e}")

    if not body.get("stream"):
        try:
            content = clean_voice_text(
                data["choices"][0]["message"].get("content", "")
            )
            data["choices"][0]["message"]["content"] = content
            engine.set_last_reply(content)
        except (KeyError, IndexError, TypeError):
            pass
        return JSONResponse(content=data)

    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    content = clean_voice_text(message.get("content") or "")
    engine.set_last_reply(content)
    cid = data.get("id") or str(uuid.uuid4())
    created = data.get("created") or int(time.time())
    model_name = data.get("model") or model

    def chunk(delta, finish=None):
        return {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model_name,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }

    async def event_stream():
        yield "data: " + json.dumps(chunk({"role": "assistant", "content": ""})) + "\n\n"
        yield "data: " + json.dumps(chunk({"content": content})) + "\n\n"
        yield "data: " + json.dumps(chunk({}, "stop")) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")
