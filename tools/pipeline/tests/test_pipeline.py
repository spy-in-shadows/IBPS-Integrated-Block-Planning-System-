"""End-to-end tests for tools/pipeline/pipeline.py with stand-in claude and gh.

Run from the repo root:  python -m pytest tools/pipeline/tests -q
(They are outside tests/, so the app's own test run does not pick them up.)
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
PIPELINE = HERE.parent / "pipeline.py"
FAKES = HERE / "fakes"

CONFIG = """
[git]
base_branch = "main"
remote = "origin"
branch_prefix = "pipeline/"
[models]
builder = "fake-builder"
reviewer = "fake-reviewer"
[loop]
max_rounds = 3
builder_timeout_min = 1
reviewer_timeout_min = 1
max_budget_usd_per_call = 0
[builder]
permission_mode = "acceptEdits"
allowed_tools = ["Read", "Edit", "Bash"]
disallowed_tools = ["Bash(git commit:*)"]
[reviewer]
permission_mode = "dontAsk"
allowed_tools = ["Read"]
disallowed_tools = ["Edit"]
[checks]
backend = ["{python} -c \\"import sys; sys.exit('FAIL' in open('app.txt').read())\\""]
python_probe = "import json"
frontend_mode = "never"
frontend = []
baseline = true
timeout_min = 1
[fixer]
max_attempts = 2
timeout_min = 1
fix_red_main = true
permission_mode = "acceptEdits"
allowed_tools = ["Bash"]
disallowed_tools = []
[setup]
auto_venv = true
venv_dir = ".venv"
requirements = []
extra_packages = []
[ship]
merge_method = "squash"
wait_for_ci = true
ci_timeout_min = 1
"""


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def sandbox(tmp_path):
    remote = tmp_path / "remote.git"
    repo = tmp_path / "repo"
    fake = tmp_path / "fake"
    fake.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "clone", "-q", str(remote), str(repo)], check=True,
                   capture_output=True)
    (repo / "app.txt").write_text("base ok\n")
    (repo / ".gitignore").write_text(".venv/\n")
    git(repo, "checkout", "-q", "-b", "main")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "initial")
    git(repo, "push", "-q", "-u", "origin", "main")
    cfg = tmp_path / "config.toml"
    cfg.write_text(CONFIG)

    env = dict(os.environ,
               PIPELINE_CLAUDE_BIN=str(FAKES / "claude"),
               PIPELINE_GH_BIN=str(FAKES / "gh"),
               PIPELINE_CI_GRACE_SECONDS="0",
               PIPELINE_SLEEP_SCALE="0",
               FAKE_DIR=str(fake), FAKE_REMOTE=str(remote),
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x")

    class Box:
        pass

    box = Box()
    box.repo, box.remote, box.fake, box.env = repo, remote, fake, env

    def run(*args, **extra_env):
        e = dict(env, **{k: (json.dumps(v) if not isinstance(v, str) else v)
                         for k, v in extra_env.items()})
        p = subprocess.run([sys.executable, str(PIPELINE), "--repo", str(repo),
                            "--config", str(cfg), *args],
                           capture_output=True, text=True, env=e, timeout=120)
        box.last = p.stdout + p.stderr
        return p.returncode

    def state():
        return json.loads((repo / ".pipeline" / "state.json").read_text())["prompts"]

    def prs():
        p = fake / "prs.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def remote_log():
        return git(remote, "log", "--format=%s", "main").splitlines()

    def calls():
        p = fake / "calls.log"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []

    box.run, box.state, box.prs, box.remote_log, box.calls = run, state, prs, remote_log, calls
    return box


def test_dry_run_touches_nothing(sandbox):
    assert sandbox.run("--dry-run", "--to", "P03") == 0, sandbox.last
    assert sandbox.calls() == []
    assert sandbox.prs() == {}
    assert git(sandbox.repo, "branch", "--format=%(refname:short)") == "main"
    assert "would create branch pipeline/p01-" in sandbox.last
    prompts = list((sandbox.repo / ".pipeline" / "runs").glob("*/P0*/builder-round1.prompt.md"))
    assert len(prompts) == 3
    text = sorted(prompts)[0].read_text()
    assert "Repo: IBPS" in text and "Task P01" in text and "Do NOT run `git commit`" in text


def test_review_loop_then_merge_and_continue(sandbox):
    rc = sandbox.run("--to", "P02", FAKE_VERDICTS={"P01": ["CHANGES", "APPROVE"]})
    assert rc == 0, sandbox.last
    st = sandbox.state()
    assert st["P01"]["status"] == "merged" and st["P02"]["status"] == "merged"
    # P01 took two builder rounds, the second resumed the same session.
    p01 = [c for c in sandbox.calls() if c["pid"] == "P01"]
    assert [c["role"] for c in p01] == ["builder", "reviewer", "builder", "reviewer"]
    assert "--resume" in p01[2]["args"]
    assert sandbox.remote_log()[:2] == ["P02: Make the optimiser save possession time (#3)",
                                         "P01: Replace the fake availability metric (#2, #9 metric part)"]
    body = next(iter(sandbox.prs().values()))["body"]
    assert "## Independent review" in body and "| It works | MET |" in body
    # Rerunning skips merged prompts.
    assert sandbox.run("--to", "P02") == 0
    assert "P01: already merged" in sandbox.last


def test_failing_checks_go_back_to_builder_without_reviewer(sandbox):
    rc = sandbox.run("--only", "P01", FAKE_BREAK={"P01": [0]})
    assert rc == 0, sandbox.last
    roles = [c["role"] for c in sandbox.calls()]
    assert roles == ["builder", "builder", "reviewer"]
    assert "checks failed; sending results back to builder" in sandbox.last


def test_stops_for_human_after_max_rounds_then_ship(sandbox):
    rc = sandbox.run("--to", "P02", FAKE_VERDICTS={"P01": ["CHANGES"]})
    assert rc == 1
    assert "not approved after 3 rounds" in sandbox.last
    assert sandbox.state()["P01"]["status"] == "needs_human"
    assert sandbox.prs() == {}
    # The work is left on the branch, uncommitted.
    assert git(sandbox.repo, "rev-parse", "--abbrev-ref", "HEAD").startswith("pipeline/p01-")
    # A plain rerun refuses to continue past it.
    assert sandbox.run("--to", "P02") == 1
    assert "--ship P01" in sandbox.last
    # The human fixes it and ships; the pipeline then continues with P02.
    rc = sandbox.run("--ship", "P01", "--to", "P02")
    assert rc == 0, sandbox.last
    st = sandbox.state()
    assert st["P01"]["status"] == "merged" and st["P02"]["status"] == "merged"
    assert "approved by a human" in list(sandbox.prs().values())[0]["body"]


def test_restart_discards_and_reruns(sandbox):
    assert sandbox.run("--only", "P01", FAKE_VERDICTS={"P01": ["BLOCKED"]}) == 1
    assert "BLOCKED" in sandbox.last
    rc = sandbox.run("--restart", "P01", "--only", "P01", FAKE_VERDICTS={"P01": ["APPROVE"]})
    assert rc == 0, sandbox.last
    assert sandbox.state()["P01"]["status"] == "merged"


def test_prompt_without_auto_merge_stops_with_open_pr(sandbox):
    rc = sandbox.run("--only", "P17")
    assert rc == 1
    assert sandbox.state()["P17"]["status"] == "pr_open"
    assert list(sandbox.prs().values())[0]["state"] == "OPEN"
    assert "needs you before it merges" in sandbox.last


def test_ci_failure_leaves_pr_open(sandbox):
    rc = sandbox.run("--only", "P01", FAKE_CI="fail")
    assert rc == 1
    assert "CI failed" in sandbox.last
    assert sandbox.state()["P01"]["status"] == "pr_open"


def test_reviewer_must_not_edit(sandbox):
    rc = sandbox.run("--only", "P01", FAKE_REVIEWER_EDITS="1")
    assert rc == 1
    assert "reviewer changed files" in sandbox.last


def test_no_push_commits_locally(sandbox):
    rc = sandbox.run("--only", "P01", "--no-push")
    assert rc == 1  # stops by design after the local commit
    assert sandbox.state()["P01"]["status"] == "committed_locally"
    assert sandbox.prs() == {}
    assert git(sandbox.repo, "log", "-1", "--format=%s").startswith("P01: ")


IN_VENV = "import sys; sys.exit(not sys.prefix.endswith(\'.venv\'))"


def set_cfg(tmp_path, old, new):
    cfg = tmp_path / "config.toml"
    cfg.write_text(cfg.read_text().replace(old, new))


def test_creates_venv_when_no_python_has_the_deps(sandbox, tmp_path):
    set_cfg(tmp_path, '"import json"', '"' + IN_VENV + '"')
    assert sandbox.run("--only", "P01") == 0, sandbox.last
    assert "creating .venv/" in sandbox.last
    assert f"python for checks: {sandbox.repo / '.venv' / 'bin' / 'python'}" in sandbox.last
    assert [c["role"] for c in sandbox.calls()] == ["builder", "reviewer"]


def test_fixer_repairs_environment_then_run_continues(sandbox, tmp_path):
    set_cfg(tmp_path, '"import json"', '"import fixed_by_fixer"')
    assert sandbox.run("--only", "P01") == 0, sandbox.last
    assert "fixer attempt 1/2" in sandbox.last
    assert [c["role"] for c in sandbox.calls()] == ["fixer", "builder", "reviewer"]


def test_fixer_gives_up_after_max_attempts(sandbox, tmp_path):
    set_cfg(tmp_path, '"import json"', '"import fixed_by_fixer"')
    assert sandbox.run("--only", "P01", FAKE_FIXER="nothing") == 1
    assert "even after 2 fixer attempt(s)" in sandbox.last
    assert [c["role"] for c in sandbox.calls()] == ["fixer", "fixer"]


def test_fixer_must_not_edit_tracked_files(sandbox, tmp_path):
    set_cfg(tmp_path, '"import json"', '"import fixed_by_fixer"')
    assert sandbox.run("--only", "P01", FAKE_FIXER="edit") == 1
    assert "fixer changed files" in sandbox.last


def test_no_auto_venv_stops_with_instructions(sandbox, tmp_path):
    set_cfg(tmp_path, '"import json"', '"import no_such_module_xyz"')
    set_cfg(tmp_path, "auto_venv = true", "auto_venv = false")
    assert sandbox.run("--only", "P01") == 1
    assert "No Python that can" in sandbox.last and "pip install -r requirements.txt" in sandbox.last
    assert sandbox.calls() == []


def test_red_main_gets_a_fix_main_pr_first(sandbox):
    (sandbox.repo / "app.txt").write_text("base FAIL\n")
    git(sandbox.repo, "commit", "-qam", "break main")
    git(sandbox.repo, "push", "-q")
    assert sandbox.run("--only", "P01") == 0, sandbox.last
    assert "running a fix-main task first" in sandbox.last
    log = sandbox.remote_log()
    assert log[0].startswith("P01: ") and log[1] == "P00: Fix failing tests on main"
    assert sandbox.state()["P00"]["status"] == "merged"
    assert sandbox.state()["P01"]["status"] == "merged"


def test_finds_repo_venv_and_tells_builder_to_use_it(sandbox, tmp_path):
    (sandbox.repo / ".venv" / "bin").mkdir(parents=True)
    cfg = tmp_path / "config.toml"
    cfg.write_text(cfg.read_text().replace('"import json"', '"import fake_dep_only_in_venv"'))
    site = sandbox.repo / ".venv" / "site"
    site.mkdir()
    (site / "fake_dep_only_in_venv.py").write_text("")
    # A stand-in venv python: the only interpreter that can import the module.
    env_py = sandbox.repo / ".venv" / "bin" / "python"
    env_py.write_text(f"#!/bin/sh\nPYTHONPATH={site} exec {sys.executable} \"$@\"\n")
    env_py.chmod(0o755)
    assert sandbox.run("--only", "P01") == 0, sandbox.last
    assert f"python for checks: {env_py}" in sandbox.last
    prompt = next((sandbox.repo / ".pipeline" / "runs").glob("*/P01/round-1/builder.prompt.md"))
    assert f"`{env_py} -m pytest -q`" in prompt.read_text()


def test_parse_verdict_falls_back_to_json_block():
    sys.path.insert(0, str(HERE.parent))
    import pipeline
    data = {"result": 'Looks fine.\n```json\n{"verdict": "APPROVE", "summary": "ok", '
                      '"acceptance": [], "changes": [{"severity": "must", "issue": "x", '
                      '"fix": "y"}]}\n```'}
    v = pipeline.Pipeline.parse_verdict(data)
    assert v["verdict"] == "CHANGES"  # an approval with must-fix items is downgraded
    assert pipeline.Pipeline.parse_verdict({"result": "no json here"}) is None


def test_transient_api_error_is_retried(sandbox):
    rc = sandbox.run("--only", "P01",
                     FAKE_API_ERRORS={"P01": {"reviewer": {"0": "overloaded"}}})
    assert rc == 0, sandbox.last
    assert "Claude API error: API Error: Overloaded" in sandbox.last
    assert "retrying in 30s" in sandbox.last
    assert sandbox.state()["P01"]["status"] == "merged"


def test_usage_limit_waits_then_stops_and_resume_keeps_the_work(sandbox):
    # The reviewer hits the plan's usage limit on every call: the pipeline waits for the
    # reset once, then stops with the builder's work intact instead of "no verdict".
    rc = sandbox.run("--to", "P02", FAKE_API_ERRORS={"P01": {"reviewer": {"*": "usage"}}})
    assert rc == 1
    assert "hit your 5-hour limit" in sandbox.last
    assert "waiting for the usage limit to reset" in sandbox.last
    assert "--resume P01" in sandbox.last
    assert "did not return a verdict" not in sandbox.last
    st = sandbox.state()["P01"]
    assert st["status"] == "needs_human" and "usage_limit" in st["reason"]
    branch = git(sandbox.repo, "rev-parse", "--abbrev-ref", "HEAD")
    assert branch.startswith("pipeline/p01-")
    assert "P01 round 1 ok" in (sandbox.repo / "app.txt").read_text()
    # A plain rerun points at --resume.
    assert sandbox.run("--to", "P02") == 1
    assert "--resume P01" in sandbox.last
    # main moves on meanwhile (e.g. a pipeline fix was merged).
    other = sandbox.repo.parent / "other"
    subprocess.run(["git", "clone", "-q", str(sandbox.remote), str(other)], check=True)
    (other / "tool.txt").write_text("fixed\n")
    git(other, "add", ".")
    git(other, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-qm", "pipeline fix")
    git(other, "push", "-q", "origin", "main")
    git(sandbox.repo, "fetch", "-q", "origin", "main:main")
    # Resume: no new builder call for P01; checks and review run on the kept work.
    builder_calls = sum(1 for c in sandbox.calls() if c["role"] == "builder")
    rc = sandbox.run("--resume", "P01", "--to", "P02")
    assert rc == 0, sandbox.last
    assert sum(1 for c in sandbox.calls()
               if c["role"] == "builder" and c["pid"] == "P01") == builder_calls
    assert "brought pipeline/p01-" in sandbox.last
    st = sandbox.state()
    assert st["P01"]["status"] == "merged" and st["P02"]["status"] == "merged"
    patches = sorted(sandbox.repo.glob(".pipeline/runs/*/P01/round-1/diff.patch"))
    assert "tool.txt" not in patches[-1].read_text()


def test_fatal_api_error_stops_without_retry(sandbox):
    rc = sandbox.run("--only", "P01", FAKE_API_ERRORS={"P01": {"builder": {"0": "auth"}}})
    assert rc == 1
    assert "Invalid API key" in sandbox.last
    assert "retrying" not in sandbox.last
    assert sum(1 for c in sandbox.calls() if c["role"] == "builder") == 1


def test_classify_api_error_and_reset_time():
    sys.path.insert(0, str(HERE.parent))
    import datetime as dt
    import pipeline
    usage = {"is_error": True, "terminal_reason": "api_error", "api_error_status": 429,
             "api_error": "usage_limit_reached",
             "result": "You've hit your 5-hour limit \u00b7 resets 3:50am (Asia/Calcutta)"}
    assert pipeline.classify_api_error(usage)["kind"] == "usage_limit"
    assert pipeline.classify_api_error(
        {"is_error": True, "api_error_status": 529, "result": "Overloaded"})["kind"] == "transient"
    assert pipeline.classify_api_error(
        {"is_error": True, "api_error_status": 401, "result": "bad key"})["kind"] == "fatal"
    assert pipeline.classify_api_error({"is_error": True, "subtype": "error_max_turns"}) is None
    assert pipeline.classify_api_error({"result": "ok"}) is None
    now = dt.datetime(2026, 11, 30, 19, 37, tzinfo=dt.timezone.utc)
    when = pipeline.parse_reset_time(usage["result"], now)
    assert when > now and (when.hour, when.minute) == (3, 50)
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo("Asia/Calcutta")
    except Exception:
        pass  # no tz database here (a Mac has one); the local zone is used instead
    else:
        # 19:37 UTC is 01:07 in Kolkata, so 3:50am the same night is 22:20 UTC.
        assert when.astimezone(dt.timezone.utc) == dt.datetime(2026, 11, 30, 22, 20,
                                                               tzinfo=dt.timezone.utc)
    when = pipeline.parse_reset_time("limit reached \u00b7 resets Dec 2, 3pm (Europe/London)", now)
    assert (when.month, when.day, when.hour) == (12, 2, 15)
    assert pipeline.parse_reset_time("Claude AI usage limit reached|1764540000", now).year == 2025
    assert pipeline.parse_reset_time("no time here", now) is None


def _load_pipeline():
    sys.path.insert(0, str(HERE.parent))
    import pipeline
    return pipeline


def test_run_does_not_hang_on_a_leftover_background_process(tmp_path):
    # The command exits at once but leaves a child holding its stdout open. With
    # pipes this blocked until the child exited; it must return straight away.
    pipeline = _load_pipeline()
    import time
    t0 = time.time()
    r = pipeline.run("sleep 60 & echo started", tmp_path, shell=True, timeout=30)
    assert r.ok and r.out.strip() == "started"
    assert time.time() - t0 < 10


def test_run_timeout_stops_the_whole_process_group(tmp_path):
    pipeline = _load_pipeline()
    import time
    marker = tmp_path / "child-alive"
    script = f"(sleep 3; touch {marker}) & sleep 60"
    t0 = time.time()
    r = pipeline.run(script, tmp_path, shell=True, timeout=1)
    assert r.code == 124 and "Timed out" in r.err
    assert time.time() - t0 < 20
    time.sleep(4)
    assert not marker.exists()  # the background child was stopped too


def test_run_prints_heartbeats_for_labelled_steps(tmp_path, monkeypatch):
    pipeline = _load_pipeline()
    beats = []
    monkeypatch.setattr(pipeline, "HEARTBEAT", lambda label, secs: beats.append(label))
    monkeypatch.setattr(pipeline, "HEARTBEAT_SEC", 0.3)
    r = pipeline.run(["sleep", "1.2"], tmp_path, timeout=30, label="builder (x)")
    assert r.ok
    assert len(beats) >= 2 and beats[0] == "builder (x)"


def test_run_passes_stdin_and_reports_missing_binary(tmp_path):
    pipeline = _load_pipeline()
    r = pipeline.run(["cat"], tmp_path, input="hello \u00e9", timeout=10)
    assert r.out == "hello \u00e9"
    assert pipeline.run(["no-such-binary-xyz"], tmp_path, timeout=10).code == 127
