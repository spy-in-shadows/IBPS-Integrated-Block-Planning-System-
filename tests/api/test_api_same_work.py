"""
Same-work mode over HTTP (P25): POST /api/plans/optimize with work_floor="best_baseline"
("Match greedy's work, use least track" on the Planning page). Guests may use it too, under
the same solve limits; the demo-fixture plan matches the benchmark's same-work line.
"""

import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import guest as guest_settings
from app.config import solve_time_cap_seconds
from app.main import app
from app.optimization import optimizer as optimizer_module
from app.optimization.optimizer import BlockPlanOptimizer
from app.services.state_service import WORKSPACE_HEADER

# serial: runs CP-SAT solves with wall-clock time limits.
pytestmark = pytest.mark.serial

BENCHMARK_JSON = Path(__file__).resolve().parents[2] / "results" / "benchmark.json"
SAME_WORK = {"horizon": "WEEKLY", "objective_profile": "fixed_windows", "work_floor": "best_baseline"}


def _client() -> TestClient:
    return TestClient(app, headers={WORKSPACE_HEADER: f"samework-{uuid.uuid4().hex[:12]}"})


def _fixture_line():
    return json.loads(BENCHMARK_JSON.read_text())["same_work"]["illustrative"]


def _check_same_work_plan(plan):
    assert plan["work_floor"] == "best_baseline"
    assert plan["work_slack_pct"] == 0
    assert plan["solver_status"] == "OPTIMAL"
    breakdown = plan["objective_breakdown"]
    for key in ("work_floor_critical_tasks", "work_floor_priority_points", "work_floor_kept_critical_tasks",
                "best_baseline_block_hours"):
        assert key in breakdown, key
    assert plan["metrics"]["critical_tasks_completed"] >= breakdown["work_floor_critical_tasks"]
    assert plan["metrics"]["total_block_hours"] <= breakdown["best_baseline_block_hours"]
    # The demo path matches the benchmark's demo-fixture same-work line.
    line = _fixture_line()
    assert plan["metrics"]["total_block_hours"] == line["same_work_block_hours"]
    assert breakdown["best_baseline_block_hours"] == line["baseline_block_hours"]
    assert plan["metrics"]["critical_tasks_completed"] == line["critical_tasks_done"]
    assert plan["scheduled_tasks_count"] == line["tasks_scheduled"]


def test_planner_generates_a_same_work_plan_and_reoptimise_keeps_it():
    client = _client()
    assert client.post("/api/ingest/reset-demo").status_code == 200
    # Work slack is ignored in same-work mode (recorded as 0).
    res = client.post("/api/plans/optimize", json={**SAME_WORK, "work_slack_pct": 3})
    assert res.status_code == 200, res.text
    plan = res.json()
    _check_same_work_plan(plan)
    created = [e for e in plan["audit_log"] if e["action"] == "CREATED"]
    assert created[0]["after"]["work_floor"] == "best_baseline"
    assert created[0]["after"]["work_slack_pct"] == 0

    assert client.get("/api/plans/latest").json()["work_floor"] == "best_baseline"
    again = client.post(f"/api/plans/{plan['plan_id']}/reoptimize", json={})
    assert again.status_code == 200, again.text
    assert again.json()["work_floor"] == "best_baseline"
    assert again.json()["metrics"]["total_block_hours"] == plan["metrics"]["total_block_hours"]


def test_default_plan_has_no_work_floor():
    client = _client()
    res = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "fixed_windows"})
    assert res.status_code == 200, res.text
    assert res.json()["work_floor"] == "none"
    assert "work_floor_critical_tasks" not in res.json()["objective_breakdown"]


def test_same_work_needs_an_objective():
    res = _client().post("/api/plans/optimize", json={**SAME_WORK, "objective_profile": "pure_csp"})
    assert res.status_code == 422, res.text
    assert "WORK_FLOOR_NEEDS_OBJECTIVE" in res.text


def test_unknown_work_floor_is_rejected():
    res = _client().post("/api/plans/optimize", json={**SAME_WORK, "work_floor": "greedy"})
    assert res.status_code == 422, res.text


@pytest.mark.real_auth
def test_guest_may_use_same_work_mode_under_the_guest_limits(monkeypatch):
    caps = []
    original = BlockPlanOptimizer.solve

    def spy(self, *args, **kwargs):
        caps.append((solve_time_cap_seconds(), kwargs.get("work_floor")))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(optimizer_module.BlockPlanOptimizer, "solve", spy)
    guest = _client()
    assert guest.get("/api/auth/config").json()["guest_mode"] is True
    assert guest.post("/api/ingest/reset-demo").status_code == 200
    caps.clear()

    # A guest asking for another profile still gets fixed_windows, and keeps the work floor.
    res = guest.post("/api/plans/optimize", json={**SAME_WORK, "objective_profile": "balanced"})
    assert res.status_code == 200, res.text
    plan = res.json()
    assert plan["block_timing"] == "fixed"
    _check_same_work_plan(plan)
    assert caps == [(guest_settings.DEFAULT_GUEST_SOLVE_TIME_LIMIT_SECONDS, "best_baseline")]
