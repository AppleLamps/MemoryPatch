"""Runtime construction shared by adapters."""

from __future__ import annotations

import json
import logging

from memorypatch.config import Settings, load_settings
from memorypatch.database import Database
from memorypatch.service import MemoryService


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(
            {
                "timestamp": self.formatTime(record),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            },
            separators=(",", ":"),
        )


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO), handlers=[handler], force=True
    )


def make_service(
    config_path: str | None = None, *, initialize: bool = True
) -> tuple[MemoryService, Settings]:
    settings = load_settings(config_path)
    configure_logging(settings.server.log_level)
    service = MemoryService(Database(settings.database.path), settings.policies)
    if initialize:
        service.initialize()
    return service, settings
