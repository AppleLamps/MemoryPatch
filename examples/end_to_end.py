"""Executable Zephyr Finch scenario using a temporary local database."""

from pathlib import Path
from tempfile import TemporaryDirectory

from memorypatch.database import Database
from memorypatch.errors import VersionConflictError
from memorypatch.service import MemoryService


def main() -> None:
    with TemporaryDirectory() as directory:
        service = MemoryService(Database(Path(directory) / "example.db"))
        service.initialize()
        first = service.record_event(
            {"role": "user", "content": "Zephyr Finch currently uses PostgreSQL."}
        )
        added = service.apply(
            {
                "operations": [
                    {
                        "type": "ADD",
                        "subject": "Zephyr Finch database",
                        "content": first["content"],
                        "evidence_event_ids": [first["event_id"]],
                        "reason": "User supplied current database",
                    }
                ]
            }
        )
        memory_id = added["operation_results"][0]["memory_id"]
        second = service.record_event(
            {"role": "user", "content": "We migrated Zephyr Finch to LanternDB-7319 today."}
        )
        assert service.search({"query": "Zephyr"})
        current = service.read_memory(memory_id)
        superseded = service.apply(
            {
                "operations": [
                    {
                        "type": "SUPERSEDE",
                        "memory_id": memory_id,
                        "expected_version": current["current_version"],
                        "new_content": "Zephyr Finch currently uses LanternDB-7319.",
                        "evidence_event_ids": [second["event_id"]],
                        "reason": "Migration made PostgreSQL fact historical",
                    }
                ]
            }
        )
        assert len(service.history(memory_id)["versions"]) == 2
        try:
            service.apply(
                {
                    "operations": [
                        {
                            "type": "UPDATE",
                            "memory_id": memory_id,
                            "expected_version": 1,
                            "new_content": "stale",
                            "evidence_event_ids": [second["event_id"]],
                            "reason": "Demonstrate conflict",
                        }
                    ]
                }
            )
        except VersionConflictError:
            pass
        else:
            raise AssertionError("stale update unexpectedly committed")
        rollback = service.rollback(superseded["patch_id"])
        assert service.read_memory(memory_id)["current_content"] == first["content"]
        print(
            {
                "add_patch": added["patch_id"],
                "supersede_patch": superseded["patch_id"],
                "rollback_patch": rollback["patch_id"],
                "doctor": service.doctor()["ok"],
            }
        )


if __name__ == "__main__":
    main()
