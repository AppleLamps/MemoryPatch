import asyncio
import json
from typing import Any

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from memorypatch.mcp_server import create_server
from memorypatch.service import MemoryService

EXPECTED_TOOLS = {
    "memory_record_event",
    "memory_search",
    "memory_read",
    "memory_apply",
    "memory_history",
    "memory_patch_read",
}


def structured(result: Any) -> dict[str, Any]:
    assert result.isError is False
    assert isinstance(result.structuredContent, dict)
    return result.structuredContent


async def record(session: Any, content: str, **extra: Any) -> dict[str, Any]:
    return structured(
        await session.call_tool(
            "memory_record_event", {"event": {"role": "user", "content": content, **extra}}
        )
    )


async def add_memory(
    session: Any,
    event_id: str,
    *,
    subject: str = "Zephyr Finch database",
    content: str = "Zephyr Finch currently uses PostgreSQL.",
    key: str | None = None,
) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "request": {
            "operations": [
                {
                    "type": "ADD",
                    "subject": subject,
                    "content": content,
                    "evidence_event_ids": [event_id],
                    "reason": "Durable user-provided fact",
                }
            ]
        }
    }
    if key is not None:
        arguments["request"]["idempotency_key"] = key
    return structured(await session.call_tool("memory_apply", arguments))


@pytest.mark.asyncio
async def test_all_tools_publish_actionable_strict_schemas(service: MemoryService) -> None:
    async with create_connected_server_and_client_session(create_server(service)) as session:
        tools = (await session.list_tools()).tools

    assert {tool.name for tool in tools} == EXPECTED_TOOLS
    assert all(tool.description and len(tool.description) > 20 for tool in tools)
    schemas = {tool.name: tool.inputSchema for tool in tools}
    assert schemas["memory_record_event"]["required"] == ["event"]
    assert schemas["memory_apply"]["required"] == ["request"]
    serialized = json.dumps(schemas["memory_apply"])
    for operation in ("ADD", "UPDATE", "SUPERSEDE", "REMOVE"):
        assert operation in serialized
    for guidance in (
        "Initial memory content",
        "Complete replacement content",
        "prior version is outdated",
        "soft-deletes",
        "required by default policy",
        "at least one is required by default policy",
    ):
        assert guidance in serialized
    assert '"additionalProperties": false' in serialized
    apply_tool = next(tool for tool in tools if tool.name == "memory_apply")
    assert "Raw SQL" in (apply_tool.description or "")
    assert "unified_diff" not in serialized and '"diff"' not in serialized.lower()


@pytest.mark.asyncio
async def test_complete_mcp_only_workflow_and_stale_conflict(service: MemoryService) -> None:
    async with create_connected_server_and_client_session(create_server(service)) as session:
        first = await record(session, "Zephyr Finch currently uses PostgreSQL.")
        added = await add_memory(session, first["event_id"])
        memory_id = added["operation_results"][0]["memory_id"]
        add_patch = added["patch_id"]
        assert "--- /dev/null" in added["unified_diff"]

        found = structured(
            await session.call_tool("memory_search", {"request": {"query": "Zephyr"}})
        )
        assert found["results"][0]["memory_id"] == memory_id
        current = structured(await session.call_tool("memory_read", {"memory_id": memory_id}))[
            "memory"
        ]
        assert current["current_version"] == 1

        second = await record(session, "We migrated Zephyr Finch to LanternDB-7319 today.")
        superseded = structured(
            await session.call_tool(
                "memory_apply",
                {
                    "request": {
                        "operations": [
                            {
                                "type": "SUPERSEDE",
                                "memory_id": memory_id,
                                "expected_version": 1,
                                "new_content": "Zephyr Finch currently uses LanternDB-7319.",
                                "evidence_event_ids": [second["event_id"]],
                                "reason": "Newer migration information",
                            }
                        ]
                    }
                },
            )
        )
        supersede_patch = superseded["patch_id"]
        assert "-Zephyr Finch currently uses PostgreSQL." in superseded["unified_diff"]
        assert "+Zephyr Finch currently uses LanternDB-7319." in superseded["unified_diff"]

        history = structured(await session.call_tool("memory_history", {"memory_id": memory_id}))
        assert [item["semantic_operation"] for item in history["versions"]] == [
            "ADD",
            "SUPERSEDE",
        ]
        for patch_id, evidence_id in (
            (add_patch, first["event_id"]),
            (supersede_patch, second["event_id"]),
        ):
            patch = structured(
                await session.call_tool("memory_patch_read", {"patch_id": patch_id})
            )["patch"]
            assert patch["operations"][0]["evidence_event_ids"] == [evidence_id]
            assert patch["unified_diff"]

        stale = structured(
            await session.call_tool(
                "memory_apply",
                {
                    "request": {
                        "operations": [
                            {
                                "type": "UPDATE",
                                "memory_id": memory_id,
                                "expected_version": 1,
                                "new_content": "This must not commit.",
                                "evidence_event_ids": [second["event_id"]],
                                "reason": "Stale request",
                            }
                        ]
                    }
                },
            )
        )
        assert stale == {
            "ok": False,
            "error": {
                "code": "VERSION_CONFLICT",
                "message": "expected version is stale",
                "details": {
                    "memory_id": memory_id,
                    "expected_version": 1,
                    "current_version": 2,
                    "current_content": "Zephyr Finch currently uses LanternDB-7319.",
                },
            },
        }
        unchanged = structured(
            await session.call_tool(
                "memory_read", {"memory_id": memory_id, "include_history": True}
            )
        )["memory"]
        assert unchanged["current_version"] == 2
        assert len(unchanged["history"]) == 2


@pytest.mark.asyncio
async def test_mcp_schema_errors_and_domain_error_envelopes(service: MemoryService) -> None:
    async with create_connected_server_and_client_session(create_server(service)) as session:
        malformed = await session.call_tool(
            "memory_apply", {"request": {"operations": [{"type": "REWRITE"}]}}
        )
        missing_field = await session.call_tool("memory_record_event", {"event": {"role": "user"}})
        assert malformed.isError is True and malformed.structuredContent is None
        assert missing_field.isError is True and missing_field.structuredContent is None

        event = await record(session, "Permitted evidence")
        missing_evidence = await add_memory(session, event["event_id"], content="first")
        duplicate = await add_memory(session, event["event_id"], subject="other", content="first")
        assert duplicate["error"]["code"] == "CONFLICT"

        no_evidence = structured(
            await session.call_tool(
                "memory_apply",
                {
                    "request": {
                        "operations": [
                            {
                                "type": "ADD",
                                "subject": "missing",
                                "content": "missing evidence",
                                "evidence_event_ids": [],
                                "reason": "test",
                            }
                        ]
                    }
                },
            )
        )
        assert no_evidence["error"]["code"] == "POLICY_VIOLATION"
        assert no_evidence["error"]["details"]["code"] == "MISSING_EVIDENCE"

        unknown = await add_memory(session, "evt_unknown", content="unknown evidence")
        assert unknown["error"]["code"] == "NOT_FOUND"
        assert unknown["error"]["details"]["code"] == "UNKNOWN_EVIDENCE"

        assistant = structured(
            await session.call_tool(
                "memory_record_event",
                {"event": {"role": "assistant", "content": "assistant claim"}},
            )
        )
        disallowed = await add_memory(session, assistant["event_id"], content="disallowed evidence")
        assert disallowed["error"]["code"] == "POLICY_VIOLATION"
        assert disallowed["error"]["details"]["code"] == "DISALLOWED_EVIDENCE_ROLE"

        invalid_fts = structured(
            await session.call_tool("memory_search", {"request": {"query": '"'}})
        )
        assert invalid_fts["error"]["code"] == "VALIDATION_ERROR"

        memory_id = missing_evidence["operation_results"][0]["memory_id"]
        missing_version = structured(
            await session.call_tool(
                "memory_apply",
                {
                    "request": {
                        "operations": [
                            {
                                "type": "UPDATE",
                                "memory_id": memory_id,
                                "new_content": "version omitted",
                                "evidence_event_ids": [event["event_id"]],
                                "reason": "test",
                            }
                        ]
                    }
                },
            )
        )
        assert missing_version["error"]["code"] == "POLICY_VIOLATION"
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
                                "reason": "Retraction",
                            }
                        ]
                    }
                },
            )
        )
        mutate_removed = structured(
            await session.call_tool(
                "memory_apply",
                {
                    "request": {
                        "operations": [
                            {
                                "type": "UPDATE",
                                "memory_id": memory_id,
                                "expected_version": 2,
                                "new_content": "forbidden",
                                "evidence_event_ids": [event["event_id"]],
                                "reason": "test",
                            }
                        ]
                    }
                },
            )
        )
        assert removed["ok"] is True
        assert mutate_removed["error"]["code"] == "CONFLICT"


@pytest.mark.asyncio
async def test_mcp_idempotency_and_changed_payload_conflict(service: MemoryService) -> None:
    async with create_connected_server_and_client_session(create_server(service)) as session:
        event = await record(session, "Idempotency evidence")
        first = await add_memory(session, event["event_id"], content="idempotent", key="key-1")
        replay = await add_memory(session, event["event_id"], content="idempotent", key="key-1")
        conflict = await add_memory(session, event["event_id"], content="changed", key="key-1")
        assert replay["patch_id"] == first["patch_id"] and replay["idempotent"] is True
        assert conflict["error"]["code"] == "CONFLICT"


@pytest.mark.asyncio
async def test_mcp_remove_search_visibility_and_evidence_does_not_prove_entailment(
    service: MemoryService,
) -> None:
    async with create_connected_server_and_client_session(create_server(service)) as session:
        unrelated = await record(session, "The office walls are blue.")
        accepted = await add_memory(
            session,
            unrelated["event_id"],
            subject="Zephyr Finch database",
            content="Zephyr Finch uses Oracle Database.",
        )
        assert accepted["ok"] is True
        memory_id = accepted["operation_results"][0]["memory_id"]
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
                                "evidence_event_ids": [unrelated["event_id"]],
                                "reason": "Remove demonstration",
                            }
                        ]
                    }
                },
            )
        )
        assert removed["ok"] is True
        hidden = structured(
            await session.call_tool("memory_search", {"request": {"query": "Oracle"}})
        )
        visible = structured(
            await session.call_tool(
                "memory_search", {"request": {"query": "Oracle", "include_removed": True}}
            )
        )
        assert hidden["results"] == []
        assert visible["results"][0]["status"] == "removed"


@pytest.mark.asyncio
async def test_two_mcp_clients_racing_same_version_get_one_conflict(service: MemoryService) -> None:
    server_one, server_two = create_server(service), create_server(service)
    async with (
        create_connected_server_and_client_session(server_one) as first_session,
        create_connected_server_and_client_session(server_two) as second_session,
    ):
        event = await record(first_session, "Concurrent update evidence")
        added = await add_memory(first_session, event["event_id"], content="version one")
        memory_id = added["operation_results"][0]["memory_id"]

        def arguments(content: str) -> dict[str, Any]:
            return {
                "request": {
                    "operations": [
                        {
                            "type": "UPDATE",
                            "memory_id": memory_id,
                            "expected_version": 1,
                            "new_content": content,
                            "evidence_event_ids": [event["event_id"]],
                            "reason": "Concurrent writer",
                        }
                    ]
                }
            }

        raw = await asyncio.gather(
            first_session.call_tool("memory_apply", arguments("winner one")),
            second_session.call_tool("memory_apply", arguments("winner two")),
        )
        results = [structured(item) for item in raw]
        assert sorted(result["ok"] for result in results) == [False, True]
        conflict = next(result for result in results if not result["ok"])
        assert conflict["error"]["code"] == "VERSION_CONFLICT"
        assert conflict["error"]["details"]["current_version"] == 2


@pytest.mark.asyncio
async def test_correct_version_is_protection_without_server_read_attestation(
    service: MemoryService,
) -> None:
    async with create_connected_server_and_client_session(create_server(service)) as session:
        event = await record(session, "Direct update evidence")
        added = await add_memory(session, event["event_id"], content="known version")
        memory_id = added["operation_results"][0]["memory_id"]
        # No memory_read occurs between ADD and UPDATE: the server does not track read attestations.
        updated = structured(
            await session.call_tool(
                "memory_apply",
                {
                    "request": {
                        "operations": [
                            {
                                "type": "UPDATE",
                                "memory_id": memory_id,
                                "expected_version": 1,
                                "new_content": "known version updated",
                                "evidence_event_ids": [event["event_id"]],
                                "reason": "Caller already knows the version",
                            }
                        ]
                    }
                },
            )
        )
        assert updated["operation_results"][0]["new_version"] == 2


@pytest.mark.asyncio
async def test_mcp_unicode_multiline_content_and_generated_diff(service: MemoryService) -> None:
    async with create_connected_server_and_client_session(create_server(service)) as session:
        event = await record(session, "Unicode and multiline evidence 🧠")
        added = await add_memory(
            session,
            event["event_id"],
            subject="東京の構成",
            content="第一行 🧠\nsecond line",
        )
        memory_id = added["operation_results"][0]["memory_id"]
        updated = structured(
            await session.call_tool(
                "memory_apply",
                {
                    "request": {
                        "operations": [
                            {
                                "type": "UPDATE",
                                "memory_id": memory_id,
                                "expected_version": 1,
                                "new_content": "第一行 🧠\nchanged line\n第三行",
                                "evidence_event_ids": [event["event_id"]],
                                "reason": "Preserve Unicode and line boundaries",
                            }
                        ]
                    }
                },
            )
        )
        assert "-second line" in updated["unified_diff"]
        assert "+changed line" in updated["unified_diff"]
        assert "+第三行" in updated["unified_diff"]


@pytest.mark.asyncio
async def test_mcp_final_operation_failure_leaves_no_transaction_residue(
    service: MemoryService,
) -> None:
    async with create_connected_server_and_client_session(create_server(service)) as session:
        event = await record(session, "Atomic evidence")
        result = structured(
            await session.call_tool(
                "memory_apply",
                {
                    "request": {
                        "operations": [
                            {
                                "type": "ADD",
                                "subject": "Temporary subject",
                                "content": "transaction-residue-token",
                                "evidence_event_ids": [event["event_id"]],
                                "reason": "First operation",
                            },
                            {
                                "type": "UPDATE",
                                "memory_id": "mem_missing",
                                "expected_version": 1,
                                "new_content": "failure",
                                "evidence_event_ids": [event["event_id"]],
                                "reason": "Final failing operation",
                            },
                        ]
                    }
                },
            )
        )
    assert result["error"]["code"] == "NOT_FOUND"
    with service.database.transaction() as conn:
        for table in (
            "patches",
            "patch_operations",
            "evidence_links",
            "memory_versions",
            "memories",
            "memory_fts",
        ):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_unexpected_mcp_exception_is_a_genuine_tool_error(
    service: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(_: Any) -> dict[str, Any]:
        raise RuntimeError("programming defect sentinel")

    monkeypatch.setattr(service, "search", explode)
    async with create_connected_server_and_client_session(create_server(service)) as session:
        result = await session.call_tool("memory_search", {"request": {"query": "anything"}})
    assert result.isError is True
    assert result.structuredContent is None
    assert "programming defect sentinel" in result.content[0].text
