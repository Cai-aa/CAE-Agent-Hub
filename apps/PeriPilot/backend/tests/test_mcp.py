"""The MCP shell exposes exactly the CLI commands (minus replay), through a real stdio MCP client."""
import asyncio
import os
import sys

from peripilot import cli, mcp_server


def test_tool_set_equals_cli_commands():
    cli.build_parser()
    cmds = {f"{g} {n}" if n else g for g, n in cli.COMMANDS} - {"replay"}
    assert set(mcp_server.TOOLS.values()) == cmds
    names = {t.name for t in asyncio.run(mcp_server.app.list_tools())}
    assert names == set(mcp_server.TOOLS)
    banned = ("write", "shell", "exec", "file", "yaml")
    assert not any(b in n for n in names for b in banned)


def test_stdio_roundtrip(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "peripilot.mcp_server"],
                                       env={**os.environ, "PERI_WS": str(tmp_path)})
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                a = await s.call_tool("peri_spec_new", {"spec_id": "x"})
                b = await s.call_tool("peri_spec_set", {"spec_id": "x", "path": "protected.material.E", "value": "72e9", "source": "user"})
                return a, b
    a, b = asyncio.run(go())
    import json
    ja, jb = (json.loads(x.content[0].text) for x in (a, b))
    assert ja["ok"] and (tmp_path / "specs" / "x.json").exists()
    assert jb["code"] == "SPEC_PROVENANCE"


def test_spec_set_accepts_json_values_and_null(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    import json

    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "peripilot.mcp_server"],
                                       env={**os.environ, "PERI_WS": str(tmp_path)})
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                await s.call_tool("peri_spec_new", {"spec_id": "x"})
                out = []
                for path, v in (("protected.precrack", None),
                                ("protected.loading[+]", {"name": "A", "region": "x < 0", "type": "initial_displacement", "dir": "x", "value": -1e-7}),
                                ("protected.geometry.type", "two_point"), ("protected.qoi", ["displacement_history"]),
                                ("protected.material.E", "seventy")):
                    r_ = await s.call_tool("peri_spec_set", {"spec_id": "x", "path": path, "value": v, "source": "user", "quote": "q"})
                    out.append(json.loads(r_.content[0].text)["code"])
                return out
    assert asyncio.run(go()) == ["OK", "OK", "OK", "OK", "SPEC_SCHEMA"]
