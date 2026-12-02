import asyncio
import sys

import pytest


def test_tools_over_stdio():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "mltmcp"])
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = await s.list_tools()
                names = {t.name for t in tools.tools}
                res = await s.call_tool("list_presets", {})
                return names, res

    names, res = asyncio.run(go())
    assert {"create_project", "add_clip", "render_project", "add_transition", "mlt_service_params"} <= names
    assert len(names) >= 40
    assert not (getattr(res, "isError", None) or getattr(res, "is_error", False))
