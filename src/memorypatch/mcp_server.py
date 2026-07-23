"""Official MCP Python SDK adapter; all behavior lives in MemoryService."""

from __future__ import annotations

from typing import Any, cast

from mcp.server.fastmcp import FastMCP

from memorypatch.models import ApplyRequest, EventInput, SearchRequest
from memorypatch.runtime import make_service
from memorypatch.service import MemoryService, safe_call


def create_server(service: MemoryService | None = None) -> FastMCP:
    """Build an MCP server suitable for stdio, HTTP, or in-memory tests."""
    active = service or make_service()[0]
    mcp = FastMCP(
        "MemoryPatch",
        instructions=(
            "Agent protocol requires searching and reading existing memory before changing it. "
            "expected_version, not server-side read tracking, prevents stale writes. Submit semantic "
            "operations only; never submit SQL or diff text. Every mutation must cite permitted "
            "evidence event IDs; citation proves provenance, not entailment or truth."
        ),
        json_response=True,
    )

    @mcp.tool()
    def memory_record_event(event: EventInput) -> dict[str, Any]:
        """Record immutable evidence. Reusing an external_id is idempotent only for identical event data."""
        return cast(dict[str, Any], safe_call(active.record_event, event))

    @mcp.tool()
    def memory_search(request: SearchRequest) -> dict[str, Any]:
        """Search the FTS5 current-memory index. Active memories are returned unless include_removed is true."""
        result = safe_call(active.search, request)
        return (
            result
            if isinstance(result, dict) and result.get("ok") is False
            else {"ok": True, "results": result}
        )

    @mcp.tool()
    def memory_read(memory_id: str, include_history: bool = False) -> dict[str, Any]:
        """Read one memory's exact current state, optionally including every immutable version."""
        result = safe_call(active.read_memory, memory_id, include_history=include_history)
        return result if result.get("ok") is False else {"ok": True, "memory": result}

    @mcp.tool()
    def memory_apply(request: ApplyRequest) -> dict[str, Any]:
        """Apply semantic operations atomically and return server-generated diffs and evidence links.

        ADD uses subject/content. UPDATE refines without historical obsolescence; SUPERSEDE marks
        the prior state outdated; both use memory_id/expected_version/new_content. REMOVE uses
        memory_id/expected_version and is a soft deletion. Default policy requires evidence IDs.
        Raw SQL, raw diff text, and administrative rollback are never accepted here.
        """
        return cast(dict[str, Any], safe_call(active.apply, request))

    @mcp.tool()
    def memory_history(memory_id: str) -> dict[str, Any]:
        """Return every immutable version of a memory in ascending version order."""
        result = safe_call(active.history, memory_id)
        return result if result.get("ok") is False else {"ok": True, **result}

    @mcp.tool()
    def memory_patch_read(patch_id: str) -> dict[str, Any]:
        """Read a committed patch, semantic operations, evidence links, generated diff, and rollback relationship."""
        result = safe_call(active.patch_read, patch_id)
        return result if result.get("ok") is False else {"ok": True, "patch": result}

    return mcp


def main() -> None:
    create_server().run(transport="stdio")


if __name__ == "__main__":
    main()
