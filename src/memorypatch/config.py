"""Validated YAML configuration."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class DatabaseConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = "./memorypatch.db"


class PolicyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    require_evidence: bool = True
    allowed_evidence_roles: set[str] = {"user"}
    removal_evidence_roles: set[str] = {"user"}
    require_expected_version: bool = True
    max_operations_per_transaction: int = Field(default=10, ge=1, le=1000)
    max_memory_characters: int = Field(default=10_000, ge=1)
    max_event_characters: int = Field(default=100_000, ge=1)
    max_metadata_bytes: int = Field(default=16_384, ge=2)
    prevent_exact_duplicates: bool = True
    unique_subjects: bool = False
    allow_removal: bool = True
    allow_empty_content: bool = False


class ServerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    log_level: str = "INFO"


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    database: DatabaseConfig = DatabaseConfig()
    policies: PolicyConfig = PolicyConfig()
    server: ServerConfig = ServerConfig()


def load_settings(path: str | Path | None = None) -> Settings:
    """Load config from an explicit path or MEMORYPATCH_CONFIG; defaults are safe."""
    selected = Path(path or os.environ.get("MEMORYPATCH_CONFIG", "memorypatch.yaml"))
    if not selected.exists():
        return Settings()
    raw = yaml.safe_load(selected.read_text(encoding="utf-8")) or {}
    return Settings.model_validate(raw)
