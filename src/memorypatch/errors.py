"""Stable domain errors exposed by all adapters."""

from __future__ import annotations

from typing import Any


class MemoryPatchError(Exception):
    """Base error carrying a stable machine-readable code."""

    code = "MEMORYPATCH_ERROR"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {"code": self.code, "message": self.message, "details": self.details},
        }


class ValidationError(MemoryPatchError):
    code = "VALIDATION_ERROR"


class NotFoundError(MemoryPatchError):
    code = "NOT_FOUND"


class ConflictError(MemoryPatchError):
    code = "CONFLICT"


class VersionConflictError(ConflictError):
    code = "VERSION_CONFLICT"


class PolicyError(MemoryPatchError):
    code = "POLICY_VIOLATION"


class UnsafeRollbackError(ConflictError):
    code = "UNSAFE_ROLLBACK"
