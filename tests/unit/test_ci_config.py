"""Guards for the dependency split and the CI workflow (P09, #17, #26, P28b).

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
    assert not names & {"pytest", "pytest-xdist", "httpx"}


def test_dev_requirements_include_runtime_and_test_tools():
    lines = _requirement_lines(DEV)
    assert "-r requirements.txt" in lines
    assert {"pytest", "pytest-xdist", "httpx"} <= _names(lines)
    # CI selects tests by these markers (P23).
    ini = (ROOT / "pytest.ini").read_text()
    for marker in ("slow:", "serial:"):
        assert re.search(rf"^\s+{marker}", ini, re.M), marker


def _job(text: str, name: str) -> str:
    """The text of one top-level job in ci.yml (up to the next job)."""
    match = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)", text, re.M | re.S)
    assert match, f"job {name!r} missing from ci.yml"
    return match.group(1)


def test_ci_workflow_runs_backend_and_frontend_checks():
    text = CI.read_text()
    # Triggers (P23): every PR, pushes to main, nightly, and manual runs.
    assert re.search(r"^on:\s*\n(\s+.*\n)*?\s+push:\n\s+branches: \[main\]", text, re.M)
    assert re.search(r"^\s+pull_request:", text, re.M)
    assert re.search(r"^\s+schedule:\n\s+- cron: ", text, re.M)
    assert re.search(r"^\s+workflow_dispatch:", text, re.M)
    # Backend jobs.
    for name in ("backend", "backend-full"):
        job = _job(text, name)
        assert 'python-version: "3.11"' in job
        assert "cache: pip" in job
        assert "pip install -r requirements-dev.txt" in job
    # Frontend job.
    frontend = _job(text, "frontend")
    assert 'node-version: "22"' in frontend
    assert "cache: npm" in frontend
    assert "working-directory: frontend" in frontend
    for step in ("npm ci", "npx tsc -b", "npx oxlint", "npx vitest run", "npx vite build"):
        assert f"run: {step}" in frontend, step
    # Backend, frontend and e2e run in parallel: no job waits for another.
    assert "needs:" not in text
    _check_pull_request_job(text)
    _check_full_suite_job(text)


def _check_pull_request_job(text: str) -> None:
    """P23: PRs run pytest -m "not slow" (xdist, then the serial tests) over shards that
    together run every pytest file under tests/ exactly once."""
    job = _job(text, "backend")
    assert "if: github.event_name == 'pull_request'" in job
    # The two marker selections together are every non-slow test.
    assert 'python -m pytest -q --durations=15 -n auto -m "not slow and not serial" ${{ matrix.paths }} || test $? -eq 5' in job
    assert 'python -m pytest -q --durations=15 -m "serial and not slow" ${{ matrix.paths }} || test $? -eq 5' in job
    _check_shards_run_every_file_once(job, "PR")


def _check_shards_run_every_file_once(job: str, kind: str) -> None:
    """The job's matrix `paths` together run every pytest file under tests/ exactly once."""
    shards = [line.split() for line in re.findall(r"^\s+paths: (.+)$", job, re.M)]
    assert len(shards) >= 2
    for args in shards:
        for arg in args:
            target = arg.split("=", 1)[1] if arg.startswith("--ignore=") else arg
            assert not target.startswith("-") and (ROOT / target).exists(), arg

    def runs(args: list[str], rel: str) -> bool:
        under = lambda path: rel == path or rel.startswith(path.rstrip("/") + "/")
        ignored = [a.split("=", 1)[1] for a in args if a.startswith("--ignore=")]
        targets = [a for a in args if not a.startswith("--")]
        return any(under(p) for p in targets) and not any(under(p) for p in ignored)

    test_files = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "tests").rglob("test_*.py")
        if "node_modules" not in path.parts and "e2e" not in path.parts
    ]
    assert len(test_files) > 30
    for rel in test_files:
        count = sum(runs(args, rel) for args in shards)
        assert count == 1, f"{rel} runs in {count} {kind} shards (expected exactly 1)"


def _check_full_suite_job(text: str) -> None:
    """P23, P28b: every test still runs on main, nightly and on manual runs, slow ones
    included, split over shards that together run every test file exactly once, each
    within 30 minutes."""
    job = _job(text, "backend-full")
    assert "if: github.event_name != 'pull_request'" in job
    assert "timeout-minutes: 30" in job
    # The two marker selections together are every test; neither deselects slow tests.
    assert 'python -m pytest -q --durations=15 -n auto -m "not serial" ${{ matrix.paths }} || test $? -eq 5' in job
    assert "python -m pytest -q --durations=15 -m serial ${{ matrix.paths }} || test $? -eq 5\n" in job
    assert "slow" not in re.sub(r"#.*|name: .*|shard: .*", "", job), "the full-suite job must not deselect slow tests"
    _check_shards_run_every_file_once(job, "full-suite")


def test_ci_workflow_runs_the_playwright_e2e_suite():
    """P18: the browser test (load demo -> optimise -> approve -> export) runs on every push."""
    text = CI.read_text()
    assert re.search(r"^  e2e:", text, re.M)
    assert "working-directory: tests/e2e" in text
    assert "npx playwright install --with-deps chromium" in text
    assert "run: npx playwright test" in text
    e2e = ROOT / "tests" / "e2e"
    for name in ("package.json", "package-lock.json", "playwright.config.ts", "specs/demo-flow.spec.ts", "specs/mobile.spec.ts"):
        assert (e2e / name).is_file(), name
    config = (e2e / "playwright.config.ts").read_text()
    # The config starts both servers itself, so CI needs no separate start step.
    assert "app.main:app" in config and "npx vite" in config


def test_keep_alive_waits_out_a_render_cold_start():
    """Waking the free Render instance takes over a minute and can be refused (429/502) at
    first, so the ping retries for several minutes and the job must outlast curl."""
    text = (ROOT / ".github" / "workflows" / "keep-alive.yml").read_text()

    def number(pattern: str) -> int:
        match = re.search(pattern, text)
        assert match, pattern
        return int(match.group(1))

    # Manual only: GitHub's schedule was hours late, so it could not keep the API awake.
    assert "workflow_dispatch:" in text and "schedule:" not in text
    window = number(r"--retry-max-time (\d+)")
    assert "--fail " in text and "--retry-all-errors" in text
    assert window >= 300
    assert number(r"--retry (\d+)") * number(r"--retry-delay (\d+)") >= window
    assert number(r"timeout-minutes: (\d+)") * 60 > window + number(r"--max-time (\d+)")
