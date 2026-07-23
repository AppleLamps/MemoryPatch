from collections.abc import Iterable

from memorypatch.service import MemoryService


def headers(diff: str) -> list[tuple[str, str]]:
    lines = diff.splitlines()
    return [
        (line, lines[index + 1])
        for index, line in enumerate(lines[:-1])
        if line.startswith("--- ") and lines[index + 1].startswith("+++ ")
    ]


def assert_nonblank_effective_change(diff: str) -> None:
    assert diff.strip()
    assert headers(diff)


def apply(
    service: MemoryService,
    event_id: str,
    operations: Iterable[dict[str, object]],
) -> dict[str, object]:
    return service.apply({"operations": list(operations)})


def add(
    service: MemoryService,
    event_id: str,
    *,
    subject: str = "effective state",
    content: str = "original content",
) -> dict[str, object]:
    return apply(
        service,
        event_id,
        [
            {
                "type": "ADD",
                "subject": subject,
                "content": content,
                "evidence_event_ids": [event_id],
                "reason": "test effective patch state",
            }
        ],
    )


def existing(
    operation_type: str,
    memory_id: str,
    version: int,
    event_id: str,
    *,
    content: str | None = None,
) -> dict[str, object]:
    operation: dict[str, object] = {
        "type": operation_type,
        "memory_id": memory_id,
        "expected_version": version,
        "evidence_event_ids": [event_id],
        "reason": "test effective patch state",
    }
    if content is not None:
        operation["new_content"] = content
    return operation


def test_all_forward_operation_diffs_represent_effective_state(
    service: MemoryService, user_event: dict[str, object]
) -> None:
    event_id = str(user_event["event_id"])
    added = add(service, event_id)
    memory_id = str(added["operation_results"][0]["memory_id"])  # type: ignore[index]
    assert headers(str(added["unified_diff"])) == [
        ("--- /dev/null", f"+++ memories/{memory_id}/v1")
    ]

    updated = apply(
        service,
        event_id,
        [existing("UPDATE", memory_id, 1, event_id, content="updated content")],
    )
    assert headers(str(updated["unified_diff"])) == [
        (f"--- memories/{memory_id}/v1", f"+++ memories/{memory_id}/v2")
    ]
    assert "-original content" in str(updated["unified_diff"])
    assert "+updated content" in str(updated["unified_diff"])

    superseded = apply(
        service,
        event_id,
        [existing("SUPERSEDE", memory_id, 2, event_id, content="replacement content")],
    )
    assert headers(str(superseded["unified_diff"])) == [
        (f"--- memories/{memory_id}/v2", f"+++ memories/{memory_id}/v3")
    ]
    assert "-updated content" in str(superseded["unified_diff"])
    assert "+replacement content" in str(superseded["unified_diff"])

    removed = apply(service, event_id, [existing("REMOVE", memory_id, 3, event_id)])
    assert headers(str(removed["unified_diff"])) == [
        (f"--- memories/{memory_id}/v3", "+++ /dev/null")
    ]
    assert "-replacement content" in str(removed["unified_diff"])

    for patch in (added, updated, superseded, removed):
        assert_nonblank_effective_change(str(patch["unified_diff"]))


def test_each_rollback_diff_represents_effective_state(
    service: MemoryService, user_event: dict[str, object]
) -> None:
    event_id = str(user_event["event_id"])

    added = add(service, event_id, subject="rollback add", content="added")
    add_memory_id = str(added["operation_results"][0]["memory_id"])  # type: ignore[index]
    add_rollback = service.rollback(str(added["patch_id"]))
    assert headers(add_rollback["unified_diff"]) == [
        (f"--- memories/{add_memory_id}/v1", "+++ /dev/null")
    ]

    for operation_type in ("UPDATE", "SUPERSEDE"):
        initial = add(
            service,
            event_id,
            subject=f"rollback {operation_type}",
            content=f"before {operation_type}",
        )
        memory_id = str(initial["operation_results"][0]["memory_id"])  # type: ignore[index]
        changed = apply(
            service,
            event_id,
            [existing(operation_type, memory_id, 1, event_id, content=f"after {operation_type}")],
        )
        rollback = service.rollback(str(changed["patch_id"]))
        assert headers(rollback["unified_diff"]) == [
            (f"--- memories/{memory_id}/v2", f"+++ memories/{memory_id}/v3")
        ]
        assert f"-after {operation_type}" in rollback["unified_diff"]
        assert f"+before {operation_type}" in rollback["unified_diff"]
        assert_nonblank_effective_change(rollback["unified_diff"])


def test_remove_rollback_restoration_diff_audit_and_fts(
    service: MemoryService, user_event: dict[str, object]
) -> None:
    event_id = str(user_event["event_id"])
    content = "The MemoryPatch Codex Interop Project currently uses PostgreSQL."
    added = add(service, event_id, content=content)
    memory_id = str(added["operation_results"][0]["memory_id"])  # type: ignore[index]
    removed = apply(service, event_id, [existing("REMOVE", memory_id, 1, event_id)])

    removed_memory = service.read_memory(memory_id, include_history=True)
    assert removed_memory["current_content"] == content
    assert removed_memory["history"][-1]["content"] == content
    assert removed_memory["history"][-1]["status"] == "removed"

    rollback = service.rollback(str(removed["patch_id"]))
    assert headers(rollback["unified_diff"]) == [("--- /dev/null", f"+++ memories/{memory_id}/v3")]
    assert f"+{content}" in rollback["unified_diff"]
    assert_nonblank_effective_change(rollback["unified_diff"])

    restored = service.read_memory(memory_id, include_history=True)
    assert restored["status"] == "active"
    assert restored["current_content"] == content
    assert restored["current_version"] == 3
    assert service.search({"query": "PostgreSQL"})[0]["memory_id"] == memory_id
    assert service.doctor()["ok"] is True

    target = service.patch_read(str(removed["patch_id"]))
    rollback_patch = service.patch_read(str(rollback["patch_id"]))
    assert target["status"] == "rolled_back"
    assert target["rolled_back_by_patch_id"] == rollback["patch_id"]
    assert rollback_patch["rollback_of_patch_id"] == removed["patch_id"]


def test_remove_rollback_multiline_unicode_diff(service: MemoryService) -> None:
    event = service.record_event({"role": "user", "content": "restore multilingual content"})
    event_id = str(event["event_id"])
    content = "第一行 🧠\nsecond line\n/dev/null is user content"
    added = add(service, event_id, content=content)
    memory_id = str(added["operation_results"][0]["memory_id"])  # type: ignore[index]
    removed = apply(service, event_id, [existing("REMOVE", memory_id, 1, event_id)])
    rollback = service.rollback(str(removed["patch_id"]))

    assert headers(rollback["unified_diff"]) == [("--- /dev/null", f"+++ memories/{memory_id}/v3")]
    for line in content.splitlines():
        assert f"+{line}" in rollback["unified_diff"].splitlines()


def test_multi_operation_rollback_separates_state_aware_diffs(
    service: MemoryService, user_event: dict[str, object]
) -> None:
    event_id = str(user_event["event_id"])
    first = add(service, event_id, subject="first", content="first active")
    second = add(service, event_id, subject="second", content="second active")
    first_id = str(first["operation_results"][0]["memory_id"])  # type: ignore[index]
    second_id = str(second["operation_results"][0]["memory_id"])  # type: ignore[index]
    removed = apply(
        service,
        event_id,
        [
            existing("REMOVE", first_id, 1, event_id),
            existing("REMOVE", second_id, 1, event_id),
        ],
    )

    rollback = service.rollback(str(removed["patch_id"]))
    assert headers(rollback["unified_diff"]) == [
        ("--- /dev/null", f"+++ memories/{second_id}/v3"),
        ("--- /dev/null", f"+++ memories/{first_id}/v3"),
    ]
    assert "+first active" in rollback["unified_diff"]
    assert "+second active" in rollback["unified_diff"]


def test_same_memory_multi_operation_rollback_separates_each_inverse(
    service: MemoryService, user_event: dict[str, object]
) -> None:
    event_id = str(user_event["event_id"])
    added = add(service, event_id, content="first")
    memory_id = str(added["operation_results"][0]["memory_id"])  # type: ignore[index]
    changed = apply(
        service,
        event_id,
        [
            existing("UPDATE", memory_id, 1, event_id, content="second"),
            existing("SUPERSEDE", memory_id, 2, event_id, content="third"),
        ],
    )

    rollback = service.rollback(str(changed["patch_id"]))
    assert headers(rollback["unified_diff"]) == [
        (f"--- memories/{memory_id}/v3", f"+++ memories/{memory_id}/v4"),
        (f"--- memories/{memory_id}/v4", f"+++ memories/{memory_id}/v5"),
    ]
    assert "-third" in rollback["unified_diff"]
    assert "+second" in rollback["unified_diff"]
    assert "-second" in rollback["unified_diff"]
    assert "+first" in rollback["unified_diff"]
    assert service.read_memory(memory_id)["current_content"] == "first"


def test_rollback_of_rollback_is_supported_and_state_aware(
    service: MemoryService, user_event: dict[str, object]
) -> None:
    event_id = str(user_event["event_id"])
    added = add(service, event_id)
    memory_id = str(added["operation_results"][0]["memory_id"])  # type: ignore[index]
    removed = apply(service, event_id, [existing("REMOVE", memory_id, 1, event_id)])
    restoration = service.rollback(str(removed["patch_id"]))
    reversal = service.rollback(str(restoration["patch_id"]))

    assert headers(reversal["unified_diff"]) == [(f"--- memories/{memory_id}/v3", "+++ /dev/null")]
    assert "-original content" in reversal["unified_diff"]
    assert service.read_memory(memory_id)["status"] == "removed"
    assert service.patch_read(str(restoration["patch_id"]))["status"] == "rolled_back"
    assert (
        service.patch_read(str(reversal["patch_id"]))["rollback_of_patch_id"]
        == restoration["patch_id"]
    )
    assert service.doctor()["ok"] is True


def test_invariant_every_committed_effective_change_has_nonblank_diff(
    service: MemoryService, user_event: dict[str, object]
) -> None:
    event_id = str(user_event["event_id"])
    added = add(service, event_id)
    memory_id = str(added["operation_results"][0]["memory_id"])  # type: ignore[index]
    updated = apply(
        service,
        event_id,
        [existing("UPDATE", memory_id, 1, event_id, content="changed content")],
    )
    service.rollback(str(updated["patch_id"]))
    removed = apply(service, event_id, [existing("REMOVE", memory_id, 3, event_id)])
    service.rollback(str(removed["patch_id"]))

    with service.database.transaction() as conn:
        committed_diffs = [
            row[0]
            for row in conn.execute(
                "SELECT unified_diff FROM patches WHERE unified_diff IS NOT NULL"
            )
        ]
    assert len(committed_diffs) == 5
    for diff in committed_diffs:
        assert_nonblank_effective_change(diff)
