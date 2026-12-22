import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "integrations" / "horizon-print" / "render_print.py"

spec = importlib.util.spec_from_file_location("render_print", MODULE_PATH)
render_print = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(render_print)


def test_strip_references_removes_links_and_links_block():
    source = """# Дайджест

Новость дня [1](https://example.com/news). Подробности: https://example.org/story

<details>
<summary>Ссылки</summary>
1. [Источник](https://example.com/news)
</details>

## Ссылки

- [Ещё один источник](https://example.invalid/feed)

## Экономика

Оставить этот текст.
"""
    cleaned = render_print.strip_references(source)

    assert "Новость дня" in cleaned
    assert "Оставить этот текст." in cleaned
    assert "http" not in cleaned.lower()
    assert "Ссылки" not in cleaned
    assert "details" not in cleaned.lower()
    assert "[1]" not in cleaned


def test_strip_references_removes_html_anchor_targets():
    source = 'Текст <a href="https://example.com">ссылка</a> и <https://example.org>.'
    cleaned = render_print.strip_references(source)
    assert "ссылка" in cleaned
    assert "http" not in cleaned.lower()
