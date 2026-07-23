# MemoryPatch 0.1.1 release checklist

Run from the repository root in PowerShell. The second environment must install only the built wheel.

```powershell
uv venv --python 3.12 .release-venv
$env:UV_PROJECT_ENVIRONMENT = ".release-venv"
uv sync --extra dev
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest
uv build
Remove-Item Env:UV_PROJECT_ENVIRONMENT
tar -tf dist\memorypatch-0.1.1.tar.gz
python -m zipfile -l dist\memorypatch-0.1.1-py3-none-any.whl

uv venv --python 3.12 .wheel-verify-venv
uv pip install --python .wheel-verify-venv\Scripts\python.exe dist\memorypatch-0.1.1-py3-none-any.whl
$verificationRoot = New-Item -ItemType Directory -Path .\wheel-verification -Force
Set-Content -Path $verificationRoot\config.yaml -Value "database:`n  path: `"$($verificationRoot.FullName.Replace('\','/'))/memorypatch.db`""
$env:MEMORYPATCH_CONFIG = (Resolve-Path $verificationRoot\config.yaml)
.wheel-verify-venv\Scripts\memorypatch.exe init
.wheel-verify-venv\Scripts\memorypatch.exe doctor
.wheel-verify-venv\Scripts\memorypatch.exe --help
.wheel-verify-venv\Scripts\python.exe -c "import importlib.metadata; print(importlib.metadata.version('memorypatch'))"
.wheel-verify-venv\Scripts\python.exe scripts\verify_installed_wheel.py
Remove-Item Env:MEMORYPATCH_CONFIG
```

Before release, inspect both artifact listings for the package, both SQL migrations, `py.typed`, metadata,
README, license, and example configuration. Confirm that virtual environments, caches, bytecode,
databases and sidecars, local configuration, secrets, Git metadata, and internal working records are
absent. Review `git status --short --ignored` and the complete diff. Do not leave an MCP server process
running.
