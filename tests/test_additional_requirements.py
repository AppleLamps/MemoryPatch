import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError as PydanticValidationError
from typer.testing import CliRunner

from memorypatch.cli import app
from memorypatch.config import PolicyConfig
from memorypatch.database import Database
from memorypatch.errors import ConflictError, PolicyError, ValidationError
from memorypatch.models import ApplyRequest
from memorypatch.patches import unified_patch
from memorypatch.service import MemoryService


def operation(event_id: str, *, subject: str = "subject", content: str = "content") -> dict:
    return {
        "type": "ADD",
        "subject": subject,
        "content": content,
        "evidence_event_ids": [event_id],
        "reason": "evidence-backed reason",
    }


def test_unknown_operation_type_rejected() -> None:
    with pytest.raises(PydanticValidationError):
        ApplyRequest.model_validate({"operations": [{"type": "REWRITE"}]})


def test_empty_required_fields_rejected(service: MemoryService, user_event: dict) -> None:
    with pytest.raises(ValidationError):
        service.apply({"operations": [operation(str(user_event["event_id"]), content="")]})


def test_removal_can_be_disabled(service: MemoryService, user_event: dict) -> None:
    event_id = str(user_event["event_id"])
    memory_id = service.apply({"operations": [operation(event_id)]})["operation_results"][0][
        "memory_id"
    ]
    service.policies.allow_removal = False
    with pytest.raises(PolicyError):
        service.apply(
            {
                "operations": [
                    {
                        "type": "REMOVE",
                        "memory_id": memory_id,
                        "expected_version": 1,
                        "evidence_event_ids": [event_id],
                        "reason": "disabled",
                    }
                ]
            }
        )


def test_removal_has_separate_role_policy(tmp_path: Path) -> None:
    policy = PolicyConfig(
        allowed_evidence_roles={"user", "assistant"}, removal_evidence_roles={"user"}
    )
    service = MemoryService(Database(tmp_path / "roles.db"), policy)
    service.initialize()
    user = service.record_event({"role": "user", "content": "fact"})
    assistant = service.record_event({"role": "assistant", "content": "retract"})
    memory_id = service.apply({"operations": [operation(str(user["event_id"]))]})[
        "operation_results"
    ][0]["memory_id"]
    with pytest.raises(PolicyError):
        service.apply(
            {
                "operations": [
                    {
                        "type": "REMOVE",
                        "memory_id": memory_id,
                        "expected_version": 1,
                        "evidence_event_ids": [assistant["event_id"]],
                        "reason": "not permitted",
                    }
                ]
            }
        )


def test_unique_subject_policy(tmp_path: Path) -> None:
    service = MemoryService(Database(tmp_path / "unique.db"), PolicyConfig(unique_subjects=True))
    service.initialize()
    event = service.record_event({"role": "user", "content": "facts"})
    service.apply({"operations": [operation(str(event["event_id"]), content="one")]})
    with pytest.raises(ConflictError):
        service.apply({"operations": [operation(str(event["event_id"]), content="two")]})


def test_expected_version_policy_can_be_relaxed(tmp_path: Path) -> None:
    service = MemoryService(
        Database(tmp_path / "versions.db"), PolicyConfig(require_expected_version=False)
    )
    service.initialize()
    event = service.record_event({"role": "user", "content": "facts"})
    memory_id = service.apply({"operations": [operation(str(event["event_id"]))]})[
        "operation_results"
    ][0]["memory_id"]
    result = service.apply(
        {
            "operations": [
                {
                    "type": "UPDATE",
                    "memory_id": memory_id,
                    "new_content": "new",
                    "evidence_event_ids": [event["event_id"]],
                    "reason": "trusted no-CAS mode",
                }
            ]
        }
    )
    assert result["operation_results"][0]["new_version"] == 2


def test_search_subject_filter_and_limit(service: MemoryService, user_event: dict) -> None:
    event_id = str(user_event["event_id"])
    service.apply(
        {
            "operations": [
                operation(event_id, subject="alpha", content="shared token one"),
                operation(event_id, subject="beta", content="shared token two"),
            ]
        }
    )
    assert len(service.search({"query": "shared", "limit": 1})) == 1
    assert service.search({"query": "shared", "subject": "beta"})[0]["subject"] == "beta"


def test_patch_read_includes_evidence(service: MemoryService, user_event: dict) -> None:
    result = service.apply({"operations": [operation(str(user_event["event_id"]))]})
    patch = service.patch_read(result["patch_id"])
    assert patch["operations"][0]["evidence_event_ids"] == [user_event["event_id"]]
    assert patch["request_hash"] and patch["unified_diff"]


def test_empty_database_migration_is_repeatable(tmp_path: Path) -> None:
    database = Database(tmp_path / "migrate.db")
    database.migrate()
    database.migrate()
    with database.transaction() as conn:
        assert [row[0] for row in conn.execute("SELECT version FROM schema_migrations")] == [1, 2]


def test_content_hash_is_content_only(service: MemoryService) -> None:
    first = service.record_event({"role": "user", "content": "same", "source": "a"})
    second = service.record_event({"role": "user", "content": "same", "source": "b"})
    assert first["content_hash"] == second["content_hash"]


def test_policy_defaults_match_documented_safety_profile() -> None:
    policy = PolicyConfig()
    assert policy.require_evidence and policy.require_expected_version
    assert policy.allowed_evidence_roles == {"user"}
    assert policy.max_operations_per_transaction == 10


def test_multi_step_same_memory_patch_can_rollback(
    service: MemoryService, user_event: dict
) -> None:
    event_id = str(user_event["event_id"])
    added = service.apply({"operations": [operation(event_id)]})
    memory_id = added["operation_results"][0]["memory_id"]
    chained = service.apply(
        {
            "operations": [
                {
                    "type": "UPDATE",
                    "memory_id": memory_id,
                    "expected_version": 1,
                    "new_content": "second",
                    "evidence_event_ids": [event_id],
                    "reason": "step one",
                },
                {
                    "type": "SUPERSEDE",
                    "memory_id": memory_id,
                    "expected_version": 2,
                    "new_content": "third",
                    "evidence_event_ids": [event_id],
                    "reason": "step two",
                },
            ]
        }
    )
    service.rollback(chained["patch_id"])
    memory = service.read_memory(memory_id)
    assert memory["current_content"] == "content"
    assert memory["current_version"] == 5


def test_export_contains_audit_tables(service: MemoryService, user_event: dict) -> None:
    service.apply({"operations": [operation(str(user_event["event_id"]))]})
    exported = service.export()
    assert set(exported) == {
        "events",
        "memories",
        "memory_versions",
        "patches",
        "patch_operations",
        "evidence_links",
    }


def test_cli_patch_rollback(tmp_path: Path) -> None:
    database_path = tmp_path / "cli.db"
    config = tmp_path / "config.yaml"
    config.write_text(f'database:\n  path: "{database_path.as_posix()}"\n', encoding="utf-8")
    service = MemoryService(Database(database_path))
    service.initialize()
    event = service.record_event({"role": "user", "content": "fact"})
    patch = service.apply({"operations": [operation(str(event["event_id"]))]})
    result = CliRunner().invoke(
        app, ["patch", "rollback", patch["patch_id"], "--config", str(config)]
    )
    assert result.exit_code == 0
    assert json.loads(result.stdout)["rollback_of_patch_id"] == patch["patch_id"]


@given(old=st.text(max_size=100), new=st.text(max_size=100))
def test_unified_patch_property_never_uses_unsupplied_paths(old: str, new: str) -> None:
    patch = unified_patch("mem_fixed", 7, old, 8, new)
    assert patch.startswith("--- memories/mem_fixed/v7\n+++ memories/mem_fixed/v8\n") or patch == ""
    if patch:
        header = patch.splitlines()[:2]
        assert header == ["--- memories/mem_fixed/v7", "+++ memories/mem_fixed/v8"]


def test_content_boundaries_and_whitespace_behavior(
    service: MemoryService, user_event: dict
) -> None:
    event_id = str(user_event["event_id"])
    service.policies.max_memory_characters = 3
    exact = service.apply(
        {
            "operations": [
                {
                    "type": "ADD",
                    "subject": "exact boundary",
                    "content": "abc",
                    "evidence_event_ids": [event_id],
                    "reason": "boundary",
                }
            ]
        }
    )
    assert exact["ok"] is True
    with pytest.raises(PolicyError):
        service.apply(
            {
                "operations": [
                    {
                        "type": "ADD",
                        "subject": "over boundary",
                        "content": "abcd",
                        "evidence_event_ids": [event_id],
                        "reason": "boundary",
                    }
                ]
            }
        )
    # Version one rejects the empty string but preserves non-empty whitespace verbatim.
    whitespace = service.apply(
        {
            "operations": [
                {
                    "type": "ADD",
                    "subject": "whitespace",
                    "content": " ",
                    "evidence_event_ids": [event_id],
                    "reason": "documented boundary",
                }
            ]
        }
    )
    assert (
        service.read_memory(whitespace["operation_results"][0]["memory_id"])["current_content"]
        == " "
    )


def test_event_exact_maximum_length(service: MemoryService) -> None:
    service.policies.max_event_characters = 3
    assert service.record_event({"role": "user", "content": "abc"})["content"] == "abc"
    with pytest.raises(PolicyError):
        service.record_event({"role": "user", "content": "abcd"})
