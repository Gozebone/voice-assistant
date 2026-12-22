"""Compatibility entry point for assistant-mcp.

Run ``python app.py`` or ``python -m assistant_mcp.server``.
"""

from assistant_mcp.server import app, main

__all__ = ["app", "main"]

if __name__ == "__main__":
    main()
