"""Typst rendering and PDF/PNG compilation."""

import asyncio
import os
import re
import subprocess
from pathlib import Path

from .config import TEMPLATES_DIR, TYPST_BIN, TYPST_TIMEOUT


class RenderError(RuntimeError):
    """Typst compilation failed."""


def _typst_string(value: str) -> str:
    return (
        '"'
        + str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        + '"'
    )


def _typst_value(value) -> str:
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return _typst_string(value)
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            key_str = str(key)
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_str):
                key_str = _typst_string(key_str)
            parts.append(f"{key_str}: {_typst_value(item)}")
        return "(" + ", ".join(parts) + ")"
    if isinstance(value, (list, tuple)):
        if not value:
            return "()"
        return "(" + ", ".join(_typst_value(item) for item in value) + ",)"
    return _typst_string(str(value))


def build_typst_source(spec: dict) -> str:
    template = (TEMPLATES_DIR / "base.typ").read_text(encoding="utf-8")
    return f"#let deck = {_typst_value(spec)}\n\n{template}"


def write_deck_source(deck_dir: Path, spec: dict) -> Path:
    deck_dir.mkdir(parents=True, exist_ok=True)
    (deck_dir / "out").mkdir(parents=True, exist_ok=True)
    (deck_dir / "assets").mkdir(parents=True, exist_ok=True)
    (deck_dir / "packages").mkdir(parents=True, exist_ok=True)
    source_path = deck_dir / "deck.typ"
    source_path.write_text(build_typst_source(spec), encoding="utf-8")
    return source_path


async def _run_typst(args: list[str], cwd: Path, timeout: int) -> None:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(cwd),
        "LANG": "C.UTF-8",
    }
    process = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(cwd),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError as exc:
        process.kill()
        await process.wait()
        raise RenderError(f"Typst compilation timed out after {timeout}s") from exc
    if process.returncode != 0:
        message = (stderr or b"").decode("utf-8", errors="replace").strip()
        raise RenderError(message[:3000] or f"Typst exited with code {process.returncode}")


async def compile_deck(deck_dir: Path, spec: dict) -> dict:
    write_deck_source(deck_dir, spec)
    out_dir = deck_dir / "out"
    for stale in out_dir.glob("slide-*.png"):
        stale.unlink(missing_ok=True)
    (out_dir / "deck.pdf").unlink(missing_ok=True)
    common = [
        TYPST_BIN,
        "compile",
        "--root",
        str(deck_dir),
        "--ignore-system-fonts",
        "--package-path",
        str(deck_dir / "packages"),
    ]
    await _run_typst(
        common + ["--format", "pdf", "deck.typ", "out/deck.pdf"],
        deck_dir,
        TYPST_TIMEOUT,
    )
    await _run_typst(
        common
        + ["--format", "png", "--ppi", "144", "deck.typ", "out/slide-{p}.png"],
        deck_dir,
        TYPST_TIMEOUT,
    )
    slides = []
    for path in out_dir.glob("slide-*.png"):
        match = re.fullmatch(r"slide-(\d+)\.png", path.name)
        if match:
            slides.append((int(match.group(1)), path.name))
    slides.sort()
    if not slides:
        raise RenderError("Typst produced no slide previews")
    return {
        "page_count": len(slides),
        "slide_files": [name for _, name in slides],
        "pdf_file": "deck.pdf",
        "source_file": "deck.typ",
    }


def typst_version() -> str:
    try:
        result = subprocess.run(
            [TYPST_BIN, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception:
        return "unknown"
    if result.returncode != 0:
        return "unknown"
    return (result.stdout or "").strip() or "unknown"
