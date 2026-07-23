import pytest

from memorypatch.errors import ConflictError, PolicyError
from memorypatch.service import MemoryService


def test_event_creation_and_read(service: MemoryService) -> None:
    created = service.record_event(
        {"external_id": "turn-1", "role": "user", "content": "hello", "metadata": {"b": 2}}
    )
    read = service.get_event(str(created["event_id"]))
    assert read["content"] == "hello"
    assert read["content_hash"]
    assert read["metadata"] == {"b": 2}


def test_external_id_idempotency_and_conflict(service: MemoryService) -> None:
    value = {"external_id": "turn-1", "role": "user", "content": "same"}
    first = service.record_event(value)
    replay = service.record_event(value)
    assert replay["event_id"] == first["event_id"] and replay["idempotent"] is True
    with pytest.raises(ConflictError):
        service.record_event({**value, "content": "different"})


def test_event_limits_and_metadata(service: MemoryService) -> None:
    service.policies.max_event_characters = 3
    with pytest.raises(PolicyError):
        service.record_event({"role": "user", "content": "four"})
    service.policies.max_event_characters = 100
    service.policies.max_metadata_bytes = 5
    with pytest.raises(PolicyError):
        service.record_event({"role": "user", "content": "ok", "metadata": {"large": "value"}})
