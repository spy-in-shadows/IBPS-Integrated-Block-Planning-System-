"""
The demo path shows the benchmark's demo-fixture row with no manual step (P21).

Loading the demo fixture (a new workspace, or "Reset to Demo Fixture") generates the
optimized plan with whole-window possessions, the setting the benchmark runs. The
Comparison page (GET /api/plans/comparison) then shows, KPI for KPI, the numbers of
"Illustrative scenario: demo fixture" in results/benchmark.md, which docs/DEMO_SCRIPT.md
quotes. Other datasets keep the default flexible block timing (test_api_endpoints.py,
test_api_dataset_switching).
"""

import json
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import benchmark
from app.domain.enums import Line
from app.domain.models import PlanMetrics
from app.main import app
from app.services.state_service import WORKSPACE_HEADER

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial

BENCHMARK_JSON = Path(__file__).resolve().parents[2] / "results" / "benchmark.json"
PLAN_KPIS = [k for k in benchmark.KPIS if not k.timing]

# The walkthrough examples (docs/DEMO_SCRIPT.md). Night 4's UP-line block on CSTM-KYN
# serves the critical point machine and Engineering work at KM 40-50; the three
# departments' DN-line work at CSTM-KYN KM 30-40 shares one DN-line block (which night is
# a solver tie-break).
NIGHT_4 = "BLK-CK-NIGHT-04-UP"
NIGHT_4_TASKS = ("TASK-SNT-009", "TASK-ENG-012")
CLUBBED_TASKS = ("TASK-ENG-007", "TASK-SNT-005", "TASK-TRD-006")
NO_WINDOW = ("TASK-SNT-001", "TASK-TRD-001")


@pytest.fixture
def client():
    return TestClient(app, headers={WORKSPACE_HEADER: f"demo-path-{uuid.uuid4().hex[:12]}"})


@pytest.fixture(scope="module")
def fixture_row():
    return json.loads(BENCHMARK_JSON.read_text())["illustrative_scenario"]


def _kpis(metrics_json):
    metrics = PlanMetrics(**metrics_json)
    return {k.key: round(float(k.extract(metrics)), 4) for k in PLAN_KPIS}


def _check_screen_matches_benchmark(client, row):
    latest = client.get("/api/plans/latest").json()
    assert latest["block_timing"] == "fixed"
    assert latest["solver_status"] == row["optimiser"]["solver_status"] == "OPTIMAL"

    comparison = client.get("/api/plans/comparison").json()
    assert comparison["optimized_plan_id"] == latest["plan_id"]
    optimized = comparison["optimized_metrics"]
    assert _kpis(optimized) == {k.key: row["optimiser"][k.key] for k in PLAN_KPIS}
    assert optimized["scheduled_tasks_count"] == row["optimiser"]["tasks_scheduled"]
    assert optimized["blocks_used_count"] == row["optimiser"]["blocks_used"]

    # Every baseline, and so the strongest-baseline column, is the benchmark's too.
    baselines = {b["strategy"]: b for b in comparison["baselines"]}
    assert set(baselines) == set(row["baselines"])
    for name, summary in baselines.items():
        expected = row["baselines"][name]
        assert _kpis(summary["metrics"]) == {k.key: expected[k.key] for k in PLAN_KPIS}, name
        assert summary["scheduled_tasks_count"] == expected["tasks_scheduled"], name
        assert summary["blocks_used_count"] == expected["blocks_used"], name


def test_new_workspace_shows_the_benchmark_fixture_row(client, fixture_row):
    _check_screen_matches_benchmark(client, fixture_row)


def test_reset_to_demo_fixture_shows_the_benchmark_fixture_row(client, fixture_row):
    # A planner generated another plan (default profile, flexible block timing) ...
    res = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "balanced"})
    assert res.status_code == 200 and res.json()["block_timing"] == "flexible"
    # ... and "Reset to Demo Fixture" brings back the benchmark's plan.

    res = client.post("/api/ingest/reset-demo")
    assert res.status_code == 200, res.text
    _check_screen_matches_benchmark(client, fixture_row)


def test_demo_plan_has_the_two_walkthrough_examples(client):
    plan = client.get("/api/plans/latest").json()
    block_of = {st["task_id"]: st["block_id"] for st in plan["scheduled_tasks"]}
    # One shared DN-line possession for Engineering, S&T and TRD work at CSTM-KYN KM 30-40.
    assert len({block_of[t] for t in CLUBBED_TASKS}) == 1
    assert block_of[CLUBBED_TASKS[0]].startswith("BLK-CK-NIGHT-") and block_of[CLUBBED_TASKS[0]].endswith("-DN")
    for task_id in NIGHT_4_TASKS:
        assert block_of[task_id] == NIGHT_4
    # P30: KYN-PUN's windows are the KYN-KJT timetable's gaps. The TRD power block at
    # KM 100-110 needs both lines, which are never clear together for an hour, and the S&T
    # job there (90 min) is longer than any UP-line gap, so neither IBPS nor the baseline
    # can do them this week. (Until P29 IBPS left them out to spare trains; the baseline
    # booked them through the trains.)
    for task_id in NO_WINDOW:
        assert task_id in plan["unscheduled_tasks"]
    # The critical point machine every greedy baseline leaves out is done on night 4.
    assert block_of["TASK-SNT-009"] == "BLK-CK-NIGHT-04-UP"
    baseline = client.get("/api/plans/latest", params={"plan_type": "baseline"}).json()
    assert "TASK-SNT-009" in baseline["unscheduled_tasks"]
    # Every baseline gives night 4 to the rail renewal; IBPS moves it to a later night (which
    # one depends on solver tie-breaks), still before its deadline.
    baseline_block_of = {st["task_id"]: st["block_id"] for st in baseline["scheduled_tasks"]}
    assert baseline_block_of["TASK-ENG-010"] == "BLK-CK-NIGHT-04-UP"
    for task_id in NO_WINDOW:
        assert task_id in baseline["unscheduled_tasks"]
    blocks = {b["block_id"]: b for b in client.get("/api/blocks").json()}
    task = next(t for t in client.get("/api/tasks").json() if t["task_id"] == "TASK-ENG-010")
    night_4 = blocks["BLK-CK-NIGHT-04-UP"]
    renewal_block = blocks[block_of["TASK-ENG-010"]]
    assert datetime.fromisoformat(renewal_block["start_time"]) >= datetime.fromisoformat(night_4["end_time"])
    assert datetime.fromisoformat(renewal_block["end_time"]) <= datetime.fromisoformat(task["deadline"])


def test_every_optimal_demo_plan_has_the_benchmark_kpis(fixture_row):
    """The screen cannot depend on how the solver breaks ties (it differs between machines):
    whichever optimal plan CP-SAT finds for the fixture, its KPIs are the benchmark's."""
    from app.data.generator import get_demo_fixture_data, get_demo_fixture_resources
    from app.metrics.evaluator import MetricsEvaluator
    from app.optimization.optimizer import BlockPlanOptimizer
    from app.scoring.priority_engine import PriorityEngine
    from app.services.plan_service import _profile_settings

    tasks, blocks, trains, goods, _ = get_demo_fixture_data()
    PriorityEngine().score_all(tasks)
    evaluator = MetricsEvaluator(tasks, blocks, trains, goods)
    expected = {k.key: fixture_row["optimiser"][k.key] for k in PLAN_KPIS}
    block_by_id = {b.block_id: b for b in blocks}
    task_by_id = {t.task_id: t for t in tasks}
    for seed in (1, 7, 23):
        config, _, block_timing = _profile_settings("fixed_windows")
        config.solver_settings = config.solver_settings.model_copy(update={"random_seed": seed})
        plan = BlockPlanOptimizer(
            tasks, blocks, trains, goods, config=config, resources=get_demo_fixture_resources()
        ).solve(block_timing=block_timing)
        metrics = evaluator.evaluate_plan(plan)
        assert {k.key: round(float(k.extract(metrics)), 4) for k in PLAN_KPIS} == expected, seed
        # The two walkthrough examples hold in every optimal plan too.
        block_of = {st.task_id: st.block_id for st in plan.scheduled_tasks}
        assert len({block_of[t] for t in CLUBBED_TASKS}) == 1, seed
        assert block_by_id[block_of[CLUBBED_TASKS[0]]].line == Line.DN, seed
        for task_id in NIGHT_4_TASKS:
            assert block_of[task_id] == NIGHT_4, seed
        for task_id in NO_WINDOW:
            assert task_id not in block_of, seed
        assert block_of["TASK-SNT-009"] == "BLK-CK-NIGHT-04-UP", seed
        # The rail renewal lands on a later night, before its deadline.
        renewal = block_by_id[block_of["TASK-ENG-010"]]
        assert renewal.start_time >= block_by_id["BLK-CK-NIGHT-04-UP"].end_time, seed
        assert renewal.end_time <= task_by_id["TASK-ENG-010"].deadline, seed


def test_workspaces_get_their_own_copy_of_the_demo_plans():
    a = TestClient(app, headers={WORKSPACE_HEADER: f"demo-path-{uuid.uuid4().hex[:12]}"})
    b = TestClient(app, headers={WORKSPACE_HEADER: f"demo-path-{uuid.uuid4().hex[:12]}"})
    plan_a, plan_b = a.get("/api/plans/latest").json(), b.get("/api/plans/latest").json()
    assert plan_a["plan_id"] != plan_b["plan_id"]
    assert plan_a["metrics"] == plan_b["metrics"]
    # A change in one workspace does not reach the other.
    task_id = plan_a["scheduled_tasks"][0]["task_id"]
    assert a.post(f"/api/plans/{plan_a['plan_id']}/pin", json={"task_id": task_id}).status_code == 200
    assert b.get("/api/plans/latest").json()["pinned_assignments"] == {}
    assert a.get("/api/plans/latest").json()["pinned_assignments"] == {task_id: plan_a["scheduled_tasks"][0]["block_id"]}
