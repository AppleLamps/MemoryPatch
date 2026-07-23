"""Transport-independent domain models."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Role(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"
    SYSTEM = "system"


class OperationType(StrEnum):
    ADD = "ADD"
    UPDATE = "UPDATE"
    SUPERSEDE = "SUPERSEDE"
    REMOVE = "REMOVE"
    ROLLBACK = "ROLLBACK"


class EventInput(StrictModel):
    external_id: str | None = Field(
        None,
        min_length=1,
        max_length=255,
        description="Caller identifier used for idempotent event recording.",
    )
    role: Role = Field(description="Originating conversation role; policy controls mutation use.")
    content: str = Field(description="Immutable event text cited as mutation evidence.")
    timestamp: datetime | None = Field(
        None, description="Optional source timestamp; UTC is preserved."
    )
    source: str | None = Field(None, max_length=1024, description="Optional source label or URI.")
    metadata: dict[str, Any] | None = Field(
        None, description="Optional size-bounded JSON metadata."
    )


class AddOperation(StrictModel):
    type: Literal[OperationType.ADD] = Field(description="ADD creates a new memory.")
    subject: str = Field(
        min_length=1, max_length=1000, description="Required subject for the new memory."
    )
    content: str = Field(description="Initial memory content; use only with ADD.")
    evidence_event_ids: list[str] = Field(
        description="Existing permitted event IDs; at least one is required by default policy."
    )
    reason: str = Field(min_length=1, max_length=4000, description="Why this change is useful.")
    metadata: dict[str, Any] | None = Field(
        None, description="Optional size-bounded JSON metadata."
    )


class ExistingOperation(StrictModel):
    memory_id: str = Field(
        min_length=1, description="Existing memory ID; required for non-ADD operations."
    )
    expected_version: int | None = Field(
        None,
        ge=1,
        description=(
            "Version last read by the caller; required by default policy and rejects stale writes."
        ),
    )
    evidence_event_ids: list[str] = Field(
        description="Existing permitted event IDs; at least one is required by default policy."
    )
    reason: str = Field(min_length=1, max_length=4000, description="Why this change is needed.")


class UpdateOperation(ExistingOperation):
    type: Literal[OperationType.UPDATE] = Field(
        description="UPDATE refines or expands a fact without marking its prior version obsolete."
    )
    new_content: str = Field(description="Complete replacement content for the next version.")


class SupersedeOperation(ExistingOperation):
    type: Literal[OperationType.SUPERSEDE] = Field(
        description="SUPERSEDE replaces information and records that the prior version is outdated."
    )
    new_content: str = Field(description="Complete replacement content for the next version.")


class RemoveOperation(ExistingOperation):
    type: Literal[OperationType.REMOVE] = Field(
        description="REMOVE soft-deletes the memory while preserving history."
    )


SemanticOperation = Annotated[
    AddOperation | UpdateOperation | SupersedeOperation | RemoveOperation,
    Field(discriminator="type"),
]


class ApplyRequest(StrictModel):
    operations: list[SemanticOperation] = Field(
        description=(
            "Semantic operations committed atomically. Raw SQL and caller-supplied diff text are not accepted."
        )
    )
    idempotency_key: str | None = Field(
        None,
        min_length=1,
        max_length=255,
        description="Optional replay key; reuse is valid only with an identical request payload.",
    )

    @field_validator("operations")
    @classmethod
    def nonempty(cls, value: list[SemanticOperation]) -> list[SemanticOperation]:
        if not value:
            raise ValueError("at least one operation is required")
        return value


class SearchRequest(StrictModel):
    query: str = Field(min_length=1, max_length=1000, description="SQLite FTS5 query text.")
    limit: int = Field(10, ge=1, le=100, description="Maximum results.")
    subject: str | None = Field(None, max_length=1000, description="Optional exact subject filter.")
    include_removed: bool = Field(
        False, description="Include soft-deleted memories when true; defaults to active only."
    )
