"""Compatibility entry point for presentation-mcp."""

from presentation_mcp.server import app, main

__all__ = ["app", "main"]

if __name__ == "__main__":
    main()
