"""Render a Horizon Markdown digest to a clean A4 PDF without links or references."""

import argparse
import re
from pathlib import Path

CSS_TEXT = """
@page {
  size: A4;
  margin: 16mm 15mm 18mm 15mm;
  @bottom-center {
    content: counter(page) " / " counter(pages);
    font-family: "DejaVu Sans", sans-serif;
    font-size: 8pt;
    color: #666;
  }
}

body {
  font-family: "DejaVu Serif", "DejaVu Sans", serif;
  font-size: 10.5pt;
  line-height: 1.38;
  color: #111;
}

h1 {
  font-family: "DejaVu Sans", sans-serif;
  font-size: 18pt;
  line-height: 1.2;
  margin: 0 0 0.6em 0;
  padding-bottom: 0.35em;
  border-bottom: 2px solid #333;
}

h2 {
  font-family: "DejaVu Sans", sans-serif;
  font-size: 13.5pt;
  margin: 1.1em 0 0.4em 0;
  padding-bottom: 0.2em;
  border-bottom: 1px solid #999;
  page-break-after: avoid;
}

h3 {
  font-family: "DejaVu Sans", sans-serif;
  font-size: 11.5pt;
  margin: 0.9em 0 0.25em 0;
  page-break-after: avoid;
}

p {
  margin: 0.25em 0 0.55em 0;
  orphans: 2;
  widows: 2;
}

ul, ol {
  margin: 0.25em 0 0.6em 1.2em;
  padding: 0;
}

li {
  margin-bottom: 0.18em;
}

blockquote {
  margin: 0.5em 0;
  padding: 0.2em 0 0.2em 0.7em;
  border-left: 2px solid #999;
  color: #333;
}

a {
  color: #111;
  text-decoration: none;
}

code, pre {
  font-family: "DejaVu Sans Mono", monospace;
  font-size: 9pt;
}

pre {
  white-space: pre-wrap;
  background: #f4f4f4;
  padding: 0.5em;
}

img {
  max-width: 100%;
}

hr {
  border: none;
  border-top: 1px solid #bbb;
  margin: 0.8em 0;
}

details {
  margin: 0.3em 0;
}

summary {
  font-weight: bold;
}
"""

_REFERENCE_HEADING_RE = re.compile(
    r"(?:^|\b)(?:ссылки|ссылки\s+на|источники|references?|links?)(?:\b|$)",
    re.IGNORECASE,
)


def _strip_reference_sections(text: str) -> str:
    """Drop Markdown headings such as '## Ссылки' together with their body."""
    lines = text.splitlines()
    kept: list[str] = []
    skip_level: int | None = None
    for line in lines:
        heading = re.match(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if skip_level is not None:
            if heading and len(heading.group(1)) <= skip_level:
                skip_level = None
            else:
                continue
        if heading and _REFERENCE_HEADING_RE.search(heading.group(2)):
            skip_level = len(heading.group(1))
            continue
        stripped = line.strip().strip("*_").strip()
        if _REFERENCE_HEADING_RE.fullmatch(stripped.rstrip(":")):
            continue
        kept.append(line)
    return "\n".join(kept)


def strip_references(text: str) -> str:
    """Remove HTML details, links, bare URLs, citations and the Ссылки block."""
    text = re.sub(
        r"<details[^>]*>.*?</details>",
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = re.sub(r"</?details[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(
        r"<summary[^>]*>.*?</summary>", "", text, flags=re.IGNORECASE | re.DOTALL
    )
    text = re.sub(r'<a\s+id="[^"]+"></a>', "", text, flags=re.IGNORECASE)
    text = re.sub(
        r"<a\s+[^>]*>(.*?)</a>",
        r"\1",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = _strip_reference_sections(text)
    # Keep link labels, but remove URLs and Markdown targets.
    text = re.sub(r"(?<!!)\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"<https?://[^>]+>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"https?://[^\s)\]>\"']+", "", text, flags=re.IGNORECASE)
    # Remove numeric citation markers like [1], [2].
    text = re.sub(r"\[\d+\]", "", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def main() -> None:
    import markdown
    from weasyprint import CSS, HTML

    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    source = Path(args.input)
    target = Path(args.output)
    text = strip_references(source.read_text(encoding="utf-8"))
    body = markdown.markdown(
        text,
        extensions=["extra", "tables", "sane_lists", "nl2br"],
    )
    html = f"""<!doctype html>
<html lang="ru">
<head><meta charset="utf-8"><title>Horizon</title></head>
<body>{body}</body>
</html>"""
    target.parent.mkdir(parents=True, exist_ok=True)
    HTML(string=html, base_url=str(source.parent)).write_pdf(
        str(target), stylesheets=[CSS(string=CSS_TEXT)]
    )
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
