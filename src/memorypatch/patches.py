"""Server-side unified diff generation."""

from __future__ import annotations

import difflib


def unified_patch(
    memory_id: str,
    old_version: int | None,
    old_content: str | None,
    new_version: int | None,
    new_content: str | None,
    *,
    old_status: str | None = None,
    new_status: str | None = None,
) -> str:
    old_visible = old_version is not None and old_status != "removed"
    new_visible = new_version is not None and new_status != "removed"
    effective_old_content = old_content if old_visible else None
    effective_new_content = new_content if new_visible else None
    old_path = f"memories/{memory_id}/v{old_version}" if old_visible else "/dev/null"
    new_path = f"memories/{memory_id}/v{new_version}" if new_visible else "/dev/null"
    old_lines = (
        [] if effective_old_content is None else effective_old_content.splitlines(keepends=True)
    )
    new_lines = (
        [] if effective_new_content is None else effective_new_content.splitlines(keepends=True)
    )
    if (
        effective_old_content is not None
        and effective_old_content
        and not effective_old_content.endswith("\n")
    ):
        old_lines[-1] += "\n"
    if (
        effective_new_content is not None
        and effective_new_content
        and not effective_new_content.endswith("\n")
    ):
        new_lines[-1] += "\n"
    return "".join(
        difflib.unified_diff(
            old_lines, new_lines, fromfile=old_path, tofile=new_path, lineterm="\n"
        )
    )
