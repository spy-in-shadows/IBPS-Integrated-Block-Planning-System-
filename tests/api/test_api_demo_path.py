"""
The demo path shows the benchmark's demo-fixture row with no manual step (P21).

Loading the demo fixture (a new workspace, or "Reset to Demo Fixture") generates the
optimized plan with whole-window possessions, the setting the benchmark runs. The
Comparison page (GET /api/plans/comparison) then shows, KPI for KPI, the numbers of
"Illustrative scenario: demo fixture" in results/benchmark.md, which docs/DEMO_SCRIPT.md
quotes. Other datasets keep the default flexible block timing.
"""

import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import benchmark
from app.domain.models import PlanMetrics
from app.main import app
from app.services.state_service import WORKSPACE_HEADER

BENCHMARK_JSON = Path(__file__).resolve().parents[2] / "results" / "benchmark.json"
PLAN_KPIS = [k for k in benchmark.KPIS if not k.timing]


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
    assert client.post("/api/datasets/switch", json={"dataset_type": "full_dataset"}).status_code == 200
    # The full dataset keeps the default profile: flexible block timing.
    assert client.get("/api/plans/latest").json()["block_timing"] == "flexible"

    res = client.post("/api/ingest/reset-demo")
    assert res.status_code == 200, res.text
    _check_screen_matches_benchmark(client, fixture_row)


def test_demo_plan_has_the_two_walkthrough_examples(client):
    plan = client.get("/api/plans/latest").json()
    block_of = {st["task_id"]: st["block_id"] for st in plan["scheduled_tasks"]}
    # One shared possession for Engineering, S&T and TRD work at KYN-PUN KM 100-110.
    for task_id in ("TASK-ENG-002", "TASK-SNT-001", "TASK-TRD-001"):
        assert block_of[task_id] == "BLK-KP-NIGHT-05"
    # The critical point machine every greedy baseline leaves out is done on night 4.
    assert block_of["TASK-SNT-009"] == "BLK-CK-NIGHT-04"
    baseline = client.get("/api/plans/latest", params={"plan_type": "baseline"}).json()
    assert "TASK-SNT-009" in baseline["unscheduled_tasks"]
