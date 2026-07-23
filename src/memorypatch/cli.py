"""Administrative command-line interface."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import typer

from memorypatch.errors import MemoryPatchError
from memorypatch.mcp_server import create_server
from memorypatch.runtime import make_service

app = typer.Typer(help="Deterministic version control for AI memory.", no_args_is_help=True)
event_app = typer.Typer(help="Inspect immutable evidence events.")
memory_app = typer.Typer(help="Search and inspect memories.")
patch_app = typer.Typer(help="Inspect and administratively roll back patches.")
app.add_typer(event_app, name="event")
app.add_typer(memory_app, name="memory")
app.add_typer(patch_app, name="patch")


def _service(config: str | None = None) -> Any:
    return make_service(config)[0]


def _emit(value: Any) -> None:
    typer.echo(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _run(call: Any) -> None:
    try:
        _emit(call())
    except MemoryPatchError as exc:
        _emit(exc.as_dict())
        raise typer.Exit(1) from exc


@app.command("init")
def initialize(config: str | None = typer.Option(None, help="YAML configuration path.")) -> None:
    """Create or migrate the configured database."""
    service, settings = make_service(config)
    _emit(
        {
            "ok": True,
            "database": settings.database.path,
            "schema_version": 2,
            "doctor": service.doctor(),
        }
    )


@app.command()
def serve(
    config: str | None = typer.Option(None),
    transport: str = typer.Option("stdio", help="stdio or streamable-http"),
) -> None:
    """Run the model-facing MCP server."""
    service = _service(config)
    if transport not in {"stdio", "streamable-http"}:
        raise typer.BadParameter("transport must be stdio or streamable-http")
    create_server(service).run(transport=transport)  # type: ignore[arg-type]


@event_app.command("get")
def event_get(event_id: str, config: str | None = typer.Option(None)) -> None:
    """Read one immutable evidence event."""
    _run(lambda: _service(config).get_event(event_id))


@memory_app.command("get")
def memory_get(
    memory_id: str, history: bool = typer.Option(False), config: str | None = typer.Option(None)
) -> None:
    """Read one memory, optionally with complete history."""
    _run(lambda: _service(config).read_memory(memory_id, include_history=history))


@memory_app.command("search")
def memory_search(
    query: str,
    limit: int = typer.Option(10),
    include_removed: bool = typer.Option(False),
    config: str | None = typer.Option(None),
) -> None:
    """Search current memories with SQLite FTS5."""
    _run(
        lambda: _service(config).search(
            {"query": query, "limit": limit, "include_removed": include_removed}
        )
    )


@memory_app.command("history")
def memory_history(memory_id: str, config: str | None = typer.Option(None)) -> None:
    """Read all immutable versions for a memory."""
    _run(lambda: _service(config).history(memory_id))


@patch_app.command("get")
def patch_get(patch_id: str, config: str | None = typer.Option(None)) -> None:
    """Read a patch and its evidence-backed operations."""
    _run(lambda: _service(config).patch_read(patch_id))


@patch_app.command("rollback")
def patch_rollback(patch_id: str, config: str | None = typer.Option(None)) -> None:
    """Administratively reverse a safe patch while preserving all history."""
    _run(lambda: _service(config).rollback(patch_id))


@app.command("export")
def export_data(output_path: Path, config: str | None = typer.Option(None)) -> None:
    """Write a deterministic JSON audit export to an explicit path."""
    data = _service(config).export()
    output_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _emit({"ok": True, "output_path": str(output_path), "bytes": output_path.stat().st_size})


@app.command()
def doctor(config: str | None = typer.Option(None)) -> None:
    """Check database, schema, FTS, foreign keys, evidence, versions, and patch history."""
    result = _service(config).doctor()
    _emit(result)
    if not result["ok"]:
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
