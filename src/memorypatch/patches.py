"""Server-side unified diff generation."""

from __future__ import annotations

import difflib


def unified_patch(
    memory_id: str,
    old_version: int | None,
    old_content: str | None,
    new_version: int | None,
    new_content: str | None,
) -> str:
    old_path = "/dev/null" if old_version is None else f"memories/{memory_id}/v{old_version}"
    new_path = "/dev/null" if new_version is None else f"memories/{memory_id}/v{new_version}"
    old_lines = [] if old_content is None else old_content.splitlines(keepends=True)
    new_lines = [] if new_content is None else new_content.splitlines(keepends=True)
    if old_content is not None and old_content and not old_content.endswith("\n"):
        old_lines[-1] += "\n"
    if new_content is not None and new_content and not new_content.endswith("\n"):
        new_lines[-1] += "\n"
    return "".join(
        difflib.unified_diff(
            old_lines, new_lines, fromfile=old_path, tofile=new_path, lineterm="\n"
        )
    )
