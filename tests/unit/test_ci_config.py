"""Guards for the dependency split and the CI workflow (P09, #17, #26).

These are plain text checks (no YAML parser is a project dependency), so they
catch the regressions that matter: an unpinned requirement, test tools leaking
back into the runtime file, or the workflow losing one of its checks.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "requirements.txt"
DEV = ROOT / "requirements-dev.txt"
CI = ROOT / ".github" / "workflows" / "ci.yml"

# name, optional [extras], ==, version
PINNED = re.compile(r"^[A-Za-z0-9._-]+(\[[A-Za-z0-9_,-]+\])?==[0-9][A-Za-z0-9.+!-]*$")


def _requirement_lines(path: Path) -> list[str]:
    lines = []
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            lines.append(line)
    return lines


def _names(lines: list[str]) -> set[str]:
    return {re.split(r"[\[=]", line, 1)[0].lower() for line in lines if not line.startswith("-")}


@pytest.mark.parametrize("path", [RUNTIME, DEV], ids=["runtime", "dev"])
def test_every_requirement_is_pinned_exactly(path):
    for line in _requirement_lines(path):
        if line.startswith("-r "):
            continue
        assert PINNED.match(line), f"{path.name}: '{line}' is not pinned with =="


def test_runtime_requirements_exclude_test_tools():
    names = _names(_requirement_lines(RUNTIME))
    assert {"fastapi", "uvicorn", "ortools", "pydantic", "python-multipart"} <= names
    assert not names & {"pytest", "httpx"}


def test_dev_requirements_include_runtime_and_test_tools():
    lines = _requirement_lines(DEV)
    assert "-r requirements.txt" in lines
    assert {"pytest", "httpx"} <= _names(lines)


def test_ci_workflow_runs_backend_and_frontend_checks():
    text = CI.read_text()
    # Triggers: every push and every PR.
    assert re.search(r"^on:\s*\n(\s+.*\n)*?\s+push:", text, re.M)
    assert re.search(r"^\s+pull_request:", text, re.M)
    # Backend job.
    assert re.search(r"^  backend:", text, re.M)
    assert 'python-version: "3.11"' in text
    assert "cache: pip" in text
    assert "pip install -r requirements-dev.txt" in text
    assert "python -m pytest -q" in text
    # Frontend job.
    assert re.search(r"^  frontend:", text, re.M)
    assert 'node-version: "22"' in text
    assert "working-directory: frontend" in text
    for step in ("npm ci", "npx tsc -b", "npx oxlint", "npx vite build"):
        assert f"run: {step}" in text, step
