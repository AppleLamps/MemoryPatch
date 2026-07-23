import pytest

from memorypatch.errors import ConflictError, NotFoundError, PolicyError, VersionConflictError
from memorypatch.service import MemoryService


def add(
    service: MemoryService,
    event_id: str,
    *,
    content: str = "Zephyr Finch currently uses PostgreSQL.",
    key: str | None = None,
) -> dict:
    return service.apply(
        {
            "idempotency_key": key,
            "operations": [
                {
                    "type": "ADD",
                    "subject": "Zephyr Finch database",
                    "content": content,
                    "evidence_event_ids": [event_id],
                    "reason": "Durable user-provided infrastructure fact",
                }
            ],
        }
    )


def test_add_update_supersede_remove_history_and_diffs(
    service: MemoryService, user_event: dict
) -> None:
    event_id = str(user_event["event_id"])
    added = add(service, event_id)
    memory_id = added["operation_results"][0]["memory_id"]
    assert (
        "--- /dev/null" in added["unified_diff"]
        and f"+++ memories/{memory_id}/v1" in added["unified_diff"]
    )
    updated = service.apply(
        {
            "operations": [
                {
                    "type": "UPDATE",
                    "memory_id": memory_id,
                    "expected_version": 1,
                    "new_content": "Zephyr Finch currently uses PostgreSQL 17.",
                    "evidence_event_ids": [event_id],
                    "reason": "Add version detail",
                }
            ]
        }
    )
    assert updated["operation_results"][0]["new_version"] == 2
    later = service.record_event(
        {"role": "user", "content": "We migrated Zephyr Finch to LanternDB-7319 today."}
    )
    superseded = service.apply(
        {
            "operations": [
                {
                    "type": "SUPERSEDE",
                    "memory_id": memory_id,
                    "expected_version": 2,
                    "new_content": "Zephyr Finch currently uses LanternDB-7319.",
                    "evidence_event_ids": [later["event_id"]],
                    "reason": "Migration supersedes prior database",
                }
            ]
        }
    )
    assert "-Zephyr Finch currently uses PostgreSQL 17." in superseded["unified_diff"]
    removed = service.apply(
        {
            "operations": [
                {
                    "type": "REMOVE",
                    "memory_id": memory_id,
                    "expected_version": 3,
                    "evidence_event_ids": [later["event_id"]],
                    "reason": "Explicit retraction",
                }
            ]
        }
    )
    assert "+++ /dev/null" in removed["unified_diff"]
    history = service.history(memory_id)["versions"]
    assert [v["semantic_operation"] for v in history] == ["ADD", "UPDATE", "SUPERSEDE", "REMOVE"]
    assert service.read_memory(memory_id)["status"] == "removed"
    with pytest.raises(ConflictError):
        service.apply(
            {
                "operations": [
                    {
                        "type": "UPDATE",
                        "memory_id": memory_id,
                        "expected_version": 4,
                        "new_content": "x",
                        "evidence_event_ids": [event_id],
                        "reason": "invalid",
                    }
                ]
            }
        )


def test_evidence_policy_rejections(service: MemoryService, user_event: dict) -> None:
    base = {"type": "ADD", "subject": "s", "content": "c", "reason": "r"}
    with pytest.raises(PolicyError):
        service.apply({"operations": [{**base, "evidence_event_ids": []}]})
    with pytest.raises(NotFoundError):
        service.apply({"operations": [{**base, "evidence_event_ids": ["evt_missing"]}]})
    assistant = service.record_event({"role": "assistant", "content": "claim"})
    with pytest.raises(PolicyError):
        service.apply({"operations": [{**base, "evidence_event_ids": [assistant["event_id"]]}]})


def test_stale_conflict_has_current_state_and_no_mutation(
    service: MemoryService, user_event: dict
) -> None:
    event_id = str(user_event["event_id"])
    memory_id = add(service, event_id)["operation_results"][0]["memory_id"]
    service.apply(
        {
            "operations": [
                {
                    "type": "UPDATE",
                    "memory_id": memory_id,
                    "expected_version": 1,
                    "new_content": "new",
                    "evidence_event_ids": [event_id],
                    "reason": "new",
                }
            ]
        }
    )
    with pytest.raises(VersionConflictError) as caught:
        service.apply(
            {
                "operations": [
                    {
                        "type": "UPDATE",
                        "memory_id": memory_id,
                        "expected_version": 1,
                        "new_content": "stale",
                        "evidence_event_ids": [event_id],
                        "reason": "stale",
                    }
                ]
            }
        )
    assert caught.value.details["current_version"] == 2
    assert service.read_memory(memory_id)["current_content"] == "new"


def test_duplicate_and_idempotency(service: MemoryService, user_event: dict) -> None:
    event_id = str(user_event["event_id"])
    first = add(service, event_id, key="request-1")
    replay = add(service, event_id, key="request-1")
    assert replay["patch_id"] == first["patch_id"] and replay["idempotent"] is True
    with pytest.raises(ConflictError):
        add(service, event_id, content="different", key="request-1")
    with pytest.raises(ConflictError):
        add(service, event_id)


def test_multi_operation_atomicity_on_late_failure(
    service: MemoryService, user_event: dict
) -> None:
    event_id = str(user_event["event_id"])
    with pytest.raises(NotFoundError):
        service.apply(
            {
                "operations": [
                    {
                        "type": "ADD",
                        "subject": "will rollback",
                        "content": "temporary",
                        "evidence_event_ids": [event_id],
                        "reason": "first",
                    },
                    {
                        "type": "UPDATE",
                        "memory_id": "mem_missing",
                        "expected_version": 1,
                        "new_content": "never",
                        "evidence_event_ids": [event_id],
                        "reason": "second",
                    },
                ]
            }
        )
    assert service.search({"query": "temporary"}) == []
    with service.database.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM patches").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM memories").fetchone()[0] == 0


def test_max_operations_content_metadata_and_unique_subject(
    service: MemoryService, user_event: dict
) -> None:
    event_id = str(user_event["event_id"])
    service.policies.max_operations_per_transaction = 1
    operation = {
        "type": "ADD",
        "subject": "s",
        "content": "one",
        "evidence_event_ids": [event_id],
        "reason": "r",
    }
    with pytest.raises(PolicyError):
        service.apply({"operations": [operation, {**operation, "content": "two"}]})
    service.policies.max_memory_characters = 2
    with pytest.raises(PolicyError):
        service.apply({"operations": [operation]})
    service.policies.max_memory_characters = 100
    service.policies.max_metadata_bytes = 3
    with pytest.raises(PolicyError):
        service.apply({"operations": [{**operation, "content": "ok", "metadata": {"x": 1}}]})
