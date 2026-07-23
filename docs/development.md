# Development

Use Python 3.12+ and `uv sync --extra dev`. Run `uv run ruff format .`, `uv run ruff check .`, `uv run mypy`, and `uv run pytest`. Tests create isolated temporary databases and must not depend on ordering. Add schema changes as numbered SQL migrations; never replace migrations already released. Preserve stable error codes and adapter independence.

For a release, follow `RELEASE_CHECKLIST.md`. Build both artifacts, inspect their contents, install the
wheel (not an editable checkout) into a second fresh environment, exercise the official-client stdio MCP
smoke workflow, run doctor, and scan repository and artifacts for placeholders and secrets.
