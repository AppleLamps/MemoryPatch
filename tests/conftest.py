from pathlib import Path

import pytest

from memorypatch.config import PolicyConfig
from memorypatch.database import Database
from memorypatch.service import MemoryService


@pytest.fixture
def service(tmp_path: Path) -> MemoryService:
    instance = MemoryService(Database(tmp_path / "test.db"))
    instance.initialize()
    return instance


@pytest.fixture
def user_event(service: MemoryService) -> dict[str, object]:
    return service.record_event(
        {"role": "user", "content": "Zephyr Finch currently uses PostgreSQL."}
    )


@pytest.fixture
def permissive_service(tmp_path: Path) -> MemoryService:
    policy = PolicyConfig(allowed_evidence_roles={"user", "assistant", "tool", "system"})
    instance = MemoryService(Database(tmp_path / "permissive.db"), policy)
    instance.initialize()
    return instance
