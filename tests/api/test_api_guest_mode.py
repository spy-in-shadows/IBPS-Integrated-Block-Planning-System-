"""
Guest mode (P24): a visitor without a login can generate a plan on the demo fixture.

- In public demo mode an anonymous visitor with an X-Workspace-Id is a guest: they may
  generate plans, run what-if re-plans and reset to the demo fixture, in a guest workspace
  that is never saved. Approving, plan edits, uploads and dataset switches need a planner.
- Guest solves (optimise, what-if) are rate-limited per IP and per workspace (429 with
  Retry-After past the limit) and capped in CP-SAT time; guest optimisations always use
  the fixed_windows profile, so a guest sees the benchmark's demo-fixture row.
"""

import contextvars
import json
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import benchmark
from app.auth import guest as guest_settings
from app.auth import settings as auth_settings
from app.auth.guest import GUEST_ACTOR, GuestSolveLimiter
from app.config import set_solve_time_cap, solve_time_cap_seconds
from app.data.generator import get_demo_fixture_data
from app.db.store import get_store
from app.domain.models import PlanMetrics
from app.main import app
from app.optimization import optimizer as optimizer_module
from app.optimization.optimizer import BlockPlanOptimizer
from app.services.state_service import WORKSPACE_HEADER
from app.services.warmup_service import STATUS_DONE, solver_warmup

# real_auth: no stand-in planner, so a request without a token is a real guest.
# serial: runs CP-SAT solves with wall-clock time limits.
pytestmark = [pytest.mark.real_auth, pytest.mark.serial]

BENCHMARK_JSON = Path(__file__).resolve().parents[2] / "results" / "benchmark.json"
PLAN_KPIS = [k for k in benchmark.KPIS if not k.timing]

EMERGENCY = {
    "task": {
        "task_id": "EMG-GUEST-1",
        "department": "ENGINEERING",
        "corridor_id": "KYN-PUN",
        "severity": "CRITICAL",
        "duration_minutes": 60,
        "crew_required": 2,
    }
}


def _ws() -> str:
    return f"guest-{uuid.uuid4().hex[:12]}"


def _guest(ws=None, ip=None) -> TestClient:
    headers = {WORKSPACE_HEADER: ws or _ws()}
    if ip:
        headers["X-Forwarded-For"] = ip
    return TestClient(app, headers=headers)


def _optimize(client, profile="balanced"):
    return client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": profile})


@pytest.fixture
def solve_caps(monkeypatch):
    """Records the solve-time cap in force for every optimiser solve."""
    caps = []
    original = BlockPlanOptimizer.solve

    def spy(self, *args, **kwargs):
        caps.append(solve_time_cap_seconds())
        return original(self, *args, **kwargs)

    monkeypatch.setattr(optimizer_module.BlockPlanOptimizer, "solve", spy)
    return caps


# ------------------------------------------------------------------ what a guest may do


def test_guest_generates_a_plan_with_the_benchmark_demo_fixture_kpis(solve_caps):
    """Acceptance: guest generate -> 200, on the fixed_windows profile, whatever profile was
    asked for, with the KPIs of the benchmark's demo-fixture row."""
    guest = _guest()
    assert guest.get("/api/auth/config").json()["guest_mode"] is True
    assert guest.post("/api/ingest/reset-demo").status_code == 200
    assert guest.post("/api/plans/baseline").status_code == 200
    # The reset loads the demo fixture's initial plans: solved once per process and cached
    # (on a server, at start-up), so it is not a guest solve. Only the optimise below is.
    solve_caps.clear()

    res = _optimize(guest, profile="balanced")
    assert res.status_code == 200, res.text
    plan = res.json()
    assert plan["block_timing"] == "fixed"
    assert solve_caps == [guest_settings.DEFAULT_GUEST_SOLVE_TIME_LIMIT_SECONDS]

    row = json.loads(BENCHMARK_JSON.read_text())["illustrative_scenario"]["optimiser"]
    metrics = PlanMetrics(**plan["metrics"])
    assert {k.key: round(float(k.extract(metrics)), 4) for k in PLAN_KPIS} == {k.key: row[k.key] for k in PLAN_KPIS}

    review = guest.get(f"/api/plans/{plan['plan_id']}/review").json()
    assert review["status"] == "DRAFT"
    assert review["audit_log"][0]["actor"] == GUEST_ACTOR
    assert review["audit_log"][0]["after"]["objective_profile"] == "fixed_windows"


def test_guest_can_run_a_what_if_replan():
    guest = _guest()
    res = guest.post("/api/plans/what-if", json=EMERGENCY)
    assert res.status_code == 200, res.text
    assert res.json()["diff"]["emergency_task_id"] == "EMG-GUEST-1"


def test_guest_cannot_approve_edit_upload_or_switch(login):
    """Acceptance: guest approve -> 401; so are the other planner-only changes."""
    guest = _guest()
    plan_id = _optimize(guest).json()["plan_id"]
    planner_only = [
        (f"/api/plans/{plan_id}/status", {"status": "REVIEWED"}),
        (f"/api/plans/{plan_id}/status", {"status": "APPROVED"}),
        (f"/api/plans/{plan_id}/pin", {"task_id": "TASK-ENG-002"}),
        (f"/api/plans/{plan_id}/move", {"task_id": "TASK-ENG-002", "new_block_id": "BLK-CK-NIGHT-02-UP"}),
        (f"/api/plans/{plan_id}/reoptimize", {}),
        ("/api/ingest/csv", {"tasks_csv": "task_id\n"}),
        ("/api/datasets/switch", {"dataset_type": "full_dataset"}),
    ]
    for path, body in planner_only:
        res = guest.post(path, json=body)
        assert res.status_code == 401, (path, res.text)
    assert guest.get(f"/api/plans/{plan_id}/review").json()["status"] == "DRAFT"

    # A VIEWER login stays read-only: 403 on the guest actions too.
    viewer = TestClient(app, headers={WORKSPACE_HEADER: _ws(), **login(f"viewer-{uuid.uuid4().hex[:8]}", "VIEWER")})
    assert _optimize(viewer).status_code == 403
    assert viewer.post("/api/ingest/reset-demo").status_code == 403


def test_guest_needs_their_own_workspace():
    """Without a workspace id a guest is in the shared demo workspace, which stays read-only."""
    shared = TestClient(app)
    res = _optimize(shared)
    assert res.status_code == 403
    assert "read-only" in res.json()["error"]["message"]


def test_guest_mode_is_off_with_public_demo_off(monkeypatch):
    monkeypatch.setenv(auth_settings.ENV_PUBLIC_DEMO, "0")
    guest = _guest()
    assert guest.get("/api/auth/config").json()["guest_mode"] is False
    assert _optimize(guest).status_code == 401
    assert guest.post("/api/ingest/reset-demo").status_code == 401


def test_guest_workspace_is_not_saved_and_separate_from_the_planners(login, solve_caps):
    ws = _ws()
    guest = _guest(ws)
    plan_id = _optimize(guest).json()["plan_id"]
    assert get_store().load_workspace(ws) is None

    # A planner with the same workspace id has their own saved workspace without the guest's plan.
    planner = TestClient(app, headers={WORKSPACE_HEADER: ws, **login(f"planner-{uuid.uuid4().hex[:8]}", "PLANNER")})
    assert planner.get(f"/api/plans/{plan_id}/review").status_code == 404
    assert get_store().load_workspace(ws) is not None
    # Planner solves are not capped or rate-limited.
    solve_caps.clear()
    assert _optimize(planner, profile="fixed_windows").status_code == 200
    assert solve_caps == [None]


# ------------------------------------------------------------------ rate limit


def test_guest_solves_are_rate_limited_per_workspace_and_per_ip(monkeypatch):
    """Acceptance: 429 after the limit, with Retry-After and a friendly message."""
    monkeypatch.setenv(guest_settings.ENV_GUEST_SOLVE_LIMIT, "2")
    monkeypatch.setenv(guest_settings.ENV_GUEST_SOLVE_WINDOW_SECONDS, "600")
    ws = _ws()
    first = _guest(ws, ip="203.0.113.7")
    assert _optimize(first).status_code == 200
    assert first.post("/api/plans/what-if", json=EMERGENCY).status_code == 200

    res = _optimize(first)
    assert res.status_code == 429
    assert 1 <= int(res.headers["retry-after"]) <= 600
    message = res.json()["error"]["message"]
    assert message.startswith("Guest limit reached: 2 plan solves per 10 minutes.")
    assert "log in as a planner" in message
    assert first.post("/api/plans/what-if", json=EMERGENCY).status_code == 429

    # Same IP, new workspace: still limited (per IP).
    assert _optimize(_guest(ip="203.0.113.7")).status_code == 429
    # Same workspace, new IP: still limited (per workspace).
    assert _optimize(_guest(ws, ip="198.51.100.20")).status_code == 429
    # Cheap actions are not counted.
    assert first.post("/api/plans/baseline").status_code == 200
    assert first.post("/api/ingest/reset-demo").status_code == 200
    # Another visitor is not affected.
    assert _optimize(_guest(ip="198.51.100.21")).status_code == 200


def test_planners_are_not_rate_limited(monkeypatch, login):
    monkeypatch.setenv(guest_settings.ENV_GUEST_SOLVE_LIMIT, "1")
    planner = TestClient(app, headers={WORKSPACE_HEADER: _ws(), **login(f"planner-{uuid.uuid4().hex[:8]}", "PLANNER")})
    for _ in range(2):
        assert _optimize(planner, profile="fixed_windows").status_code == 200


def test_auth_config_reports_the_guest_limits(monkeypatch):
    monkeypatch.setenv(guest_settings.ENV_GUEST_SOLVE_LIMIT, "4")
    monkeypatch.setenv(guest_settings.ENV_GUEST_SOLVE_WINDOW_SECONDS, "300")
    monkeypatch.setenv(guest_settings.ENV_GUEST_SOLVE_TIME_LIMIT_SECONDS, "15")
    config = _guest().get("/api/auth/config").json()
    assert (config["guest_solve_limit"], config["guest_solve_window_seconds"], config["guest_solve_time_limit_seconds"]) == (4, 300, 15)


def test_default_guest_limits(monkeypatch):
    """The defaults README.md and docs/HOSTING.md quote: 6 solves per 10 minutes, 20 s per solve."""
    for name in (guest_settings.ENV_GUEST_SOLVE_LIMIT, guest_settings.ENV_GUEST_SOLVE_WINDOW_SECONDS,
                 guest_settings.ENV_GUEST_SOLVE_TIME_LIMIT_SECONDS):
        monkeypatch.delenv(name, raising=False)
    assert guest_settings.guest_solve_limit() == 6
    assert guest_settings.guest_solve_window_seconds() == 600
    assert guest_settings.guest_solve_time_limit_seconds() == 20


def test_bad_guest_limit_settings_are_rejected(monkeypatch):
    for value in ("0", "-1", "six"):
        monkeypatch.setenv(guest_settings.ENV_GUEST_SOLVE_LIMIT, value)
        with pytest.raises(ValueError):
            guest_settings.guest_solve_limit()


def test_limiter_sliding_window():
    now = [1000.0]
    limiter = GuestSolveLimiter(clock=lambda: now[0])
    keys = ("ip:a", "ws:1")
    assert limiter.try_acquire(keys, limit=2, window=60) is None
    now[0] += 10
    assert limiter.try_acquire(keys, limit=2, window=60) is None
    now[0] += 10
    # Full: the oldest solve (t=1000) leaves the window at t=1060, 40 s from now.
    assert limiter.try_acquire(keys, limit=2, window=60) == pytest.approx(40)
    # A refused call is not counted; another key sharing one full key is refused too.
    assert limiter.try_acquire(("ip:b", "ws:1"), limit=2, window=60) == pytest.approx(40)
    assert limiter.try_acquire(("ip:b", "ws:2"), limit=2, window=60) is None
    now[0] = 1060.0
    assert limiter.try_acquire(keys, limit=2, window=60) is None


def test_forwarded_for_picks_the_first_address():
    from starlette.requests import Request

    def request(headers, client=("10.0.0.9", 1)):
        raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
        return Request({"type": "http", "headers": raw, "client": client})

    assert guest_settings.client_ip(request({"X-Forwarded-For": "203.0.113.7, 10.1.1.1"})) == "203.0.113.7"
    assert guest_settings.client_ip(request({})) == "10.0.0.9"


# ------------------------------------------------------------------ solve-time cap


def test_solve_time_cap_bounds_both_passes():
    tasks, blocks, trains, goods, _ = get_demo_fixture_data()

    def solve_with_cap():
        set_solve_time_cap(0.5)
        opt = BlockPlanOptimizer(tasks, blocks, trains, goods)
        started = time.perf_counter()
        plan = opt.solve()
        return opt, plan, time.perf_counter() - started

    opt, plan, _ = contextvars.copy_context().run(solve_with_cap)
    assert opt.last_diagnostic_report.time_limit_seconds == 0.5
    # CP-SAT time across both passes stays inside the cap (plus scheduling slack).
    assert plan.objective_breakdown["solver_wall_time_seconds"] <= 0.5 + 0.25
    # The cap was set in a copied context only.
    assert solve_time_cap_seconds() is None


# ------------------------------------------------------------------ warm-up


def test_warm_endpoint_runs_one_tiny_solve_per_process():
    client = TestClient(app)
    first = client.post("/api/health/warm")
    assert first.status_code == 200
    assert first.json()["status"] in ("running", "done")
    solver_warmup.join(timeout=30)
    second = client.post("/api/health/warm").json()
    assert second["started"] is False
    assert second["status"] == STATUS_DONE
    assert second["seconds"] is not None


def test_download_links_reach_the_right_workspace(login):
    """Download links send only ?workspace_id= (no header, no login). A guest's link adds
    guest=1 and reads the guest workspace; a planner's link reads the saved workspace."""
    ws = _ws()
    guest_plan = _optimize(_guest(ws)).json()["plan_id"]
    planner = TestClient(app, headers={WORKSPACE_HEADER: ws, **login(f"planner-{uuid.uuid4().hex[:8]}", "PLANNER")})
    planner_plan = _optimize(planner, profile="fixed_windows").json()["plan_id"]

    link = TestClient(app)  # no header, no token: like a browser following a link
    assert link.get(f"/api/plans/{guest_plan}/export/csv", params={"workspace_id": ws, "guest": "1"}).status_code == 200
    assert link.get(f"/api/plans/{planner_plan}/export/csv", params={"workspace_id": ws}).status_code == 200
    assert link.get(f"/api/plans/{guest_plan}/export/csv", params={"workspace_id": ws}).status_code == 404
    assert link.get(f"/api/plans/{planner_plan}/export/csv", params={"workspace_id": ws, "guest": "1"}).status_code == 404
