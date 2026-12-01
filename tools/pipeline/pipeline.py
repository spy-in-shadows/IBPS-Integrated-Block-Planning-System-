#!/usr/bin/env python3
"""Build-review-ship pipeline for the IBPS Claude Code prompts.

For each prompt in tools/pipeline/prompts (P01..P18, in order):

1. A builder Claude Code session (`claude -p`) implements the prompt on a fresh
   branch and writes a report.
2. The pipeline runs the test suite itself.
3. A reviewer session on a different model reads the prompt, the report, the
   diff and the check results, and returns APPROVE, CHANGES or BLOCKED.
4. CHANGES (or failing checks) go back to the builder, up to max_rounds.
5. On APPROVE with green checks, the pipeline commits, pushes, opens a PR with
   gh, waits for CI, merges it and moves to the next prompt.

Everything is logged under .pipeline/ (git-ignored). Run with --help for options;
see tools/pipeline/README.md for the walkthrough.

Standard library only; needs Python 3.11+ (tomllib), git, gh and claude on PATH.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("pipeline.py needs Python 3.11 or newer (for tomllib).")

import tomllib

HERE = Path(__file__).resolve().parent
PROMPTS_DIR = HERE / "prompts"
TEMPLATES_DIR = HERE / "templates"
STATE_DIRNAME = ".pipeline"

# Prompt states recorded in .pipeline/state.json
PENDING, RUNNING, NEEDS_HUMAN, PR_OPEN, MERGED, COMMITTED = (
    "pending", "running", "needs_human", "pr_open", "merged", "committed_locally")


class PipelineStop(Exception):
    """Stop the run cleanly and tell the human what to do next."""


class ClaudeApiError(PipelineStop):
    """A claude call failed at the API (usage limit, rate limit, outage), not on the task."""

    def __init__(self, err: dict):
        self.err = err
        super().__init__(err["message"])


# --------------------------------------------------------------------------- #
# Prompts
# --------------------------------------------------------------------------- #

@dataclass
class Prompt:
    id: str
    title: str
    body: str
    auto_merge: bool = True
    note: str = ""
    branch: str = ""  # set for the pipeline's own fix-main task

    @property
    def slug(self) -> str:
        s = re.sub(r"\(.*?\)", "", self.title.lower())
        s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
        return s[:40].rstrip("-")


def load_prompts(directory: Path = PROMPTS_DIR) -> list[Prompt]:
    prompts = []
    for path in sorted(directory.glob("P[0-9][0-9].md")):
        text = path.read_text(encoding="utf-8")
        meta: dict[str, str] = {}
        body = text
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
        if m:
            for line in m.group(1).splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            body = m.group(2)
        prompts.append(Prompt(
            id=path.stem,
            title=meta.get("title", path.stem),
            body=body.strip(),
            auto_merge=meta.get("auto_merge", "true").lower() != "false",
            note=meta.get("note", ""),
        ))
    if not prompts:
        raise SystemExit(f"No prompt files found in {directory}")
    return prompts


def normalise_id(raw: str) -> str:
    m = re.fullmatch(r"[Pp]?0*(\d{1,2})", raw.strip())
    if not m:
        raise SystemExit(f"Not a prompt id: {raw!r} (use P5, P05 or 5)")
    return f"P{int(m.group(1)):02d}"


def render(template: str, **values) -> str:
    text = (TEMPLATES_DIR / template).read_text(encoding="utf-8")
    for k, v in values.items():
        text = text.replace("{" + k + "}", str(v))
    return text


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #

def load_config(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


# --------------------------------------------------------------------------- #
# Logging and process helpers
# --------------------------------------------------------------------------- #

class Log:
    def __init__(self, path: Path | None):
        self.path = path

    def __call__(self, msg: str, *, quiet: bool = False) -> None:
        stamp = dt.datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] {msg}"
        if not quiet:
            print(line, flush=True)
        if self.path:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")


@dataclass
class Result:
    code: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.code == 0

    @property
    def text(self) -> str:
        return (self.out + ("\n" + self.err if self.err else "")).strip()


# Called as HEARTBEAT(label, elapsed_seconds) while a labelled command runs, so a long
# step keeps printing "still running" instead of going silent. Set by Pipeline.
HEARTBEAT = None
HEARTBEAT_SEC = 600.0


def _kill_group(p: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(p.pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def run(cmd: list[str] | str, cwd: Path, *, input: str | None = None,
        timeout: float | None = None, shell: bool = False,
        env: dict | None = None, label: str | None = None) -> Result:
    """Run a command and collect its output, with a timeout that always fires.

    Hang guards, because subprocess.run(capture_output=True) can block for good:
    - Output goes to temporary files, not pipes. A background process the command
      leaves behind (a dev server the builder started, say) keeps a pipe open and
      blocks the read forever; a file does not.
    - The command runs in its own process group. On timeout the whole group gets
      SIGTERM, then SIGKILL; after a normal exit, leftover background processes in
      the group are stopped too.
    - The deadline is wall-clock time, so a Mac that slept still times out on wake.
    - With a label, HEARTBEAT is called every HEARTBEAT_SEC while it runs."""
    import tempfile
    with tempfile.TemporaryFile() as fin, tempfile.TemporaryFile() as fout, \
            tempfile.TemporaryFile() as ferr:
        if input is not None:
            fin.write(input.encode("utf-8"))
            fin.seek(0)
        try:
            p = subprocess.Popen(cmd, cwd=cwd, shell=shell, env=env,
                                 stdin=fin if input is not None else subprocess.DEVNULL,
                                 stdout=fout, stderr=ferr, start_new_session=True)
        except FileNotFoundError as e:
            return Result(127, "", str(e))
        start = time.time()
        deadline = start + timeout if timeout else None
        next_beat = start + HEARTBEAT_SEC
        timed_out = False
        try:
            while True:
                now = time.time()
                wake = min(x for x in (deadline, next_beat if label else None, now + 30)
                           if x is not None)
                try:
                    p.wait(timeout=max(0.05, wake - now))
                    break
                except subprocess.TimeoutExpired:
                    pass
                now = time.time()
                if deadline and now >= deadline:
                    timed_out = True
                    _kill_group(p, 15)
                    try:
                        p.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        _kill_group(p, 9)
                        p.wait(timeout=15)
                    break
                if label and HEARTBEAT and now >= next_beat:
                    HEARTBEAT(label, now - start)
                    next_beat = now + HEARTBEAT_SEC
        except BaseException:  # Ctrl-C: do not leave the child running
            _kill_group(p, 15)
            raise
        _kill_group(p, 15)  # stragglers the command left in its group
        fout.seek(0)
        ferr.seek(0)
        out = fout.read().decode("utf-8", "replace")
        err = ferr.read().decode("utf-8", "replace")
    if timed_out:
        took = f"{(time.time() - start) / 60:.0f} min"
        return Result(124, out, (err + "\n" if err else "") +
                      f"Timed out after {timeout:.0f}s (wall clock {took}); "
                      "the command and its child processes were stopped.")
    return Result(p.returncode, out, err)


def tail(text: str, lines: int = 120) -> str:
    parts = text.splitlines()
    if len(parts) <= lines:
        return text
    return f"... ({len(parts) - lines} earlier lines cut)\n" + "\n".join(parts[-lines:])


def sleep(seconds: float) -> None:
    """time.sleep, scaled by PIPELINE_SLEEP_SCALE (the tests set it to 0)."""
    time.sleep(max(0.0, seconds) * float(os.environ.get("PIPELINE_SLEEP_SCALE", "1")))


# --------------------------------------------------------------------------- #
# Claude API errors
# --------------------------------------------------------------------------- #

# "You've hit your 5-hour limit · resets 3:50am (Asia/Calcutta)", "Claude AI usage limit
# reached|1733000000", "You've reached your weekly limit · resets Dec 2, 3pm (Europe/London)"
USAGE_LIMIT_RE = re.compile(r"(?:hit|reached) your [^\n]{0,40}limit|usage limit reached", re.I)
TRANSIENT_STATUSES = {408, 409, 429, 500, 502, 503, 504, 529}
TRANSIENT_TYPES = {"rate_limit_error", "overloaded_error", "api_error", "timeout_error"}


def classify_api_error(data: dict) -> dict | None:
    """Return {"kind", "status", "message"} when a `claude -p` result failed at the API,
    or None when it is a normal result (including task-level errors such as max turns).
    kind is "usage_limit" (the plan's limit; wait for the reset), "transient" (retry
    soon) or "fatal" (auth, bad request: retrying will not help)."""
    status = data.get("api_error_status")
    etype = str(data.get("api_error_type") or "")
    ecode = str(data.get("api_error") or "")
    text = str(data.get("result") or "").strip()
    api = (data.get("terminal_reason") == "api_error" or bool(status) or bool(etype)
           or bool(ecode))
    usage = ecode == "usage_limit_reached" or bool(USAGE_LIMIT_RE.search(text))
    if not (api or (data.get("is_error") and usage)):
        return None
    message = text or ecode or etype or f"API error {status}"
    if status:
        message += f" [HTTP {status}{', ' + (ecode or etype) if (ecode or etype) else ''}]"
    if usage:
        kind = "usage_limit"
    elif (isinstance(status, int) and status in TRANSIENT_STATUSES) or etype in TRANSIENT_TYPES:
        kind = "transient"
    else:
        kind = "fatal"
    return {"kind": kind, "status": status, "message": message}


def parse_reset_time(message: str, now: dt.datetime | None = None) -> dt.datetime | None:
    """When does a usage limit reset? Returns an aware datetime, or None if unknown."""
    m = re.search(r"\|(\d{10})\b", message)
    if m:
        return dt.datetime.fromtimestamp(int(m.group(1)), dt.timezone.utc)
    m = re.search(r"resets\s+(?:([A-Z][a-z]{2})\s+(\d{1,2}),?\s+(?:at\s+)?)?"
                  r"(\d{1,2})(?::(\d{2}))?\s*([ap]m)\s*(?:\(([^)]+)\))?", message, re.I)
    if not m:
        return None
    mon, day, hour, minute, ampm, tzname = m.groups()
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(tzname) if tzname else dt.datetime.now().astimezone().tzinfo
    except Exception:
        tz = dt.datetime.now().astimezone().tzinfo
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(tz)
    h = int(hour) % 12 + (12 if ampm.lower() == "pm" else 0)
    when = now.replace(hour=h, minute=int(minute or 0), second=0, microsecond=0)
    if mon:
        try:
            month = dt.datetime.strptime(mon, "%b").month
            when = when.replace(month=month, day=int(day))
            if when < now - dt.timedelta(days=1):
                when = when.replace(year=when.year + 1)
        except ValueError:
            return None
    elif when <= now:
        when += dt.timedelta(days=1)
    return when


# --------------------------------------------------------------------------- #
# State
# --------------------------------------------------------------------------- #

class State:
    def __init__(self, path: Path):
        self.path = path
        self.data = {"prompts": {}}
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))

    def get(self, pid: str) -> dict:
        return self.data["prompts"].get(pid, {"status": PENDING})

    def set(self, pid: str, **fields) -> None:
        entry = self.data["prompts"].setdefault(pid, {"status": PENDING})
        entry.update(fields)
        entry["updated"] = dt.datetime.now().isoformat(timespec="seconds")
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Pipeline
# --------------------------------------------------------------------------- #

@dataclass
class Opts:
    repo: Path
    cfg: dict
    dry_run: bool = False
    no_push: bool = False
    confirm_merge: bool = False
    claude_bin: str = "claude"
    gh_bin: str = "gh"
    python: str | None = None  # resolved in preflight
    python_explicit: str | None = None  # --python
    prompts_dir: Path = PROMPTS_DIR


@dataclass
class RoundRecord:
    round: int
    checks_ok: bool | None = None
    verdict: str | None = None
    cost_usd: float = 0.0
    notes: list[str] = field(default_factory=list)
    session: str | None = None
    builder_result: str = ""


class Pipeline:
    def __init__(self, opts: Opts):
        self.o = opts
        self.cfg = opts.cfg
        self.repo = opts.repo
        self.state_dir = self.repo / STATE_DIRNAME
        self.state_dir.mkdir(exist_ok=True)
        # Self-ignoring, so logs never get committed even without a .gitignore entry.
        (self.state_dir / ".gitignore").write_text("*\n", encoding="utf-8")
        self.run_id = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.run_dir = self.state_dir / "runs" / self.run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.log = Log(self.run_dir / "pipeline.log")
        self.state = State(self.state_dir / "state.json")
        self.preamble = (opts.prompts_dir / "preamble.md").read_text(encoding="utf-8").strip()
        self.base = self.cfg["git"]["base_branch"]
        self.remote = self.cfg["git"]["remote"]
        self.total_cost = 0.0
        global HEARTBEAT, HEARTBEAT_SEC
        HEARTBEAT_SEC = float(os.environ.get(
            "PIPELINE_HEARTBEAT_SEC", self.cfg["loop"].get("heartbeat_min", 10) * 60))
        HEARTBEAT = lambda label, secs: self.log(
            f"    ... {label} still running, {secs / 60:.0f} min so far")

    # ---- small helpers --------------------------------------------------- #

    def git(self, *args: str, check: bool = True, timeout: float = 300) -> Result:
        r = run(["git", *args], self.repo, timeout=timeout)
        if check and not r.ok:
            raise PipelineStop(f"git {' '.join(args)} failed:\n{r.text}")
        return r

    def gh(self, *args: str, check: bool = True, timeout: float = 300) -> Result:
        r = run([self.o.gh_bin, *args], self.repo, timeout=timeout)
        if check and not r.ok:
            raise PipelineStop(f"gh {' '.join(args)} failed:\n{r.text}")
        return r

    def mutate(self, desc: str, fn, *args, **kwargs):
        """Run a side-effecting step, or only describe it in dry-run mode."""
        if self.o.dry_run:
            self.log(f"[dry-run] would {desc}")
            return None
        return fn(*args, **kwargs)

    def branch_for(self, p: Prompt) -> str:
        if p.branch:
            return p.branch
        return f"{self.cfg['git']['branch_prefix']}{p.id.lower()}-{p.slug}"

    def worktree_fingerprint(self) -> str:
        status = self.git("status", "--porcelain", "--untracked-files=all").out
        diff = self.git("diff", "HEAD").out
        return hashlib.sha256((status + diff).encode()).hexdigest()

    # ---- preflight -------------------------------------------------------- #

    def preflight(self, *, allow_dirty: bool = False) -> None:
        self.log("Preflight checks")
        if not (self.repo / ".git").exists():
            raise PipelineStop(f"{self.repo} is not a git repository root.")
        r = run([self.o.claude_bin, "--version"], self.repo, timeout=60)
        if not r.ok:
            raise PipelineStop(f"Cannot run `{self.o.claude_bin} --version`: {r.text}")
        self.log(f"  claude: {r.out.strip()}")
        if not self.o.no_push:
            r = run([self.o.gh_bin, "auth", "status"], self.repo, timeout=60)
            if not r.ok:
                raise PipelineStop("gh is not signed in. Run `gh auth login` first.\n" + r.text)
            self.log("  gh: signed in")
        self.resolve_python()
        if not allow_dirty:
            dirty = self.git("status", "--porcelain").out.strip()
            if dirty:
                waiting = [f"  {pid} on {e.get('branch')}: --ship {pid} or --restart {pid}"
                           for pid, e in self.state.data["prompts"].items()
                           if e.get("status") in (NEEDS_HUMAN, RUNNING)]
                raise PipelineStop(
                    "The working tree has uncommitted changes. Commit or stash them first:\n"
                    + dirty + ("\nThis looks like work left by a stopped run:\n"
                               + "\n".join(waiting) if waiting else ""))
        if not self.o.dry_run and not allow_dirty:
            self.git("fetch", self.remote, self.base)
            self.git("checkout", self.base)
            self.git("merge", "--ff-only", f"{self.remote}/{self.base}")
            self.log(f"  {self.base} is up to date with {self.remote}")
        if (self.repo / "frontend" / "package.json").exists() and not (
                self.repo / "frontend" / "node_modules").exists():
            self.mutate("run `npm ci` in frontend/ (node_modules is missing)",
                        self._npm_ci)

    def python_candidates(self) -> list[str]:
        if self.o.python_explicit:
            return [self.o.python_explicit]
        bins = ["bin/python", "Scripts/python.exe"]
        dirs = [".venv", "venv", "env", "backend/.venv", "backend/venv"]
        venv = os.environ.get("VIRTUAL_ENV")
        candidates = [sys.executable]
        if venv:
            candidates += [str(Path(venv) / b) for b in bins]
        candidates += [str(self.repo / d / b) for d in dirs for b in bins]
        return list(dict.fromkeys(candidates))

    def find_python(self) -> tuple[bool, str]:
        """Look for an interpreter that can run python_probe. Returns (found, report)."""
        probe = self.cfg["checks"].get("python_probe", "import pytest")
        tried = []
        for c in self.python_candidates():
            if c != sys.executable and not Path(c).exists():
                continue
            r = run([c, "-c", probe], self.repo, timeout=120)
            if r.ok:
                self.o.python = c
                return True, c
            tried.append(f"    {c}: {(r.text.strip().splitlines() or ['failed'])[-1]}")
        return False, (f"No Python that can `{probe}` was found, so the tests cannot run.\n"
                       "Tried:\n" + "\n".join(tried or ["    (no candidates)"]))

    def venv_python(self) -> Path:
        sub = "Scripts/python.exe" if os.name == "nt" else "bin/python"
        return self.repo / self.cfg.get("setup", {}).get("venv_dir", ".venv") / sub

    def setup_venv(self) -> tuple[bool, str]:
        """Create (or reuse) the repo venv and install the requirements into it."""
        venv_dir = self.repo / self.cfg.get("setup", {}).get("venv_dir", ".venv")
        py = self.venv_python()
        if not py.exists():
            self.log(f"  creating {venv_dir.name}/ with {sys.executable}")
            r = run([sys.executable, "-m", "venv", str(venv_dir)], self.repo, timeout=300)
            if not r.ok:
                return False, "python -m venv failed:\n" + tail(r.text, 40)
        reqs = [f for f in self.cfg.get("setup", {}).get("requirements", ["requirements.txt"])
                if (self.repo / f).exists()]
        self.log(f"  installing {', '.join(reqs) or 'packages'} into {venv_dir.name}/ "
                 "(a few minutes the first time)")
        run([str(py), "-m", "pip", "install", "-q", "--upgrade", "pip"], self.repo, timeout=600)
        args = list(self.cfg.get("setup", {}).get("extra_packages", ["pytest"]))
        for f in reqs:
            args += ["-r", f]
        if args:
            r = run([str(py), "-m", "pip", "install", "-q", *args], self.repo, timeout=1800)
            if not r.ok:
                return False, "pip install failed:\n" + tail(r.text, 60)
        return self.find_python()

    def resolve_python(self) -> None:
        """Pick the interpreter for the checks, creating .venv if there is none."""
        ok, info = self.find_python()
        if ok:
            self.log(f"  python for checks: {info}")
            return
        if self.o.python_explicit or not self.cfg.get("setup", {}).get("auto_venv", True):
            raise PipelineStop(info + "\nFix: python3 -m venv .venv && "
                               ".venv/bin/pip install -r requirements.txt, then rerun.")
        if self.o.dry_run:
            self.o.python = str(self.venv_python())
            self.log(f"[dry-run] would create {self.venv_python().parent.parent.name}/ and "
                     "install requirements.txt into it")
            return
        self.log("  no Python with the backend's dependencies yet; setting one up")
        self.with_fixer("set up the Python environment for the backend tests",
                        self.setup_venv,
                        goal=(f"`{self.venv_python()} -c "
                              f"\"{self.cfg['checks'].get('python_probe', 'import pytest')}\"` "
                              "succeeds"))
        self.log(f"  python for checks: {self.o.python}")

    # ---- self-healing ------------------------------------------------------ #

    def with_fixer(self, what: str, attempt, *, goal: str) -> str:
        """Run attempt() -> (ok, detail). On failure, let a fixer Claude session repair
        the local environment and try again, up to fixer.max_attempts times."""
        ok, detail = attempt()
        tries = int(self.cfg.get("fixer", {}).get("max_attempts", 2))
        n = 0
        while not ok and n < tries:
            n += 1
            self.log(f"  could not {what}; fixer attempt {n}/{tries}")
            self.log("    " + (detail.strip().splitlines() or ["?"])[-1], quiet=False)
            self.run_fixer(what, detail, goal, n)
            ok, detail = attempt()
        if not ok:
            raise PipelineStop(f"Could not {what}, even after {n} fixer attempt(s):\n"
                               + tail(detail, 30))
        return detail

    def run_fixer(self, what: str, detail: str, goal: str, n: int) -> None:
        fdir = self.run_dir / "fixer"
        fdir.mkdir(exist_ok=True)
        before = self.git("status", "--porcelain").out  # tracked and unignored files only
        prompt = render("fixer.md", what=what, detail=tail(detail, 150), goal=goal,
                        repo=self.repo, venv=self.venv_python().parent.parent,
                        python=self.o.python or self.venv_python(),
                        interpreter=sys.executable, platform=sys.platform)
        data = self.claude(prompt=prompt, model=self.cfg["models"].get("fixer", "sonnet"),
                           section="fixer", log_prefix=fdir / f"attempt-{n}",
                           timeout_min=self.cfg.get("fixer", {}).get("timeout_min", 30))
        self.log(f"    fixer finished, ${data['_cost']:.2f}: "
                 f"{(str(data.get('result') or '').strip().splitlines() or [''])[-1][:200]}")
        if self.git("status", "--porcelain").out != before:
            raise PipelineStop("The fixer changed files in the repository, which it must not do "
                               "(it may only repair the local environment). Inspect `git status`.")

    def _npm_ci(self):
        def attempt():
            self.log("  installing frontend dependencies (npm ci)")
            r = run(["npm", "ci"], self.repo / "frontend", timeout=1200)
            return r.ok, ("npm ci failed in frontend/:\n" + tail(r.text, 60)) if not r.ok else ""
        self.with_fixer("install the frontend dependencies", attempt,
                        goal="`npm ci` succeeds in frontend/")

    # ---- checks ----------------------------------------------------------- #

    def run_checks(self, out_path: Path, *, frontend: bool) -> tuple[bool, str]:
        c = self.cfg["checks"]
        timeout = c.get("timeout_min", 20) * 60
        sections, all_ok = [], True
        plan = [(cmd, self.repo) for cmd in c.get("backend", [])]
        if frontend:
            plan += [(cmd, self.repo / "frontend") for cmd in c.get("frontend", [])]
        for cmd_t, cwd in plan:
            cmd = cmd_t.replace("{python}", shlex.quote(self.o.python))
            t0 = time.time()
            r = run(cmd, cwd, shell=True, timeout=timeout, label=f"check `{cmd_t}`")
            secs = time.time() - t0
            status = "PASS" if r.ok else f"FAIL (exit {r.code})"
            all_ok &= r.ok
            where = cwd.relative_to(self.repo) if cwd != self.repo else Path(".")
            self.log(f"    check `{cmd_t}` in {where}: {status} ({secs:.0f}s)")
            sections.append(f"### `{cmd_t}` in `{where}`: {status} ({secs:.0f}s)\n\n"
                            f"```\n{tail(r.text, 80 if r.ok else 200)}\n```\n")
        body = "# Pipeline check results\n\n" + "\n".join(sections)
        out_path.write_text(body, encoding="utf-8")
        summary = "all checks passed" if all_ok else "SOME CHECKS FAILED"
        return all_ok, summary

    def frontend_touched(self) -> bool:
        mode = self.cfg["checks"].get("frontend_mode", "auto")
        if mode == "always":
            return True
        if mode == "never":
            return False
        names = self.git("diff", "--cached", "--name-only", self.base).out.split()
        return any(n.startswith("frontend/") for n in names)

    # ---- claude ----------------------------------------------------------- #

    def claude(self, *, prompt: str, model: str, section: str, log_prefix: Path,
               resume: str | None = None, schema: str | None = None,
               timeout_min: float) -> dict:
        """One `claude -p` call. API failures (usage limit, rate limit, overload) are
        retried here: transient ones with backoff, a usage limit by waiting for the
        reset it reports. If that does not help, ClaudeApiError is raised, so callers
        never mistake an API failure for the model's answer."""
        rcfg = self.cfg.get("retry", {})
        backoff = [float(x) for x in rcfg.get("backoff_sec", [30, 120, 300])]
        max_wait_h = float(rcfg.get("wait_for_usage_reset_max_hours", 6))
        transient_tries = 0
        waited_for_reset = False
        attempt = 0
        while True:
            prefix = log_prefix if attempt == 0 else log_prefix.with_name(
                f"{log_prefix.name}-api-retry{attempt}")
            data = self._claude_once(prompt=prompt, model=model, section=section,
                                     log_prefix=prefix, resume=resume, schema=schema,
                                     timeout_min=timeout_min)
            err = classify_api_error(data)
            if not err:
                return data
            attempt += 1
            who = f"{section} ({model})"
            self.log(f"    {who}: Claude API error: {err['message'][:300]}")
            if err["kind"] == "usage_limit" and not waited_for_reset and max_wait_h > 0:
                reset = parse_reset_time(err["message"])
                if reset:
                    wait = (reset - dt.datetime.now(dt.timezone.utc)).total_seconds() + 120
                    if wait <= max_wait_h * 3600:
                        local = reset.astimezone().strftime("%H:%M")
                        self.log(f"    waiting for the usage limit to reset at {local} "
                                 f"({max(wait, 0) / 60:.0f} min), then retrying")
                        sleep(max(wait, 60))
                        waited_for_reset = True
                        continue
                    err["message"] += (f" (resets {reset.astimezone():%Y-%m-%d %H:%M}, more than "
                                       f"wait_for_usage_reset_max_hours={max_wait_h:g} away)")
            elif err["kind"] == "transient" and transient_tries < len(backoff):
                wait = backoff[transient_tries]
                transient_tries += 1
                self.log(f"    retrying in {wait:.0f}s ({transient_tries}/{len(backoff)})")
                sleep(wait)
                continue
            raise ClaudeApiError(err)

    def _claude_once(self, *, prompt: str, model: str, section: str, log_prefix: Path,
                     resume: str | None = None, schema: str | None = None,
                     timeout_min: float) -> dict:
        s = self.cfg[section]
        cmd = [self.o.claude_bin, "-p", "--model", model, "--output-format", "json",
               "--permission-mode", s["permission_mode"]]
        allowed = list(s.get("allowed_tools", []))
        if section == "reviewer" and self.o.python:
            allowed.append(f"Bash({self.o.python} -m pytest:*)")
        if allowed:
            cmd += ["--allowedTools", ",".join(allowed)]
        if s.get("disallowed_tools"):
            cmd += ["--disallowedTools", ",".join(s["disallowed_tools"])]
        budget = self.cfg["loop"].get("max_budget_usd_per_call", 0)
        if budget:
            cmd += ["--max-budget-usd", str(budget)]
        if resume:
            cmd += ["--resume", resume]
        if schema:
            cmd += ["--json-schema", schema]
        log_prefix.with_suffix(".prompt.md").write_text(prompt, encoding="utf-8")
        (log_prefix.parent / (log_prefix.name + ".cmd.txt")).write_text(
            shlex.join(cmd) + "  < prompt on stdin\n", encoding="utf-8")
        r = run(cmd, self.repo, input=prompt, timeout=timeout_min * 60,
                label=f"{section} ({model})")
        log_prefix.with_suffix(".out.json").write_text(r.out, encoding="utf-8")
        if r.err:
            log_prefix.with_suffix(".stderr.txt").write_text(r.err, encoding="utf-8")
        try:
            data = json.loads(r.out)
        except json.JSONDecodeError:
            data = {"is_error": True, "result": tail(r.text, 60)}
        if not r.ok:
            data["is_error"] = True
            data.setdefault("result", tail(r.text, 60))
        cost = float(data.get("total_cost_usd") or 0)
        self.total_cost += cost
        data["_cost"] = cost
        return data

    # ---- reviewer verdict parsing ----------------------------------------- #

    @staticmethod
    def parse_verdict(data: dict) -> dict | None:
        cand = data.get("structured_output")
        if not isinstance(cand, dict):
            text = data.get("result") or ""
            blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, re.S)
            for b in reversed(blocks):
                try:
                    cand = json.loads(b)
                    break
                except json.JSONDecodeError:
                    continue
        if not isinstance(cand, dict):
            return None
        if cand.get("verdict") not in ("APPROVE", "CHANGES", "BLOCKED"):
            return None
        cand.setdefault("summary", "")
        cand.setdefault("acceptance", [])
        cand.setdefault("changes", [])
        # Belt and braces: an APPROVE that still lists "must" changes is not an approval.
        if cand["verdict"] == "APPROVE" and any(
                c.get("severity") == "must" for c in cand["changes"]):
            cand["verdict"] = "CHANGES"
            cand["summary"] += " (Pipeline: verdict downgraded, 'must' changes were listed.)"
        return cand

    @staticmethod
    def feedback_from_verdict(v: dict) -> str:
        lines = ["The independent reviewer asked for changes.", "",
                 f"Reviewer summary: {v.get('summary', '').strip()}", ""]
        must = [c for c in v["changes"] if c.get("severity") == "must"]
        should = [c for c in v["changes"] if c.get("severity") != "must"]
        if must:
            lines.append("Must fix (blocking):")
            for i, c in enumerate(must, 1):
                where = f" [{c['file']}]" if c.get("file") else ""
                lines.append(f"{i}. {c['issue']}{where}\n   Fix: {c['fix']}")
        unmet = [a for a in v["acceptance"] if a.get("status") in ("NOT_MET", "PARTLY")]
        if unmet:
            lines += ["", "Acceptance checks not yet met:"]
            lines += [f"- {a['check']}: {a['status']}. {a['evidence']}" for a in unmet]
        if should:
            lines += ["", "Should fix (non-blocking, do them if cheap):"]
            lines += [f"- {c['issue']} Fix: {c['fix']}" for c in should]
        return "\n".join(lines)

    # ---- one prompt ------------------------------------------------------- #

    def fix_main_prompt(self, before: Prompt, checks_md: str) -> Prompt:
        body = render("fix_main.md", python=self.o.python, next_id=before.id,
                      checks=tail(checks_md, 150))
        return Prompt(id="P00", title="Fix failing tests on main", body=body,
                      branch=f"{self.cfg['git']['branch_prefix']}p00-fix-main-{self.run_id}")

    def run_prompt(self, p: Prompt, *, restart: bool = False, resume: bool = False,
                   skip_baseline: bool = False) -> str:
        """Run one prompt. With resume=True, pick up the uncommitted work a stopped run
        left on the prompt's branch: skip the builder in the first round and go straight
        to checks and review."""
        try:
            return self._run_prompt(p, restart=restart, resume=resume,
                                    skip_baseline=skip_baseline)
        except ClaudeApiError as e:
            branch = self.branch_for(p)
            self.state.set(p.id, status=NEEDS_HUMAN, reason=f"Claude API error: {e.err['kind']}")
            what = {"usage_limit": "Your Claude usage limit was reached",
                    "transient": "The Claude API kept failing after retries",
                    }.get(e.err["kind"], "A Claude call failed at the API")
            raise PipelineStop(
                f"{what}: {e.err['message']}\n"
                f"  {p.id}'s work so far is kept, uncommitted, on {branch}.\n"
                f"  When Claude is available again, continue where it stopped "
                f"(checks, then review): --resume {p.id}") from None

    def _run_prompt(self, p: Prompt, *, restart: bool = False, resume: bool = False,
                    skip_baseline: bool = False) -> str:
        pdir = self.run_dir / p.id
        pdir.mkdir(parents=True, exist_ok=True)
        branch = self.branch_for(p)
        report_path = pdir / "report.md"
        max_rounds = int(self.cfg["loop"]["max_rounds"])
        rel_report = report_path.relative_to(self.repo)

        self.log(f"=== {p.id}: {p.title} ===")
        self.log(f"  branch {branch}, logs in {pdir.relative_to(self.repo)}")

        builder_prompt = render(
            "builder.md", preamble=self.preamble, branch=branch, report_path=rel_report,
            prompt_id=p.id, title=p.title, body=p.body, python=self.o.python)

        if self.o.dry_run:
            (pdir / "builder-round1.prompt.md").write_text(builder_prompt, encoding="utf-8")
            self.log(f"[dry-run] would create branch {branch} from {self.base}")
            self.log(f"[dry-run] would run builder ({self.cfg['models']['builder']}); "
                     f"prompt saved to {(pdir / 'builder-round1.prompt.md').relative_to(self.repo)}")
            self.log(f"[dry-run] would run checks, then reviewer "
                     f"({self.cfg['models']['reviewer']}), up to {max_rounds} rounds")
            if self.o.no_push:
                self.log("[dry-run] would commit locally and stop (--no-push)")
            else:
                merge = ("merge it" if p.auto_merge else
                         f"leave it open for you ({p.note or 'auto_merge: false'})")
                self.log(f"[dry-run] would commit, push, open a PR and {merge}")
            return "dry-run"

        if self.cfg["checks"].get("baseline", True) and not skip_baseline and not resume:
            self.log(f"  baseline checks on {self.base}")
            ok, _ = self.run_checks(pdir / "baseline-checks.md", frontend=False)
            if not ok and self.cfg.get("fixer", {}).get("fix_red_main", True):
                checks_md = (pdir / "baseline-checks.md").read_text(encoding="utf-8")
                self.log(f"  tests already fail on {self.base}; running a fix-main task first "
                         "(same build, review and PR steps)")
                self.run_prompt(self.fix_main_prompt(p, checks_md), skip_baseline=True)
                self.log(f"  back to {p.id}: baseline checks on {self.base} again")
                ok, _ = self.run_checks(pdir / "baseline-checks-after-fix.md", frontend=False)
            if not ok:
                print(tail((pdir / "baseline-checks.md").read_text(encoding="utf-8"), 25))
                raise PipelineStop(
                    f"Backend checks fail on {self.base} before {p.id} even started. "
                    f"See {(pdir / 'baseline-checks.md').relative_to(self.repo)}. "
                    "Fix main first (or set checks.baseline = false).")

        if resume:
            branch_exists = self.git("rev-parse", "--verify", "--quiet",
                                     f"refs/heads/{branch}", check=False).ok
            if not branch_exists:
                raise PipelineStop(f"--resume {p.id}: branch {branch} does not exist; "
                                   f"run it normally with --only {p.id}.")
            current = self.git("rev-parse", "--abbrev-ref", "HEAD").out.strip()
            if current != branch:
                if self.git("status", "--porcelain").out.strip():
                    raise PipelineStop(f"--resume {p.id}: you are on {current} with uncommitted "
                                       f"changes; switch to {branch} first.")
                self.git("checkout", branch)
            # If main moved on since the branch was made (for example a pipeline fix was
            # merged), bring the branch up to it so the diff only shows this prompt's work.
            if (self.git("rev-list", "--count", f"{self.base}..HEAD").out.strip() == "0"
                    and self.git("rev-list", "--count", f"HEAD..{self.base}").out.strip() != "0"):
                r = self.git("merge", "--ff-only", "-q", self.base, check=False)
                if not r.ok:
                    raise PipelineStop(f"--resume {p.id}: could not bring {branch} up to "
                                       f"{self.base}:\n{r.text}")
                self.log(f"  brought {branch} up to date with {self.base}")
            # Carry the latest builder report over from the run that stopped.
            reports = sorted(self.state_dir.glob(f"runs/*/{p.id}/report.md"))
            if reports and reports[-1] != report_path:
                shutil.copy(reports[-1], report_path)
            self.log(f"  --resume: reviewing the work already on {branch}")
        # Fresh branch from an up-to-date base.
        elif self.git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}",
                      check=False).ok:
            if not restart:
                raise PipelineStop(
                    f"Branch {branch} already exists from an earlier run.\n"
                    f"  To start {p.id} over (discards that branch): --restart {p.id}\n"
                    f"  To ship what is on it after fixing it by hand: --ship {p.id}")
            self.log(f"  --restart: deleting old branch {branch}")
            self.git("checkout", self.base)
            self.git("branch", "-D", branch)
        if not resume:
            self.git("checkout", "-b", branch, self.base)
        self.state.set(p.id, status=RUNNING, branch=branch, run=self.run_id, reason="")

        session: str | None = self.state.get(p.id).get("session") if resume else None
        feedback: str | None = None
        last_verdict: dict | None = None
        records: list[RoundRecord] = []

        for rnd in range(1, max_rounds + 1):
            rec = RoundRecord(rnd)
            records.append(rec)
            rdir = pdir / f"round-{rnd}"
            rdir.mkdir(exist_ok=True)

            # 1. Builder (skipped in the first round of --resume: the work is already there)
            if resume and rnd == 1:
                rec.notes.append("resumed: builder skipped")
            elif rnd == 1:
                prompt, resume_session = builder_prompt, None
            else:
                fix = render("fix.md", round=rnd, max_rounds=max_rounds, prompt_id=p.id,
                             title=p.title, feedback=feedback, report_path=rel_report,
                             python=self.o.python)
                prompt, resume_session = fix, session
                if not session:  # could not resume: send everything again
                    prompt = builder_prompt + "\n\n---\n\n" + fix
            if not (resume and rnd == 1):
                self.run_builder(rnd, max_rounds, prompt, resume_session, builder_prompt,
                                 rdir, rec, p.id)
                session = rec.session or session

            # Make sure the pipeline is still on the branch the builder was told to use.
            current = self.git("rev-parse", "--abbrev-ref", "HEAD").out.strip()
            if current != branch:
                self.state.set(p.id, status=NEEDS_HUMAN, reason=f"builder left branch for {current}")
                raise PipelineStop(f"The builder switched to branch {current}; expected {branch}.")
            if self.git("rev-list", "--count", f"{self.base}..HEAD").out.strip() != "0":
                self.state.set(p.id, status=NEEDS_HUMAN, reason="builder made commits")
                raise PipelineStop("The builder made its own commits, which it is told not to do. "
                                   f"Inspect branch {branch}.")

            if not report_path.exists():
                report_path.write_text(
                    "## Summary\n\n_(The builder did not write a report file; this is its "
                    "final message.)_\n\n" + rec.builder_result, encoding="utf-8")
                rec.notes.append("builder wrote no report")
            shutil.copy(report_path, rdir / "report.md")

            # 2. Stage everything and capture the diff.
            self.git("add", "-A")
            stat = self.git("diff", "--cached", "--stat", self.base).out
            diff = self.git("diff", "--cached", self.base).out
            (rdir / "diff.patch").write_text(diff, encoding="utf-8")
            if not diff.strip():
                rec.notes.append("empty diff")
                feedback = ("You did not change any files. Implement the task; if you believe "
                            "nothing needs to change, explain why with evidence in the report.")
                self.log("    no changes made; sending back to builder")
                continue

            # 3. Checks (run by the pipeline, not trusted from the report).
            checks_path = rdir / "checks.md"
            ok, summary = self.run_checks(checks_path, frontend=self.frontend_touched())
            self.git("add", "-A")  # build steps may touch tracked files
            rec.checks_ok = ok
            if not ok:
                feedback = ("The pipeline ran the checks and some FAILED. Fix them before "
                            "anything else.\n\n" + checks_path.read_text(encoding="utf-8"))
                self.log("    checks failed; sending results back to builder")
                continue

            # 4. Reviewer
            prev = ""
            if last_verdict:
                prev = ("\n- Your previous review (the builder was asked to address it): "
                        f"`{(pdir / f'round-{rnd - 1}' / 'verdict.json').relative_to(self.repo)}`")
            review_prompt = render(
                "reviewer.md", prompt_id=p.id, title=p.title, body=p.body,
                preamble=self.preamble, report_path=rel_report, base=self.base,
                diff_path=(rdir / "diff.patch").relative_to(self.repo),
                diff_stat_lines=max(0, len(stat.strip().splitlines()) - 1),
                checks_path=checks_path.relative_to(self.repo), checks_summary=summary,
                round=rnd, max_rounds=max_rounds, previous_review_note=prev,
                python=self.o.python)
            schema = (TEMPLATES_DIR / "verdict.schema.json").read_text(encoding="utf-8")
            schema = json.dumps(json.loads(schema), separators=(",", ":"))
            self.log(f"    reviewer ({self.cfg['models']['reviewer']}) reviewing")
            before = self.worktree_fingerprint()
            verdict = None
            for attempt in (1, 2):
                vdata = self.claude(prompt=review_prompt, model=self.cfg["models"]["reviewer"],
                                    section="reviewer",
                                    log_prefix=rdir / ("reviewer" if attempt == 1 else "reviewer-retry"),
                                    schema=schema,
                                    timeout_min=self.cfg["loop"]["reviewer_timeout_min"])
                rec.cost_usd += vdata["_cost"]
                verdict = self.parse_verdict(vdata)
                if verdict:
                    break
                why = (str(vdata.get("result") or "").strip().splitlines() or ["empty reply"])[0]
                why = f"{'error: ' if vdata.get('is_error') else ''}{why[:200]}"
                self.log(f"    reviewer gave no usable verdict ({why})"
                         + ("; asking once more" if attempt == 1 else ""))
            if self.worktree_fingerprint() != before:
                self.state.set(p.id, status=NEEDS_HUMAN, reason="reviewer modified files")
                raise PipelineStop("The reviewer changed files in the working tree, which it must "
                                   f"not do. Inspect branch {branch}.")
            if not verdict:
                self.state.set(p.id, status=NEEDS_HUMAN, reason="no reviewer verdict")
                raise PipelineStop(f"The reviewer did not return a verdict twice. See {rdir}.\n"
                                   f"  The work is kept, uncommitted, on {branch}. To review it "
                                   f"again: --resume {p.id}")
            (rdir / "verdict.json").write_text(json.dumps(verdict, indent=2), encoding="utf-8")
            rec.verdict = verdict["verdict"]
            last_verdict = verdict
            must = sum(1 for c in verdict["changes"] if c.get("severity") == "must")
            self.log(f"    verdict: {verdict['verdict']} ({must} must-fix) "
                     f"${rec.cost_usd:.2f} this round")

            if verdict["verdict"] == "APPROVE":
                self.write_round_log(pdir, records)
                return self.ship(p, branch, report_path, verdict, records)
            if verdict["verdict"] == "BLOCKED":
                self.write_round_log(pdir, records)
                self.state.set(p.id, status=NEEDS_HUMAN,
                               reason="reviewer: " + verdict.get("blocked_reason", verdict["summary"]))
                raise PipelineStop(
                    f"Reviewer marked {p.id} BLOCKED: "
                    f"{verdict.get('blocked_reason') or verdict['summary']}\n"
                    f"Work is left uncommitted on {branch}. "
                    f"Fix it by hand and run --ship {p.id}, or --restart {p.id}.")
            feedback = self.feedback_from_verdict(verdict)

        self.write_round_log(pdir, records)
        self.state.set(p.id, status=NEEDS_HUMAN, reason=f"not approved after {max_rounds} rounds")
        raise PipelineStop(
            f"{p.id} was not approved after {max_rounds} rounds.\n"
            f"  Last feedback: {(pdir / f'round-{max_rounds}').relative_to(self.repo)}\n"
            f"  The work is left uncommitted on {branch} for you to inspect.\n"
            f"  Fix it by hand, then: --ship {p.id}   (runs checks, commits, opens and merges the PR)\n"
            f"  Or start over:        --restart {p.id}")

    def run_builder(self, rnd: int, max_rounds: int, prompt: str, resume_session: str | None,
                    builder_prompt: str, rdir: Path, rec: "RoundRecord", pid: str) -> None:
        self.log(f"  round {rnd}/{max_rounds}: builder ({self.cfg['models']['builder']}) working")
        t0 = time.time()
        data = self.claude(prompt=prompt, model=self.cfg["models"]["builder"],
                           section="builder", log_prefix=rdir / "builder",
                           resume=resume_session,
                           timeout_min=self.cfg["loop"]["builder_timeout_min"])
        if data.get("is_error") and resume_session:
            self.log("    resume failed; retrying with a fresh builder session")
            data = self.claude(prompt=builder_prompt + "\n\n---\n\n" + prompt,
                               model=self.cfg["models"]["builder"], section="builder",
                               log_prefix=rdir / "builder-fresh",
                               timeout_min=self.cfg["loop"]["builder_timeout_min"])
        rec.cost_usd += data["_cost"]
        rec.session = data.get("session_id")
        if rec.session:
            self.state.set(pid, session=rec.session)
        rec.builder_result = data.get("result") or ""
        self.log(f"    builder finished in {(time.time() - t0) / 60:.1f} min, "
                 f"${data['_cost']:.2f}{' (reported an error)' if data.get('is_error') else ''}")

    def write_round_log(self, pdir: Path, records: list[RoundRecord]) -> None:
        (pdir / "rounds.json").write_text(
            json.dumps([r.__dict__ for r in records], indent=2), encoding="utf-8")

    # ---- shipping --------------------------------------------------------- #

    def pr_body(self, p: Prompt, report_path: Path, verdict: dict | None,
                records: list[RoundRecord], approved_by: str) -> str:
        parts = [report_path.read_text(encoding="utf-8").strip() if report_path.exists()
                 else "_(no builder report)_", ""]
        if verdict:
            parts += ["## Independent review", "",
                      f"**{verdict['verdict']}** by `{self.cfg['models']['reviewer']}` "
                      f"after {len(records)} round(s). {verdict.get('summary', '')}", ""]
            if verdict.get("acceptance"):
                parts += ["| Acceptance check | Status | Evidence |", "|---|---|---|"]
                for a in verdict["acceptance"]:
                    cell = lambda s: str(s).replace("|", "\\|").replace("\n", " ")
                    parts.append(f"| {cell(a['check'])} | {a['status']} | {cell(a['evidence'])} |")
                parts.append("")
            should = [c for c in verdict["changes"] if c.get("severity") != "must"]
            if should:
                parts += ["Non-blocking suggestions:", ""]
                parts += [f"- {c['issue']} ({c['fix']})" for c in should]
                parts.append("")
        parts += ["---", f"_Built by `tools/pipeline` from prompt {p.id}. Builder "
                  f"`{self.cfg['models']['builder']}`; approved by {approved_by}._"]
        return "\n".join(parts)

    def ship(self, p: Prompt, branch: str, report_path: Path, verdict: dict | None,
             records: list[RoundRecord], approved_by: str | None = None) -> str:
        approved_by = approved_by or f"reviewer `{self.cfg['models']['reviewer']}`"
        pdir = report_path.parent
        msg = f"{p.id}: {p.title}\n\n"
        if verdict and verdict.get("summary"):
            msg += verdict["summary"].strip() + "\n\n"
        msg += (f"Automated pipeline: builder {self.cfg['models']['builder']}, "
                f"approved by {approved_by.replace('`', '')}, {len(records)} round(s).\n")
        self.git("add", "-A")
        r = run(["git", "commit", "-q", "-F", "-"], self.repo, input=msg, timeout=300)
        if not r.ok and "nothing to commit" not in r.text:
            raise PipelineStop("git commit failed:\n" + r.text)
        sha = self.git("rev-parse", "--short", "HEAD").out.strip()
        self.log(f"  committed {sha} on {branch}")

        if self.o.no_push:
            self.state.set(p.id, status=COMMITTED, commit=sha)
            raise PipelineStop(f"--no-push: {p.id} is committed on {branch} ({sha}) and not pushed. "
                               "Push and open the PR yourself, or rerun without --no-push and "
                               f"--ship {p.id}.")

        for attempt in range(4):
            r = self.git("push", "-u", self.remote, branch, check=False, timeout=300)
            if r.ok:
                break
            self.log(f"    push failed (attempt {attempt + 1}); retrying")
            time.sleep(2 ** (attempt + 1))
        else:
            raise PipelineStop("git push failed:\n" + r.text)
        self.log(f"  pushed {branch}")

        body_path = pdir / "pr-body.md"
        body_path.write_text(self.pr_body(p, report_path, verdict, records, approved_by),
                             encoding="utf-8")
        existing = self.gh("pr", "view", branch, "--json", "url,state", check=False)
        url = None
        if existing.ok:
            info = json.loads(existing.out)
            if info.get("state") == "OPEN":
                url = info["url"]
                self.gh("pr", "edit", url, "--body-file", str(body_path))
        if not url:
            r = self.gh("pr", "create", "--base", self.base, "--head", branch,
                        "--title", f"{p.id}: {p.title}", "--body-file", str(body_path))
            url = r.out.strip().splitlines()[-1]
        self.log(f"  PR: {url}")
        self.state.set(p.id, status=PR_OPEN, pr=url, commit=sha)

        if not p.auto_merge:
            raise PipelineStop(
                f"{p.id} needs you before it merges: {p.note or 'auto_merge is off for it'}\n"
                f"  Review {url}, merge it yourself, then rerun the pipeline to continue.")

        if self.cfg["ship"].get("wait_for_ci", True):
            self.wait_for_ci(p, url)

        if self.o.confirm_merge:
            ans = input(f"  Merge {url}? [y/N] ").strip().lower()
            if ans not in ("y", "yes"):
                raise PipelineStop(f"Not merged. {url} is open; merge it and rerun to continue.")

        method = self.cfg["ship"].get("merge_method", "squash")
        self.gh("pr", "merge", url, f"--{method}", "--delete-branch")
        self.log(f"  merged {url}")
        self.state.set(p.id, status=MERGED, pr=url)
        self.sync_base()
        return url

    def wait_for_ci(self, p: Prompt, url: str) -> None:
        deadline = time.time() + self.cfg["ship"].get("ci_timeout_min", 30) * 60
        time.sleep(int(os.environ.get("PIPELINE_CI_GRACE_SECONDS", "20")))
        announced = False
        while True:
            r = self.gh("pr", "checks", url, check=False, timeout=120)
            if "no checks reported" in r.text.lower():
                self.log("  no CI checks on this PR; merging without waiting")
                return
            if r.code == 0:
                self.log("  CI checks passed")
                return
            if r.code == 8:  # gh: checks pending
                if not announced:
                    self.log("  waiting for CI checks")
                    announced = True
                if time.time() > deadline:
                    self.state.set(p.id, status=PR_OPEN, reason="CI timed out")
                    raise PipelineStop(f"CI did not finish in time on {url}. "
                                       "Merge it once green, then rerun to continue.")
                time.sleep(30)
                continue
            self.state.set(p.id, status=PR_OPEN, reason="CI failed")
            raise PipelineStop(f"CI failed on {url}:\n{tail(r.text, 30)}\n"
                               "Fix it on the branch (or let the pipeline rerun with "
                               f"--restart {p.id}), merge, then rerun to continue.")

    def sync_base(self) -> None:
        self.git("checkout", self.base)
        self.git("pull", "--ff-only", self.remote, self.base)

    def refresh_open_pr(self, pid: str) -> str:
        """If a PR we left open has been merged by a human, record that."""
        entry = self.state.get(pid)
        if entry.get("status") != PR_OPEN or not entry.get("pr") or self.o.no_push:
            return entry.get("status", PENDING)
        r = self.gh("pr", "view", entry["pr"], "--json", "state", check=False)
        if r.ok and json.loads(r.out).get("state") == "MERGED":
            self.state.set(pid, status=MERGED)
            self.log(f"{pid}: PR was merged by hand; continuing")
            if not self.o.dry_run:
                self.sync_base()
            return MERGED
        return PR_OPEN

    # ---- manual ship ------------------------------------------------------- #

    def ship_by_hand(self, p: Prompt) -> str:
        branch = self.branch_for(p)
        current = self.git("rev-parse", "--abbrev-ref", "HEAD").out.strip()
        if current != branch:
            if self.git("status", "--porcelain").out.strip():
                raise PipelineStop(f"You are on {current} with uncommitted changes; "
                                   f"--ship {p.id} expects branch {branch}.")
            self.git("checkout", branch)
        pdir = self.run_dir / p.id
        pdir.mkdir(parents=True, exist_ok=True)
        # Reuse the latest report from an earlier run, if any.
        reports = sorted(self.state_dir.glob(f"runs/*/{p.id}/report.md"))
        report_path = pdir / "report.md"
        if reports and reports[-1] != report_path:
            shutil.copy(reports[-1], report_path)
        self.git("add", "-A")
        ok, _ = self.run_checks(pdir / "checks.md", frontend=self.frontend_touched())
        if not ok:
            raise PipelineStop(f"Checks fail, so {p.id} was not shipped. See "
                               f"{(pdir / 'checks.md').relative_to(self.repo)}.")
        if self.o.dry_run:
            self.log(f"[dry-run] checks pass; would commit, push, open and merge {p.id}")
            return "dry-run"
        return self.ship(p, branch, report_path, None, [RoundRecord(0)],
                         approved_by="a human (--ship)")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Run the IBPS prompts through a builder -> reviewer -> PR pipeline.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Examples:\n"
               "  tools/pipeline/run.sh --dry-run\n"
               "  tools/pipeline/run.sh --only P01\n"
               "  tools/pipeline/run.sh --from P05 --to P08\n"
               "  tools/pipeline/run.sh --status\n")
    sel = ap.add_argument_group("which prompts")
    sel.add_argument("--from", dest="start", help="start at this prompt (e.g. P05)")
    sel.add_argument("--to", dest="end", help="stop after this prompt")
    sel.add_argument("--only", help="run just this one prompt")
    act = ap.add_argument_group("actions")
    act.add_argument("--dry-run", action="store_true",
                     help="show what would happen; no claude calls, no git changes, no GitHub")
    act.add_argument("--status", action="store_true", help="print each prompt's state and exit")
    act.add_argument("--ship", metavar="PID",
                     help="you fixed this prompt by hand: run checks, then commit, push, PR, merge")
    act.add_argument("--resume", metavar="PID",
                     help="continue a stopped prompt from the work left on its branch: "
                          "checks, review, then the usual rounds")
    act.add_argument("--restart", metavar="PID",
                     help="delete this prompt's old branch and run it from scratch")
    act.add_argument("--no-push", action="store_true",
                     help="commit locally after approval and stop; nothing is pushed")
    act.add_argument("--confirm-merge", action="store_true",
                     help="ask y/N in the terminal before every merge")
    cfg = ap.add_argument_group("overrides (defaults come from config.toml)")
    cfg.add_argument("--config", type=Path, default=HERE / "config.toml")
    cfg.add_argument("--repo", type=Path, help="repository root (default: this repo)")
    cfg.add_argument("--prompts-dir", type=Path, default=PROMPTS_DIR,
                     help="folder with preamble.md and P01.md.. (default: tools/pipeline/prompts)")
    cfg.add_argument("--builder-model")
    cfg.add_argument("--reviewer-model")
    cfg.add_argument("--max-rounds", type=int)
    cfg.add_argument("--base")
    cfg.add_argument("--no-wait-ci", action="store_true")
    cfg.add_argument("--claude-bin", default=os.environ.get("PIPELINE_CLAUDE_BIN", "claude"))
    cfg.add_argument("--gh-bin", default=os.environ.get("PIPELINE_GH_BIN", "gh"))
    cfg.add_argument("--python", default=None,
                     help="python used for the tests (default: this interpreter if it has the "
                          "backend's dependencies, else .venv/ or venv/ in the repo)")
    return ap.parse_args(argv)


def default_repo() -> Path:
    r = run(["git", "rev-parse", "--show-toplevel"], HERE)
    if not r.ok:
        raise SystemExit("Cannot find the repository root; pass --repo.")
    return Path(r.out.strip())


def print_status(state: State, prompts: list[Prompt]) -> None:
    for p in prompts:
        e = state.get(p.id)
        extra = e.get("pr") or e.get("reason") or ""
        print(f"{p.id}  {e['status']:<18} {p.title}{'  ' + extra if extra else ''}")


def main(argv: list[str] | None = None) -> int:
    a = parse_args(argv)
    cfg = load_config(a.config)
    if a.builder_model:
        cfg["models"]["builder"] = a.builder_model
    if a.reviewer_model:
        cfg["models"]["reviewer"] = a.reviewer_model
    if a.max_rounds:
        cfg["loop"]["max_rounds"] = a.max_rounds
    if a.base:
        cfg["git"]["base_branch"] = a.base
    if a.no_wait_ci:
        cfg["ship"]["wait_for_ci"] = False
    if cfg["models"]["builder"] == cfg["models"]["reviewer"]:
        print("Warning: builder and reviewer use the same model.", file=sys.stderr)

    repo = (a.repo or default_repo()).resolve()
    prompts = load_prompts(a.prompts_dir)
    by_id = {p.id: p for p in prompts}
    state_path = repo / STATE_DIRNAME / "state.json"
    p00 = State(state_path).get("P00") if state_path.exists() else {}
    if p00.get("branch"):  # the pipeline's own fix-main task, if one ran
        by_id["P00"] = Prompt(id="P00", title="Fix failing tests on main", body="",
                              branch=p00["branch"])

    if a.status:
        print_status(State(repo / STATE_DIRNAME / "state.json"), prompts)
        return 0

    opts = Opts(repo=repo, cfg=cfg, dry_run=a.dry_run, no_push=a.no_push,
                confirm_merge=a.confirm_merge, claude_bin=a.claude_bin, gh_bin=a.gh_bin,
                python=a.python, python_explicit=a.python,
                prompts_dir=a.prompts_dir.resolve())
    pl = Pipeline(opts)
    lock = pl.state_dir / "lock"
    if lock.exists() and not a.dry_run:
        print(f"Another run seems to be active ({lock} exists, pid {lock.read_text().strip()}). "
              "Delete the file if that run is gone.", file=sys.stderr)
        return 2
    if not a.dry_run:
        lock.write_text(str(os.getpid()))
    pl.log(f"Run {pl.run_id}: builder={cfg['models']['builder']} "
           f"reviewer={cfg['models']['reviewer']} max_rounds={cfg['loop']['max_rounds']}"
           f"{' DRY RUN' if a.dry_run else ''}")
    try:
        if a.ship:
            pid = normalise_id(a.ship)
            pl.preflight(allow_dirty=True)
            pl.ship_by_hand(by_id[pid])
            start_after = pid
        else:
            start_after = None

        restart = normalise_id(a.restart) if a.restart else None
        resume = normalise_id(a.resume) if a.resume else None
        if resume and (restart or a.ship):
            raise PipelineStop("--resume cannot be combined with --restart or --ship.")
        ids = [p.id for p in prompts]
        lo = (normalise_id(a.only or a.start) if (a.only or a.start)
              else (restart or resume or ids[0]))
        hi = normalise_id(a.only or a.end) if (a.only or a.end) else ids[-1]
        if lo not in by_id or hi not in by_id:
            raise PipelineStop(f"Unknown prompt in range {lo}..{hi}")
        selected = [p for p in prompts if lo <= p.id <= hi]
        if start_after:
            selected = [p for p in selected if p.id > start_after]

        # Before touching git, make sure nothing earlier is waiting for a human.
        todo = []
        for p in selected:
            status = pl.refresh_open_pr(p.id)
            if status == MERGED:
                pl.log(f"{p.id}: already merged, skipping")
                continue
            if status in (PR_OPEN, COMMITTED) and p.id != restart:
                where = pl.state.get(p.id).get("pr") or pl.branch_for(p)
                raise PipelineStop(f"{p.id} is waiting for you to merge it ({where}). "
                                   "Merge it, then rerun to continue.")
            if status in (NEEDS_HUMAN, RUNNING) and p.id not in (restart, resume) and not todo:
                reason = pl.state.get(p.id).get("reason") or "an earlier run stopped mid-way"
                raise PipelineStop(f"{p.id} is waiting for you ({reason}).\n"
                                   f"  Continue from its work (checks, then review)?  --resume {p.id}\n"
                                   f"  Fixed it by hand?  --ship {p.id}\n"
                                   f"  Start it over?     --restart {p.id}")
            if p.id == resume and status not in (NEEDS_HUMAN, RUNNING):
                raise PipelineStop(f"{p.id} has no stopped work to resume (status: {status}). "
                                   f"Run it with --only {p.id}.")
            todo.append(p)

        if restart:
            # Throw away the uncommitted work the pipeline left on that branch.
            branch = pl.branch_for(by_id[restart])
            cur = pl.git("rev-parse", "--abbrev-ref", "HEAD").out.strip()
            if cur == branch and not a.dry_run:
                pl.git("reset", "--hard", "-q")
                pl.git("clean", "-fdq")
            if not a.dry_run:
                pl.state.set(restart, status=PENDING, reason="")
            if restart == "P00":
                # A new fix-main task starts by itself when the baseline is still red.
                if not a.dry_run:
                    pl.git("checkout", "-q", cfg["git"]["base_branch"])
                    pl.git("branch", "-D", branch, check=False)
                restart = None

        if not a.ship:
            pl.preflight(allow_dirty=bool(resume))

        for p in todo:
            pl.run_prompt(p, restart=(p.id == restart), resume=(p.id == resume))
        pl.log(f"Done. Total spend this run: ${pl.total_cost:.2f}")
        return 0
    except PipelineStop as e:
        pl.log(f"STOPPED: {e}")
        pl.log(f"Total spend this run: ${pl.total_cost:.2f}. Logs: {pl.run_dir}")
        return 1
    except KeyboardInterrupt:
        pl.log("Interrupted. The current prompt's work is left uncommitted on its branch; "
               "continue it with --resume PNN.")
        return 130
    finally:
        if not a.dry_run and lock.exists():
            lock.unlink()


if __name__ == "__main__":
    sys.exit(main())
