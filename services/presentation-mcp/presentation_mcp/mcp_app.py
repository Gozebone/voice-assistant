"""MCP Apps viewer for presentation results."""

import re
from urllib.parse import urlparse

from .config import PUBLIC_BASE_URL, STATIC_DIR
from .runtime import mcp

APP_URI = "ui://presentation/deck-viewer.html"
APP_MIME_TYPE = "text/html;profile=mcp-app"
APP_RESOURCE_NAME = "Presentation deck viewer"
APP_RESOURCE_DESCRIPTION = (
    "Interactive slide viewer for presentation results: prev/next navigation, "
    "slide counter, and buttons to open the full preview or PDF."
)

_ASSETS_DIR = STATIC_DIR / "mcp_app"
_VIEWER_TEMPLATE = _ASSETS_DIR / "viewer.html"
_SDK_FILE = _ASSETS_DIR / "app-with-deps.js"
_SDK_EXPORT_RE = re.compile(r"export\{[^}]+\};?\s*$")
_SDK_CTOR_RE = re.compile(r"\b([A-Za-z_$][\w$]*) as App\b")


def _origin(url: str) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return ""


def tool_meta() -> dict:
    """Tool metadata linking a presentation result to the MCP App viewer."""
    return {
        "ui": {
            "resourceUri": APP_URI,
            "visibility": ["model", "app"],
        }
    }


def app_meta() -> dict:
    """Declare the viewer resource and the preview origin it may load/ open."""
    origin = _origin(PUBLIC_BASE_URL)
    csp: dict[str, list[str]] = {}
    if origin:
        # Slides/PDF are loaded via <img> and opened via app.openLink; both use
        # the same presentation origin, so declare it for resource and egress.
        csp["resourceDomains"] = [origin]
        csp["connectDomains"] = [origin]
    meta = tool_meta()
    if csp:
        meta["ui"]["csp"] = csp
    return meta


def _load_sdk() -> tuple[str, str]:
    source = _SDK_FILE.read_text(encoding="utf-8")
    match = _SDK_CTOR_RE.search(source)
    if not match:
        raise RuntimeError("cannot locate MCP Apps SDK App constructor")
    constructor = match.group(1)
    inline = _SDK_EXPORT_RE.sub("", source).replace("</script", "<\\/script")
    return constructor, inline


def build_view_html() -> str:
    """Return a self-contained MCP Apps HTML document for the viewer."""
    template = _VIEWER_TEMPLATE.read_text(encoding="utf-8")
    constructor, sdk_inline = _load_sdk()
    html = template.replace("__MCP_APP_CTOR__", constructor)
    html = html.replace("/*__MCP_APP_SDK__*/", sdk_inline)
    return html


def register() -> None:
    """Register the ui:// resource on the shared presentation MCP server."""

    @mcp.resource(
        APP_URI,
        name=APP_RESOURCE_NAME,
        title=APP_RESOURCE_NAME,
        description=APP_RESOURCE_DESCRIPTION,
        mime_type=APP_MIME_TYPE,
        meta=app_meta(),
    )
    def presentation_deck_viewer() -> str:
        return build_view_html()
