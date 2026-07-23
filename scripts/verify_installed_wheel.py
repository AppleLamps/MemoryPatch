"""Smoke-test the installed console MCP server through the official stdio client."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED_TOOLS = {
    "memory_record_event",
    "memory_search",
    "memory_read",
    "memory_apply",
    "memory_history",
    "memory_patch_read",
}


def structured(result: Any) -> dict[str, Any]:
    if result.isError or not isinstance(result.structuredContent, dict):
        raise RuntimeError(f"MCP tool failure: {result}")
    return result.structuredContent


async def verify() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory)
        config = root / "config.yaml"
        config.write_text(
            f'database:\n  path: "{(root / "memorypatch.db").as_posix()}"\n', encoding="utf-8"
        )
        executable = Path(sys.executable).with_name(
            "memorypatch-mcp.exe" if os.name == "nt" else "memorypatch-mcp"
        )
        parameters = StdioServerParameters(
            command=str(executable),
            env={**os.environ, "MEMORYPATCH_CONFIG": str(config)},
        )
        async with (
            stdio_client(parameters) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            assert {tool.name for tool in tools.tools} == EXPECTED_TOOLS
            event = structured(
                await session.call_tool(
                    "memory_record_event",
                    {"event": {"role": "user", "content": "Installed-wheel evidence"}},
                )
            )
            added = structured(
                await session.call_tool(
                    "memory_apply",
                    {
                        "request": {
                            "operations": [
                                {
                                    "type": "ADD",
                                    "subject": "Installed wheel",
                                    "content": "Installed-wheel memory",
                                    "evidence_event_ids": [event["event_id"]],
                                    "reason": "Release smoke test",
                                }
                            ]
                        }
                    },
                )
            )
            memory_id = added["operation_results"][0]["memory_id"]
            search = structured(
                await session.call_tool("memory_search", {"request": {"query": "Installed"}})
            )
            read = structured(await session.call_tool("memory_read", {"memory_id": memory_id}))
            assert search["results"][0]["memory_id"] == memory_id
            assert read["memory"]["current_version"] == 1
        print("installed-wheel MCP stdio smoke: 6 tools; record/add/search/read passed")


if __name__ == "__main__":
    asyncio.run(verify())
