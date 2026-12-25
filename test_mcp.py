#!/usr/bin/env python3
"""Smoke test: start server.py as an MCP server, talk to it over stdio,
call a few tools and print the results. Run with the project venv:

    .venv/bin/python test_mcp.py
"""

import asyncio
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent


async def main():
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(HERE / "server.py")],
        cwd=str(HERE),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            print("Tools exposed by the server:")
            for t in tools.tools:
                print(f"  - {t.name}")

            print("\nCalling gamepad_help()...")
            res = await session.call_tool("gamepad_help", {})
            print(res.content[0].text)

            print("\nCalling gamepad_press(button='a')...")
            res = await session.call_tool("gamepad_press", {"button": "a"})
            print(res.content[0].text)

            print("\nCalling gamepad_hold(button='rb') + gamepad_stick...")
            res = await session.call_tool("gamepad_hold", {"button": "rb"})
            print(res.content[0].text)
            res = await session.call_tool(
                "gamepad_stick", {"stick": "left", "x": 0.5, "y": -0.5}
            )
            print(res.content[0].text)

            print("\nCalling gamepad_state()...")
            res = await session.call_tool("gamepad_state", {})
            print(res.content[0].text if res.content else res.structuredContent)

            print("\nCalling gamepad_reset()...")
            res = await session.call_tool("gamepad_reset", {})
            print(res.content[0].text)

            print("\nCalling gamepad_press(button='nope') (error path)...")
            res = await session.call_tool("gamepad_press", {"button": "nope"})
            print(res.content[0].text)

    print("\nAll MCP calls succeeded.")


if __name__ == "__main__":
    asyncio.run(main())