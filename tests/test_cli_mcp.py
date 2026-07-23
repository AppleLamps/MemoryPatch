import json
from pathlib import Path

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from typer.testing import CliRunner

from memorypatch.cli import app
from memorypatch.mcp_server import create_server
from memorypatch.service import MemoryService


@pytest.mark.asyncio
async def test_mcp_tool_discovery_and_call(service: MemoryService) -> None:
    server = create_server(service)
    async with create_connected_server_and_client_session(server) as session:
        listing = await session.list_tools()
        assert {tool.name for tool in listing.tools} == {
            "memory_record_event",
            "memory_search",
            "memory_read",
            "memory_apply",
            "memory_history",
            "memory_patch_read",
        }
        result = await session.call_tool(
            "memory_record_event", {"event": {"role": "user", "content": "MCP evidence"}}
        )
        assert result.isError is False
        assert result.structuredContent is not None


def test_cli_init_doctor_and_export(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    database = tmp_path / "cli.db"
    config.write_text(f'database:\n  path: "{database.as_posix()}"\n', encoding="utf-8")
    runner = CliRunner()
    initialized = runner.invoke(app, ["init", "--config", str(config)])
    assert initialized.exit_code == 0
    assert json.loads(initialized.stdout)["ok"] is True
    doctor = runner.invoke(app, ["doctor", "--config", str(config)])
    assert doctor.exit_code == 0 and json.loads(doctor.stdout)["ok"] is True
    output = tmp_path / "export.json"
    exported = runner.invoke(app, ["export", str(output), "--config", str(config)])
    assert exported.exit_code == 0 and output.exists()
