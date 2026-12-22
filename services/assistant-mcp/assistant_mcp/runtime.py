"""Shared FastMCP instance used by all tool modules."""

from mcp.server.fastmcp import FastMCP

from .config import PORT

mcp = FastMCP(
    "assistant",
    instructions=(
        "Единый семейный календарь, таймеры, музыка и веб-поиск. "
        "Создавай, изменяй и удаляй события; даты и время передавай в ISO 8601 "
        "с местным часовым поясом. Для изменения или удаления события используй "
        "uid, если он известен, иначе title и date. Для таймеров используй "
        "timer_start, timer_status и timer_cancel. Для музыки — music_play, "
        "music_search и управление. Для свежих фактов, погоды, новостей или "
        "вопросов, в которых не уверен, используй web_search."
    ),
    host="0.0.0.0",
    port=PORT,
    stateless_http=True,
)
