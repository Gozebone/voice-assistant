"""Typst validation and PDF/PNG compilation."""

import asyncio
import os
import re
import subprocess
from pathlib import Path

from .config import PACKAGE_PATH, TOUYING_VERSION, TYPST_BIN, TYPST_TIMEOUT

MAX_SOURCE_CHARS = 200_000
PACKAGE_IMPORT_RE = re.compile(r"@(?:preview|local)/[A-Za-z0-9_-]+(?::[0-9A-Za-z._-]+)?", re.IGNORECASE)
ALLOWED_PACKAGES = {f"@preview/touying:{TOUYING_VERSION}".lower()}


class RenderError(RuntimeError):
    """Typst compilation failed."""


def validate_typst_source(source: str) -> str:
    if not isinstance(source, str):
        raise ValueError("typst_source must be a string")
    source = source.strip()
    if not source:
        raise ValueError("typst_source is required")
    if len(source) > MAX_SOURCE_CHARS:
        raise ValueError(f"typst_source exceeds {MAX_SOURCE_CHARS} characters")
    if "\x00" in source:
        raise ValueError("typst_source contains NUL bytes")
    imports = {match.group(0).lower() for match in PACKAGE_IMPORT_RE.finditer(source)}
    forbidden = sorted(imports - ALLOWED_PACKAGES)
    if forbidden:
        raise ValueError(
            "unsupported Typst package import(s): "
            + ", ".join(forbidden)
            + f"; only @preview/touying:{TOUYING_VERSION} is vendored"
        )
    if not PACKAGE_PATH.is_dir():
        raise ValueError(f"Typst package directory not found: {PACKAGE_PATH}")
    return source + "\n"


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
        raise RenderError(message[:4000] or f"Typst exited with code {process.returncode}")


def write_deck_source(deck_dir: Path, source: str) -> Path:
    deck_dir.mkdir(parents=True, exist_ok=True)
    (deck_dir / "out").mkdir(parents=True, exist_ok=True)
    (deck_dir / "assets").mkdir(parents=True, exist_ok=True)
    validated = validate_typst_source(source)
    source_path = deck_dir / "deck.typ"
    source_path.write_text(validated, encoding="utf-8")
    return source_path


async def compile_deck(deck_dir: Path, source: str) -> dict:
    write_deck_source(deck_dir, source)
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
        str(PACKAGE_PATH),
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
