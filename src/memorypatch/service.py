"""Deterministic application service and policy enforcement."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC
from typing import Any, cast

from pydantic import TypeAdapter
from pydantic import ValidationError as PydanticValidationError

from memorypatch.config import PolicyConfig
from memorypatch.database import Database
from memorypatch.errors import (
    ConflictError,
    MemoryPatchError,
    NotFoundError,
    PolicyError,
    UnsafeRollbackError,
    ValidationError,
    VersionConflictError,
)
from memorypatch.models import (
    AddOperation,
    ApplyRequest,
    EventInput,
    OperationType,
    RemoveOperation,
    SearchRequest,
    SupersedeOperation,
    UpdateOperation,
)
from memorypatch.patches import unified_patch
from memorypatch.util import canonical_json, new_id, stable_hash, utc_now

_JSON = dict[str, Any]


class MemoryService:
    """Model-independent memory behavior with no MCP dependency."""

    def __init__(self, database: Database, policies: PolicyConfig | None = None) -> None:
        self.database = database
        self.policies = policies or PolicyConfig()

    def initialize(self) -> None:
        self.database.migrate()

    def record_event(self, value: EventInput | _JSON) -> _JSON:
        event = self._parse(EventInput, value)
        self._validate_text(event.content, "event content", self.policies.max_event_characters)
        metadata_json = self._metadata(event.metadata)
        source_timestamp = None
        if event.timestamp:
            timestamp = (
                event.timestamp.replace(tzinfo=UTC)
                if event.timestamp.tzinfo is None
                else event.timestamp.astimezone(UTC)
            )
            source_timestamp = timestamp.isoformat()
        event_hash = stable_hash(
            {
                "role": event.role.value,
                "content": event.content,
                "timestamp": source_timestamp,
                "source": event.source,
                "metadata": event.metadata,
            }
        )
        with self.database.transaction(immediate=True) as conn:
            if event.external_id:
                existing = conn.execute(
                    "SELECT * FROM events WHERE external_id = ?", (event.external_id,)
                ).fetchone()
                if existing:
                    existing_event_hash = existing["event_hash"] or stable_hash(
                        {
                            "role": existing["role"],
                            "content": existing["content"],
                            "timestamp": existing["source_timestamp"],
                            "source": existing["source"],
                            "metadata": json.loads(existing["metadata_json"])
                            if existing["metadata_json"]
                            else None,
                        }
                    )
                    if existing_event_hash != event_hash:
                        raise ConflictError(
                            "external event ID already refers to different event data",
                            details={"external_id": event.external_id},
                        )
                    if existing["event_hash"] is None:
                        conn.execute(
                            "UPDATE events SET event_hash = ? WHERE event_id = ?",
                            (event_hash, existing["event_id"]),
                        )
                        existing = conn.execute(
                            "SELECT * FROM events WHERE event_id = ?", (existing["event_id"],)
                        ).fetchone()
                    return self._event_row(existing, idempotent=True)
            event_id, created_at = new_id("evt"), utc_now()
            conn.execute(
                "INSERT INTO events(event_id, external_id, role, content, source_timestamp, "
                "content_hash, source, metadata_json, created_at, event_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event_id,
                    event.external_id,
                    event.role.value,
                    event.content,
                    source_timestamp,
                    stable_hash(event.content),
                    event.source,
                    metadata_json,
                    created_at,
                    event_hash,
                ),
            )
            row = conn.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
            return self._event_row(row, idempotent=False)

    def get_event(self, event_id: str) -> _JSON:
        with self.database.transaction() as conn:
            row = conn.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
            if not row:
                raise NotFoundError("event not found", details={"event_id": event_id})
            return self._event_row(row)

    def apply(self, value: ApplyRequest | _JSON) -> _JSON:
        request = self._parse(ApplyRequest, value)
        if len(request.operations) > self.policies.max_operations_per_transaction:
            raise PolicyError(
                "too many operations",
                details={"maximum": self.policies.max_operations_per_transaction},
            )
        request_payload = request.model_dump(mode="json", exclude_none=False)
        request_hash = stable_hash(request_payload)
        with self.database.transaction(immediate=True) as conn:
            if request.idempotency_key:
                prior = conn.execute(
                    "SELECT * FROM idempotency_records WHERE idempotency_key = ?",
                    (request.idempotency_key,),
                ).fetchone()
                if prior:
                    if prior["request_hash"] != request_hash:
                        raise ConflictError(
                            "idempotency key was used with a different request",
                            details={"idempotency_key": request.idempotency_key},
                        )
                    result = cast(_JSON, json.loads(prior["response_json"]))
                    result["idempotent"] = True
                    return result

            patch_id, committed_at = new_id("patch"), utc_now()
            results: list[_JSON] = []
            diff_parts: list[str] = []
            pending: list[tuple[str, int, str, int | None, int, str, list[str]]] = []
            conn.execute(
                "INSERT INTO patches VALUES (?, ?, 'committed', ?, '', ?, NULL, NULL)",
                (patch_id, request.idempotency_key, request_hash, committed_at),
            )
            for index, operation in enumerate(request.operations):
                evidence = self._validate_evidence(
                    conn, operation.evidence_event_ids, operation.type
                )
                if isinstance(operation, AddOperation):
                    result, diff = self._apply_add(conn, patch_id, committed_at, operation)
                    prior_version = None
                else:
                    result, diff, prior_version = self._apply_existing(
                        conn, patch_id, committed_at, operation
                    )
                operation_id = new_id("op")
                conn.execute(
                    "INSERT INTO patch_operations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        operation_id,
                        patch_id,
                        index,
                        operation.type.value,
                        result["memory_id"],
                        prior_version,
                        result["new_version"],
                        operation.reason,
                    ),
                )
                for event_id in evidence:
                    conn.execute(
                        "INSERT INTO evidence_links(operation_id, event_id) VALUES (?, ?)",
                        (operation_id, event_id),
                    )
                result["evidence_event_ids"] = evidence
                results.append(result)
                diff_parts.append(diff)
                pending.append(
                    (
                        operation_id,
                        index,
                        operation.type.value,
                        prior_version,
                        result["new_version"],
                        result["memory_id"],
                        evidence,
                    )
                )
            combined_diff = "\n".join(part.rstrip("\n") for part in diff_parts) + "\n"
            conn.execute(
                "UPDATE patches SET unified_diff = ? WHERE patch_id = ?", (combined_diff, patch_id)
            )
            response: _JSON = {
                "ok": True,
                "patch_id": patch_id,
                "operation_results": results,
                "unified_diff": combined_diff,
                "commit_timestamp": committed_at,
                "idempotent": False,
            }
            if request.idempotency_key:
                conn.execute(
                    "INSERT INTO idempotency_records VALUES (?, ?, ?, ?, ?)",
                    (
                        request.idempotency_key,
                        request_hash,
                        patch_id,
                        canonical_json(response),
                        committed_at,
                    ),
                )
            return response

    def _apply_add(
        self, conn: sqlite3.Connection, patch_id: str, timestamp: str, operation: AddOperation
    ) -> tuple[_JSON, str]:
        self._validate_text(
            operation.content, "memory content", self.policies.max_memory_characters
        )
        metadata_json = self._metadata(operation.metadata)
        if self.policies.prevent_exact_duplicates:
            duplicate = conn.execute(
                "SELECT memory_id FROM memories WHERE status = 'active' AND current_content = ?",
                (operation.content,),
            ).fetchone()
            if duplicate:
                raise ConflictError(
                    "exact duplicate active memory", details={"memory_id": duplicate[0]}
                )
        if self.policies.unique_subjects:
            duplicate = conn.execute(
                "SELECT memory_id FROM memories WHERE status = 'active' AND subject = ?",
                (operation.subject,),
            ).fetchone()
            if duplicate:
                raise ConflictError(
                    "active memory subject already exists", details={"memory_id": duplicate[0]}
                )
        memory_id = new_id("mem")
        conn.execute(
            "INSERT INTO memories VALUES (?, ?, ?, 1, 'active', ?, ?, ?)",
            (memory_id, operation.subject, operation.content, metadata_json, timestamp, timestamp),
        )
        self._insert_version(
            conn, memory_id, 1, operation.content, "ADD", patch_id, timestamp, "active"
        )
        self._sync_fts(conn, memory_id)
        return {
            "memory_id": memory_id,
            "operation": "ADD",
            "new_version": 1,
            "status": "active",
        }, unified_patch(
            memory_id,
            None,
            None,
            1,
            operation.content,
            old_status=None,
            new_status="active",
        )

    def _apply_existing(
        self,
        conn: sqlite3.Connection,
        patch_id: str,
        timestamp: str,
        operation: UpdateOperation | SupersedeOperation | RemoveOperation,
    ) -> tuple[_JSON, str, int]:
        row = conn.execute(
            "SELECT * FROM memories WHERE memory_id = ?", (operation.memory_id,)
        ).fetchone()
        if not row:
            raise NotFoundError("memory not found", details={"memory_id": operation.memory_id})
        if row["status"] == "removed":
            raise ConflictError(
                "removed memory cannot be mutated", details={"memory_id": operation.memory_id}
            )
        if self.policies.require_expected_version and operation.expected_version is None:
            raise PolicyError(
                "expected_version is required",
                details={"memory_id": operation.memory_id},
            )
        if (
            operation.expected_version is not None
            and operation.expected_version != row["current_version"]
        ):
            raise VersionConflictError(
                "expected version is stale",
                details={
                    "memory_id": operation.memory_id,
                    "expected_version": operation.expected_version,
                    "current_version": row["current_version"],
                    "current_content": row["current_content"],
                },
            )
        old_version, old_content = int(row["current_version"]), str(row["current_content"])
        new_version = old_version + 1
        if isinstance(operation, RemoveOperation):
            if not self.policies.allow_removal:
                raise PolicyError("removal is disabled")
            new_content, status = old_content, "removed"
            diff = unified_patch(
                operation.memory_id,
                old_version,
                old_content,
                new_version,
                new_content,
                old_status="active",
                new_status="removed",
            )
        else:
            typed = cast(UpdateOperation, operation)
            self._validate_text(
                typed.new_content, "memory content", self.policies.max_memory_characters
            )
            if typed.new_content == old_content:
                raise ConflictError("operation does not change memory content")
            new_content, status = typed.new_content, "active"
            diff = unified_patch(
                operation.memory_id,
                old_version,
                old_content,
                new_version,
                new_content,
                old_status="active",
                new_status="active",
            )
        conn.execute(
            "UPDATE memories SET current_content = ?, current_version = ?, status = ?, updated_at = ? WHERE memory_id = ?",
            (new_content, new_version, status, timestamp, operation.memory_id),
        )
        self._insert_version(
            conn,
            operation.memory_id,
            new_version,
            new_content,
            operation.type.value,
            patch_id,
            timestamp,
            status,
        )
        self._sync_fts(conn, operation.memory_id)
        return (
            {
                "memory_id": operation.memory_id,
                "operation": operation.type.value,
                "new_version": new_version,
                "status": status,
            },
            diff,
            old_version,
        )

    def _validate_evidence(
        self, conn: sqlite3.Connection, event_ids: list[str], operation_type: OperationType
    ) -> list[str]:
        unique_ids = list(dict.fromkeys(event_ids))
        if self.policies.require_evidence and not unique_ids:
            raise PolicyError("evidence is required", details={"code": "MISSING_EVIDENCE"})
        allowed = (
            self.policies.removal_evidence_roles
            if operation_type == OperationType.REMOVE
            else self.policies.allowed_evidence_roles
        )
        for event_id in unique_ids:
            row = conn.execute("SELECT role FROM events WHERE event_id = ?", (event_id,)).fetchone()
            if not row:
                raise NotFoundError(
                    "evidence event not found",
                    details={"event_id": event_id, "code": "UNKNOWN_EVIDENCE"},
                )
            if row["role"] not in allowed:
                raise PolicyError(
                    "evidence role is not allowed",
                    details={
                        "event_id": event_id,
                        "role": row["role"],
                        "code": "DISALLOWED_EVIDENCE_ROLE",
                    },
                )
        return unique_ids

    def read_memory(self, memory_id: str, *, include_history: bool = False) -> _JSON:
        with self.database.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM memories WHERE memory_id = ?", (memory_id,)
            ).fetchone()
            if not row:
                raise NotFoundError("memory not found", details={"memory_id": memory_id})
            result = self._memory_row(row)
            if include_history:
                result["history"] = self._history_rows(conn, memory_id)
            return result

    def history(self, memory_id: str) -> _JSON:
        with self.database.transaction() as conn:
            if not conn.execute(
                "SELECT 1 FROM memories WHERE memory_id = ?", (memory_id,)
            ).fetchone():
                raise NotFoundError("memory not found", details={"memory_id": memory_id})
            return {"memory_id": memory_id, "versions": self._history_rows(conn, memory_id)}

    def search(self, value: SearchRequest | _JSON) -> list[_JSON]:
        request = self._parse(SearchRequest, value)
        sql = "SELECT m.*, bm25(memory_fts) AS score FROM memory_fts JOIN memories m USING(memory_id) WHERE memory_fts MATCH ?"
        params: list[Any] = [request.query]
        if request.subject:
            sql += " AND m.subject = ?"
            params.append(request.subject)
        if not request.include_removed:
            sql += " AND m.status = 'active'"
        sql += " ORDER BY score, m.memory_id LIMIT ?"
        params.append(request.limit)
        try:
            with self.database.transaction() as conn:
                return [
                    {
                        "memory_id": row["memory_id"],
                        "subject": row["subject"],
                        "current_content": row["current_content"],
                        "current_version": row["current_version"],
                        "status": row["status"],
                        "relevance_score": row["score"],
                        "updated_at": row["updated_at"],
                    }
                    for row in conn.execute(sql, params)
                ]
        except sqlite3.OperationalError as exc:
            raise ValidationError(
                "invalid full-text query", details={"query": request.query}
            ) from exc

    def patch_read(self, patch_id: str) -> _JSON:
        with self.database.transaction() as conn:
            patch = conn.execute("SELECT * FROM patches WHERE patch_id = ?", (patch_id,)).fetchone()
            if not patch:
                raise NotFoundError("patch not found", details={"patch_id": patch_id})
            operations = []
            for row in conn.execute(
                "SELECT * FROM patch_operations WHERE patch_id = ? ORDER BY operation_index",
                (patch_id,),
            ):
                item = dict(row)
                item["evidence_event_ids"] = [
                    r[0]
                    for r in conn.execute(
                        "SELECT event_id FROM evidence_links WHERE operation_id = ? ORDER BY event_id",
                        (row["operation_id"],),
                    )
                ]
                operations.append(item)
            result = dict(patch)
            result["operations"] = operations
            return result

    def rollback(self, patch_id: str) -> _JSON:
        with self.database.transaction(immediate=True) as conn:
            target = conn.execute(
                "SELECT * FROM patches WHERE patch_id = ?", (patch_id,)
            ).fetchone()
            if not target:
                raise NotFoundError("patch not found", details={"patch_id": patch_id})
            if target["status"] != "committed" or target["rolled_back_by_patch_id"]:
                raise UnsafeRollbackError(
                    "patch is not eligible for rollback", details={"patch_id": patch_id}
                )
            operations = list(
                conn.execute(
                    "SELECT * FROM patch_operations WHERE patch_id = ? ORDER BY operation_index",
                    (patch_id,),
                )
            )
            final_versions: dict[str, int] = {}
            for op in operations:
                final_versions[op["memory_id"]] = max(
                    final_versions.get(op["memory_id"], 0), int(op["new_version"])
                )
            for memory_id, final_version in final_versions.items():
                current = conn.execute(
                    "SELECT current_version FROM memories WHERE memory_id = ?", (memory_id,)
                ).fetchone()
                if not current or current[0] != final_version:
                    raise UnsafeRollbackError(
                        "later changes make direct reversal ambiguous",
                        details={
                            "memory_id": memory_id,
                            "patch_version": final_version,
                            "current_version": current[0] if current else None,
                        },
                    )
            rollback_id, timestamp = new_id("patch"), utc_now()
            diffs: list[str] = []
            conn.execute(
                "INSERT INTO patches VALUES (?, NULL, 'committed', ?, '', ?, ?, NULL)",
                (rollback_id, stable_hash({"rollback_of": patch_id}), timestamp, patch_id),
            )
            results = []
            for index, op in enumerate(reversed(operations)):
                memory = conn.execute(
                    "SELECT * FROM memories WHERE memory_id = ?", (op["memory_id"],)
                ).fetchone()
                written_version = int(memory["current_version"])
                new_version = written_version + 1
                if op["prior_version"] is None:
                    restored_content, restored_status = str(memory["current_content"]), "removed"
                    diffs.append(
                        unified_patch(
                            op["memory_id"],
                            written_version,
                            memory["current_content"],
                            new_version,
                            restored_content,
                            old_status=memory["status"],
                            new_status=restored_status,
                        )
                    )
                else:
                    prior = conn.execute(
                        "SELECT content, status FROM memory_versions WHERE memory_id = ? AND version = ?",
                        (op["memory_id"], op["prior_version"]),
                    ).fetchone()
                    restored_content, restored_status = prior["content"], prior["status"]
                    diffs.append(
                        unified_patch(
                            op["memory_id"],
                            written_version,
                            memory["current_content"],
                            new_version,
                            restored_content,
                            old_status=memory["status"],
                            new_status=restored_status,
                        )
                    )
                conn.execute(
                    "UPDATE memories SET current_content=?, current_version=?, status=?, updated_at=? WHERE memory_id=?",
                    (restored_content, new_version, restored_status, timestamp, op["memory_id"]),
                )
                self._insert_version(
                    conn,
                    op["memory_id"],
                    new_version,
                    restored_content,
                    "ROLLBACK",
                    rollback_id,
                    timestamp,
                    restored_status,
                )
                conn.execute(
                    "INSERT INTO patch_operations VALUES (?, ?, ?, 'ROLLBACK', ?, ?, ?, ?)",
                    (
                        new_id("op"),
                        rollback_id,
                        index,
                        op["memory_id"],
                        written_version,
                        new_version,
                        f"Rollback patch {patch_id}",
                    ),
                )
                self._sync_fts(conn, op["memory_id"])
                results.append(
                    {
                        "memory_id": op["memory_id"],
                        "new_version": new_version,
                        "status": restored_status,
                    }
                )
            combined = "\n".join(part.rstrip("\n") for part in diffs) + "\n"
            conn.execute(
                "UPDATE patches SET unified_diff=? WHERE patch_id=?", (combined, rollback_id)
            )
            conn.execute(
                "UPDATE patches SET status='rolled_back', rolled_back_by_patch_id=? WHERE patch_id=?",
                (rollback_id, patch_id),
            )
            return {
                "ok": True,
                "patch_id": rollback_id,
                "rollback_of_patch_id": patch_id,
                "operation_results": results,
                "unified_diff": combined,
                "commit_timestamp": timestamp,
            }

    def export(self) -> _JSON:
        with self.database.transaction() as conn:
            return {
                table: [dict(row) for row in conn.execute(f"SELECT * FROM {table}")]
                for table in (
                    "events",
                    "memories",
                    "memory_versions",
                    "patches",
                    "patch_operations",
                    "evidence_links",
                )
            }

    def doctor(self) -> _JSON:
        checks: list[_JSON] = []
        try:
            with self.database.transaction() as conn:
                checks.append(
                    {"name": "database_access", "ok": conn.execute("SELECT 1").fetchone()[0] == 1}
                )
                checks.append(
                    {
                        "name": "schema_version",
                        "ok": conn.execute("SELECT max(version) FROM schema_migrations").fetchone()[
                            0
                        ]
                        == 2,
                    }
                )
                options = {row[0] for row in conn.execute("PRAGMA compile_options")}
                checks.append({"name": "fts5_available", "ok": "ENABLE_FTS5" in options})
                checks.append(
                    {
                        "name": "foreign_keys",
                        "ok": conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1,
                    }
                )
                expected = conn.execute("SELECT count(*) FROM memories").fetchone()[0]
                actual = conn.execute("SELECT count(*) FROM memory_fts").fetchone()[0]
                mismatched = conn.execute(
                    "SELECT count(*) FROM memories m JOIN memory_fts f USING(memory_id) "
                    "WHERE m.subject <> f.subject OR m.current_content <> f.content "
                    "OR m.status <> f.status"
                ).fetchone()[0]
                checks.append(
                    {
                        "name": "fts_consistency",
                        "ok": expected == actual and mismatched == 0,
                        "expected": expected,
                        "actual": actual,
                        "mismatched": mismatched,
                    }
                )
                orphan_evidence = conn.execute(
                    "SELECT count(*) FROM evidence_links e LEFT JOIN events v ON v.event_id=e.event_id WHERE v.event_id IS NULL"
                ).fetchone()[0]
                checks.append(
                    {
                        "name": "orphaned_evidence",
                        "ok": orphan_evidence == 0,
                        "count": orphan_evidence,
                    }
                )
                bad_current = conn.execute(
                    "SELECT count(*) FROM memories m LEFT JOIN memory_versions v ON v.memory_id=m.memory_id AND v.version=m.current_version WHERE v.memory_id IS NULL OR v.content<>m.current_content OR v.status<>m.status"
                ).fetchone()[0]
                checks.append(
                    {
                        "name": "current_version_consistency",
                        "ok": bad_current == 0,
                        "count": bad_current,
                    }
                )
                bad_patches = conn.execute(
                    "SELECT count(*) FROM memory_versions v LEFT JOIN patches p ON p.patch_id=v.patch_id WHERE p.patch_id IS NULL"
                ).fetchone()[0]
                checks.append(
                    {
                        "name": "patch_history_consistency",
                        "ok": bad_patches == 0,
                        "count": bad_patches,
                    }
                )
        except sqlite3.Error as exc:
            checks.append({"name": "database_access", "ok": False, "error": str(exc)})
        return {"ok": all(item["ok"] for item in checks), "checks": checks}

    def _insert_version(
        self,
        conn: sqlite3.Connection,
        memory_id: str,
        version: int,
        content: str,
        operation: str,
        patch_id: str,
        timestamp: str,
        status: str,
    ) -> None:
        conn.execute(
            "INSERT INTO memory_versions VALUES (?, ?, ?, ?, ?, ?, ?)",
            (memory_id, version, content, operation, patch_id, timestamp, status),
        )

    def _sync_fts(self, conn: sqlite3.Connection, memory_id: str) -> None:
        conn.execute("DELETE FROM memory_fts WHERE memory_id = ?", (memory_id,))
        row = conn.execute(
            "SELECT memory_id, subject, current_content, status FROM memories WHERE memory_id = ?",
            (memory_id,),
        ).fetchone()
        conn.execute(
            "INSERT INTO memory_fts(memory_id, subject, content, status) VALUES (?, ?, ?, ?)",
            tuple(row),
        )

    def _history_rows(self, conn: sqlite3.Connection, memory_id: str) -> list[_JSON]:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM memory_versions WHERE memory_id = ? ORDER BY version", (memory_id,)
            )
        ]

    @staticmethod
    def _event_row(row: sqlite3.Row, *, idempotent: bool = False) -> _JSON:
        result = dict(row)
        result["metadata"] = (
            json.loads(result.pop("metadata_json")) if result["metadata_json"] else None
        )
        result["idempotent"] = idempotent
        return result

    @staticmethod
    def _memory_row(row: sqlite3.Row) -> _JSON:
        result = dict(row)
        result["metadata"] = (
            json.loads(result.pop("metadata_json")) if result["metadata_json"] else None
        )
        return result

    def _metadata(self, value: dict[str, Any] | None) -> str | None:
        if value is None:
            return None
        encoded = canonical_json(value)
        if len(encoded.encode()) > self.policies.max_metadata_bytes:
            raise PolicyError(
                "metadata exceeds configured byte limit",
                details={"maximum_bytes": self.policies.max_metadata_bytes},
            )
        return encoded

    def _validate_text(self, value: str, name: str, maximum: int) -> None:
        if not value and not self.policies.allow_empty_content:
            raise ValidationError(f"{name} must not be empty")
        if len(value) > maximum:
            raise PolicyError(
                f"{name} exceeds configured character limit", details={"maximum": maximum}
            )

    @staticmethod
    def _parse(model: type[Any], value: Any) -> Any:
        if isinstance(value, model):
            return value
        try:
            return TypeAdapter(model).validate_python(value)
        except PydanticValidationError as exc:
            raise ValidationError(
                "request schema validation failed",
                details={"errors": exc.errors(include_url=False)},
            ) from exc


def safe_call(function: Any, *args: Any, **kwargs: Any) -> Any:
    """Adapter helper returning stable error envelopes without swallowing unexpected bugs."""
    try:
        return function(*args, **kwargs)
    except MemoryPatchError as exc:
        return exc.as_dict()
