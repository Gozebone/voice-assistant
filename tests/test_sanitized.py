from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = {".git", "tests", "__pycache__", ".pytest_cache"}

# Build markers from fragments so this test file does not match itself.
MARKERS = [
    "nva" + "silev",
    "mku" + "fman",
    "gzb" + "n.tech",
    "vasile" + "va-therapy",
    "iandeks_" + "stantsiia_mini",
    "192.168." + "1.241",
    "192.168." + "0.205",
    "allv" + "sub.cc",
    "alv" + "sub.com",
    "goze" + "bone",
    "true" + "nas-",
    "DKVu" + "xAiJ",
]

EMOJI_RANGES = (
    (0x1F000, 0x1FAFF),
    (0x2600, 0x27BF),
)


def _iter_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP for part in path.parts):
            continue
        if path.suffix in {".png", ".jpg", ".jpeg", ".gif", ".woff", ".ico"}:
            continue
        yield path


def test_no_personal_markers():
    hits = []
    for path in _iter_files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for marker in MARKERS:
            if marker.lower() in text.lower():
                hits.append((str(path.relative_to(ROOT)), marker))
    assert not hits, f"personal markers found: {hits}"


def test_no_env_or_backup_files_committed():
    forbidden = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or ".git" in path.parts or ".pytest_cache" in path.parts:
            continue
        name = path.name
        if name == ".env" or name.startswith(".env.") and name != ".env.example":
            forbidden.append(str(path.relative_to(ROOT)))
        if ".bak" in name:
            forbidden.append(str(path.relative_to(ROOT)))
        if path.suffix.lower() in {".pdf", ".flac", ".wav", ".mp3", ".ogg"}:
            forbidden.append(str(path.relative_to(ROOT)))
    assert not forbidden, f"sensitive/generated files found: {forbidden}"


def test_admin_ui_has_no_emoji():
    html = (ROOT / "services" / "ha-bridge" / "static" / "admin.html").read_text(
        encoding="utf-8"
    )
    found = [
        ch
        for ch in html
        if any(start <= ord(ch) <= end for start, end in EMOJI_RANGES)
    ]
    assert not found, f"emoji in admin UI: {found[:20]}"
