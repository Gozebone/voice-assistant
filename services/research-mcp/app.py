"""Compatibility entry point for research-mcp.

Run ``python app.py`` or ``python -m research_mcp.server``.
"""

from research_mcp.server import app, main

__all__ = ["app", "main"]

if __name__ == "__main__":
    main()
