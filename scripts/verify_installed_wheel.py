"""Smoke-test the installed console MCP server through the official stdio client."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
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
        cli = Path(sys.executable).with_name(
            "memorypatch.exe" if os.name == "nt" else "memorypatch"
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
            removed = structured(
                await session.call_tool(
                    "memory_apply",
                    {
                        "request": {
                            "operations": [
                                {
                                    "type": "REMOVE",
                                    "memory_id": memory_id,
                                    "expected_version": 1,
                                    "evidence_event_ids": [event["event_id"]],
                                    "reason": "Release rollback smoke test",
                                }
                            ]
                        }
                    },
                )
            )
            remove_patch_id = removed["patch_id"]

        doctor_before = subprocess.run(
            [cli, "doctor", "--config", config],
            check=True,
            capture_output=True,
            text=True,
        )
        assert json.loads(doctor_before.stdout)["ok"] is True
        rollback_process = subprocess.run(
            [cli, "patch", "rollback", remove_patch_id, "--config", config],
            check=True,
            capture_output=True,
            text=True,
        )
        rollback = json.loads(rollback_process.stdout)
        rollback_diff = rollback["unified_diff"]
        assert rollback_diff.strip()
        assert rollback_diff.splitlines()[:2] == [
            "--- /dev/null",
            f"+++ memories/{memory_id}/v3",
        ]
        assert "+Installed-wheel memory" in rollback_diff.splitlines()

        async with (
            stdio_client(parameters) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            restored = structured(
                await session.call_tool("memory_search", {"request": {"query": "Installed"}})
            )
            rollback_patch = structured(
                await session.call_tool("memory_patch_read", {"patch_id": rollback["patch_id"]})
            )["patch"]
            assert restored["results"][0]["memory_id"] == memory_id
            assert restored["results"][0]["status"] == "active"
            assert restored["results"][0]["current_version"] == 3
            assert rollback_patch["rollback_of_patch_id"] == remove_patch_id

        doctor_after = subprocess.run(
            [cli, "doctor", "--config", config],
            check=True,
            capture_output=True,
            text=True,
        )
        assert json.loads(doctor_after.stdout)["ok"] is True
        print(
            "installed-wheel MCP/CLI smoke: 6 tools; record/add/remove/rollback/search/doctor "
            "passed"
        )
        print(rollback_diff, end="")


if __name__ == "__main__":
    asyncio.run(verify())
