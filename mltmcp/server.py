"""MCP server entry point (stdio)."""
from __future__ import annotations

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from .model import ProjectError
from .ops import OPS


def _wrap(fn):
    import functools

    @functools.wraps(fn)
    def inner(*a, **k):
        try:
            return fn(*a, **k)
        except ProjectError as e:
            raise ValueError(str(e)) from None
        except (FileNotFoundError, KeyError, IndexError) as e:
            raise ValueError(f"{type(e).__name__}: {e}") from None
    return inner


def make_server():
    mcp = _Server("mlt-video-editor")
    for fn in OPS:
        mcp.tool()(_wrap(fn))
    return mcp


def main() -> None:
    make_server().run()


if __name__ == "__main__":
    main()
