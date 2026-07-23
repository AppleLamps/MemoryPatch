import pytest
from test_mutations import add

from memorypatch.errors import UnsafeRollbackError
from memorypatch.service import MemoryService


def test_search_tracks_updates_removals_and_restart(
    service: MemoryService, user_event: dict
) -> None:
    event_id = str(user_event["event_id"])
    memory_id = add(service, event_id)["operation_results"][0]["memory_id"]
    assert service.search({"query": "PostgreSQL"})[0]["memory_id"] == memory_id
    service.apply(
        {
            "operations": [
                {
                    "type": "UPDATE",
                    "memory_id": memory_id,
                    "expected_version": 1,
                    "new_content": "Zephyr uses LanternDB-7319.",
                    "evidence_event_ids": [event_id],
                    "reason": "change",
                }
            ]
        }
    )
    assert service.search({"query": "PostgreSQL"}) == []
    assert service.search({"query": "LanternDB"})
    service.apply(
        {
            "operations": [
                {
                    "type": "REMOVE",
                    "memory_id": memory_id,
                    "expected_version": 2,
                    "evidence_event_ids": [event_id],
                    "reason": "remove",
                }
            ]
        }
    )
    assert service.search({"query": "LanternDB"}) == []
    assert service.search({"query": "LanternDB", "include_removed": True})[0]["status"] == "removed"
    restarted = MemoryService(service.database)
    restarted.initialize()
    assert restarted.read_memory(memory_id)["current_version"] == 3
    assert restarted.search({"query": "LanternDB"}) == []
    assert restarted.search({"query": "LanternDB", "include_removed": True})


def test_rollback_restores_prior_state_and_preserves_audit(
    service: MemoryService, user_event: dict
) -> None:
    event_id = str(user_event["event_id"])
    memory_id = add(service, event_id)["operation_results"][0]["memory_id"]
    changed = service.apply(
        {
            "operations": [
                {
                    "type": "SUPERSEDE",
                    "memory_id": memory_id,
                    "expected_version": 1,
                    "new_content": "Zephyr uses LanternDB-7319.",
                    "evidence_event_ids": [event_id],
                    "reason": "migration",
                }
            ]
        }
    )
    rollback = service.rollback(changed["patch_id"])
    memory = service.read_memory(memory_id, include_history=True)
    assert memory["current_content"] == "Zephyr Finch currently uses PostgreSQL."
    assert service.search({"query": "PostgreSQL"})[0]["memory_id"] == memory_id
    assert service.search({"query": "LanternDB"}) == []
    assert [v["semantic_operation"] for v in memory["history"]] == ["ADD", "SUPERSEDE", "ROLLBACK"]
    target = service.patch_read(changed["patch_id"])
    assert (
        target["status"] == "rolled_back"
        and target["rolled_back_by_patch_id"] == rollback["patch_id"]
    )


def test_unsafe_rollback_refused_after_later_change(
    service: MemoryService, user_event: dict
) -> None:
    event_id = str(user_event["event_id"])
    memory_id = add(service, event_id)["operation_results"][0]["memory_id"]
    first = service.apply(
        {
            "operations": [
                {
                    "type": "UPDATE",
                    "memory_id": memory_id,
                    "expected_version": 1,
                    "new_content": "version 2",
                    "evidence_event_ids": [event_id],
                    "reason": "first",
                }
            ]
        }
    )
    service.apply(
        {
            "operations": [
                {
                    "type": "UPDATE",
                    "memory_id": memory_id,
                    "expected_version": 2,
                    "new_content": "version 3",
                    "evidence_event_ids": [event_id],
                    "reason": "later",
                }
            ]
        }
    )
    with pytest.raises(UnsafeRollbackError):
        service.rollback(first["patch_id"])
    assert service.read_memory(memory_id)["current_version"] == 3


def test_rollback_add_soft_removes_and_doctor(service: MemoryService, user_event: dict) -> None:
    patch = add(service, str(user_event["event_id"]))
    memory_id = patch["operation_results"][0]["memory_id"]
    service.rollback(patch["patch_id"])
    memory = service.read_memory(memory_id)
    assert memory["status"] == "removed" and memory["current_version"] == 2
    assert service.doctor()["ok"] is True
