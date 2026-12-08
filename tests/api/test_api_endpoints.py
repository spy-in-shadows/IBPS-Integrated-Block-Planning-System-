"""
FastAPI Integration & Endpoint Unit Tests using TestClient.
Tests all REST endpoints, query filters, error handling, plan generation, what-if replanning, and determinism.
"""

import uuid
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.state_service import WORKSPACE_HEADER

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial


@pytest.fixture(scope="module")
def client():
    # A fresh private workspace (demo fixture) for this module; the shared default is read-only.
    return TestClient(app, headers={WORKSPACE_HEADER: f"test-api-endpoints-{uuid.uuid4().hex[:8]}"})


def test_api_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["system"] == "IBPS"
    assert data["data_mode"] == "synthetic"


def test_api_dashboard(client):
    response = client.get("/api/dashboard")
    assert response.status_code == 200
    data = response.json()
    assert "SYNTHETIC" in data["data_badge"]
    assert data["tasks"]["total"] == 29
    # One definition of critical: CRITICAL priority band or CRITICAL severity (6 by band,
    # plus one CRITICAL-severity task in a lower band), the "7 critical tasks" of the
    # benchmark's demo-fixture row. High counts HIGH-band tasks that are not critical.
    assert data["tasks"]["critical"] == 7
    tasks = client.get("/api/tasks").json()
    is_crit = [t["priority_band"] == "CRITICAL" or t["severity"] == "CRITICAL" for t in tasks]
    assert data["tasks"]["critical"] == sum(is_crit)
    assert data["tasks"]["high"] == sum(
        1 for t, c in zip(tasks, is_crit) if not c and t["priority_band"] == "HIGH"
    )
    # CSTM-KYN: 7 nights x (UP + DN) and one day window; KYN-PUN: its 14 timetable gaps (P30).
    assert data["blocks"]["available"] == 29
    assert len(data["metrics_summary"]) >= 5
    assert "ENGINEERING" in data["departments"]
    assert "KYN-PUN" in data["corridors"]


def test_dashboard_and_comparison_use_the_same_strongest_baseline_rule(client):
    """Both pages compare each KPI with the best of the three baselines and name it."""
    dashboard = {m["metric_name"]: m for m in client.get("/api/dashboard").json()["metrics_summary"]}
    comparison = {m["metric_name"]: m for m in client.get("/api/plans/comparison").json()["comparisons"]}
    assert dashboard.keys() == comparison.keys()
    for name, metric in comparison.items():
        dash = dashboard[name]
        for field in ("baseline_value", "optimized_value", "delta", "baseline_name", "baseline_values"):
            assert dash[field] == metric[field], (name, field)
        assert metric["baseline_name"] in ("siloed", "priority_first", "round_robin")
        values = metric["baseline_values"].values()
        best = max(values) if metric["higher_is_better"] else min(values)
        assert metric["baseline_value"] == best


def test_critical_counts_share_one_definition(client):
    """Dashboard critical count = the critical-tasks KPI's total = deferred-critical + done."""
    data = client.get("/api/dashboard").json()
    plan = client.get("/api/plans/comparison").json()["optimized_metrics"]
    assert plan["total_critical_tasks"] == data["tasks"]["critical"]
    assert plan["critical_tasks_completed"] + plan["deferred_critical_tasks"] == data["tasks"]["critical"]


def test_api_tasks_list_and_filters(client):
    # 1. Full list
    res_all = client.get("/api/tasks")
    assert res_all.status_code == 200
    tasks = res_all.json()
    assert len(tasks) == 29

    # 2. Filter by department
    res_eng = client.get("/api/tasks?department=ENGINEERING")
    assert res_eng.status_code == 200
    for t in res_eng.json():
        assert t["department"] == "ENGINEERING"

    # 3. Filter by priority band
    res_crit = client.get("/api/tasks?priority_band=CRITICAL")
    assert res_crit.status_code == 200
    assert len(res_crit.json()) == 6
    for t in res_crit.json():
        assert t["priority_band"] == "CRITICAL"

    # 4. Search keyword
    res_search = client.get("/api/tasks?search=FRACTURE")
    assert res_search.status_code == 200
    assert len(res_search.json()) >= 1
    assert "FRACTURE" in res_search.json()[0]["defect_type"]


def test_api_task_detail_valid_and_invalid(client):
    # Valid task detail
    res_valid = client.get("/api/tasks/TASK-ENG-001")
    assert res_valid.status_code == 200
    data = res_valid.json()
    assert data["task"]["task_id"] == "TASK-ENG-001"
    assert data["task"]["priority_band"] == "CRITICAL"
    assert len(data["candidate_evaluations"]) == 29
    # TASK-ENG-001 is 150 minutes of UP-line work: DN-line blocks are rejected for the line,
    # and the KYN-PUN UP-line timetable gaps (at most 1.25 h, P30) for the duration, so no
    # block can take it this week.
    assert data["feasible_blocks_count"] == 0
    by_block = {c["block_id"]: c for c in data["candidate_evaluations"]}
    assert by_block["BLK-KP-GAP-01-0245-DN"]["line"] == "DN"
    assert not by_block["BLK-KP-GAP-01-0245-DN"]["feasible"]
    assert any(r.startswith("LINE_MISMATCH") for r in by_block["BLK-KP-GAP-01-0245-DN"]["reasons"])
    up_gap = by_block["BLK-KP-GAP-01-0000-UP"]
    assert up_gap["line"] == "UP" and not up_gap["feasible"]
    assert any(r.startswith("DURATION_EXCEEDED") for r in up_gap["reasons"])

    # Invalid task ID (404)
    res_invalid = client.get("/api/tasks/TASK-DOES-NOT-EXIST")
    assert res_invalid.status_code == 404
    err = res_invalid.json()
    assert err["error"]["status_code"] == 404
    assert "not found" in err["error"]["message"].lower()


def test_api_blocks_list_and_detail(client):
    # Blocks list
    res_blocks = client.get("/api/blocks")
    assert res_blocks.status_code == 200
    blocks = res_blocks.json()
    assert len(blocks) == 29
    # P30: KYN-PUN's windows are its timetable's gaps, and both lines are never clear
    # together for an hour, so no block takes BOTH lines.
    assert {b["line"] for b in blocks} == {"UP", "DN"}

    # Filter by corridor
    res_kp = client.get("/api/blocks?corridor=KYN-PUN")
    assert res_kp.status_code == 200
    for b in res_kp.json():
        assert b["corridor_id"] == "KYN-PUN"

    # Block detail
    # The demo's night-4 UP-line block on CSTM-KYN: the critical point machine (S&T) and
    # Engineering work share it at KM 40-50 (docs/DEMO_SCRIPT.md).
    res_detail = client.get("/api/blocks/BLK-CK-NIGHT-04-UP")
    assert res_detail.status_code == 200
    detail = res_detail.json()
    assert detail["block"]["block_id"] == "BLK-CK-NIGHT-04-UP"
    assert detail["block"]["line"] == "UP"
    assert {t["line"] for t in detail["assigned_tasks"]} == {"UP"}
    assert len(detail["assigned_tasks"]) >= 2
    assert "Coordinated" in detail["clubbing_status_description"]

    # Invalid block ID (404)
    res_invalid = client.get("/api/blocks/BLK-UNKNOWN")
    assert res_invalid.status_code == 404


def test_api_plans_baseline_and_optimize(client):
    # Generate Baseline Plan
    res_base = client.post("/api/plans/baseline?horizon=WEEKLY")
    assert res_base.status_code == 200
    base_data = res_base.json()
    assert base_data["plan_type"] == "baseline"
    assert base_data["scheduled_tasks_count"] > 0

    # Generate Optimized Plan
    res_opt = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "balanced"})
    assert res_opt.status_code == 200
    opt_data = res_opt.json()
    assert opt_data["plan_type"] == "optimized"
    assert opt_data["solver_status"] in ("OPTIMAL", "FEASIBLE")
    assert opt_data["objective_value"] is not None
    assert opt_data["objective_value"] > 0
    # P30: KYN-PUN's windows are the KYN-KJT timetable's gaps, so neither plan runs a block
    # through a train, and the optimiser does at least the baseline's work again. (P29, with
    # trains in every KYN-PUN night block, asserted fewer train conflicts than the baseline
    # instead; both are now 0.)
    assert opt_data["metrics"]["train_conflicts_count"] == base_data["metrics"]["train_conflicts_count"] == 0
    assert opt_data["metrics"]["scheduled_tasks_count"] >= base_data["metrics"]["scheduled_tasks_count"]

    # Latest plan query
    res_latest = client.get("/api/plans/latest?plan_type=optimized")
    assert res_latest.status_code == 200
    assert res_latest.json()["plan_id"] == opt_data["plan_id"]


def test_api_plan_comparison(client):
    response = client.get("/api/plans/comparison")
    assert response.status_code == 200
    data = response.json()
    assert "baseline_plan_id" in data
    assert "optimized_plan_id" in data
    assert len(data["comparisons"]) >= 5
    for comp in data["comparisons"]:
        assert "metric_name" in comp
        assert "label" in comp
        assert isinstance(comp["delta"], (int, float))


def test_api_plan_comparison_uses_the_strongest_of_three_baselines_per_kpi(client):
    data = client.get("/api/plans/comparison").json()
    strategies = [b["strategy"] for b in data["baselines"]]
    assert strategies == ["siloed", "priority_first", "round_robin"]
    # The stored baseline plan is the siloed one.
    assert data["baselines"][0]["metrics"] == data["baseline_metrics"]
    for comp in data["comparisons"]:
        values = comp["baseline_values"]
        assert list(values) == strategies
        best = max(values.values()) if comp["higher_is_better"] else min(values.values())
        assert comp["baseline_value"] == best
        assert values[comp["baseline_name"]] == best
        assert comp["delta"] == pytest.approx(round(comp["optimized_value"] - best, 2))


def test_api_plan_comparison_reports_measured_availability_and_time_utilization(client):
    data = client.get("/api/plans/comparison").json()
    by_name = {c["metric_name"]: c for c in data["comparisons"]}
    assert "simulated_asset_availability_pct" not in by_name
    for key in ("track_availability_pct", "average_time_utilization_pct"):
        assert key in by_name
        assert by_name[key]["formula"]
        assert 0.0 <= by_name[key]["optimized_value"] <= 100.0
    for side in ("baseline_metrics", "optimized_metrics"):
        metrics = data[side]
        assert "simulated_asset_availability_pct" not in metrics
        assert set(metrics["track_availability_pct_by_corridor"]) == {"KYN-PUN", "CSTM-KYN"}
        assert len(metrics["time_utilization_pct_by_block"]) == metrics["blocks_used_count"]
        assert all(0.0 <= v <= 100.0 for v in metrics["time_utilization_pct_by_block"].values())


def test_api_plans_diagnostics(client):
    response = client.get("/api/plans/diagnostics")
    assert response.status_code == 200
    data = response.json()
    assert data["total_candidate_pairs"] == 29 * 29
    assert data["feasible_pairs_count"] > 0
    assert data["rejected_pairs_count"] > 0
    assert "CORRIDOR_MISMATCH" in data["rejected_reasons_tally"]
    assert "LINE_MISMATCH" in data["rejected_reasons_tally"]
    assert "priority_completion_term" in data["objective_contributions"]


def test_api_what_if_emergency_replanning(client):
    payload = {
        "task": {
            "task_id": "EMERGENCY-ENG-999",
            "department": "ENGINEERING",
            "asset_id": "TRK-KP-118",
            "asset_type": "RAIL_TRACK",
            "corridor_id": "KYN-PUN",
            "location": "KM 118/6",
            "defect_type": "SUDDEN_TRANSVERSE_RAIL_CRACK",
            "severity": "CRITICAL",
            "criticality": 100.0,
            "safety_risk": 100.0,
            "duration_minutes": 120,
            "crew_required": 4,
            "traffic_criticality": 95.0,
        }
    }

    response = client.post("/api/plans/what-if", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "replanned"
    assert data["diff"]["emergency_task_id"] == "EMERGENCY-ENG-999"
    # P30: KYN-PUN's block windows are its real timetable's gaps (UP at most 1.25 h, DN
    # 1.5 h), so this 120-minute emergency fits no window: the re-plan reports it
    # unscheduled and displaces nothing. Placing and displacing an emergency is covered by
    # tests/unit/test_what_if_replanning.py.
    assert not any(t["task_id"] == "EMERGENCY-ENG-999" for t in data["diff"]["tasks_added"])
    assert "EMERGENCY-ENG-999" in data["after"]["unscheduled_tasks"]
    assert data["diff"]["tasks_displaced"] == []
    assert len(data["diff"]["tasks_unchanged"]) == len(data["before"]["scheduled_tasks"])


def test_api_what_if_invalid_payload(client):
    # Missing required task dictionary
    response = client.post("/api/plans/what-if", json={})
    assert response.status_code == 422


def test_api_deterministic_optimization_runs(client):
    # Consecutive calls to optimize with the same payload must produce the identical objective value
    res1 = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "balanced"})
    res2 = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "balanced"})
    assert res1.status_code == 200
    assert res2.status_code == 200
    assert res1.json()["objective_value"] == res2.json()["objective_value"]
    assert res1.json()["scheduled_tasks_count"] == res2.json()["scheduled_tasks_count"]


# slow: switching to the full dataset solves it (both CP-SAT passes run to their limits, about 60 s).
@pytest.mark.slow
def test_api_dataset_switching(client):
    # 1. Switch to full dataset
    res_switch = client.post("/api/datasets/switch", json={"dataset_type": "full_dataset"})
    assert res_switch.status_code == 200
    data = res_switch.json()
    assert data["active_dataset"] == "full_dataset"
    assert data["task_count"] == 200
    assert data["corridor_count"] == 12
    # Only the demo fixture's plan uses fixed windows; the full dataset keeps the default profile.
    assert client.get("/api/plans/latest").json()["block_timing"] == "flexible"

    # 2. Check tasks list on full dataset
    res_tasks = client.get("/api/tasks")
    assert res_tasks.status_code == 200
    assert len(res_tasks.json()) == 200

    # 3. Switch back to demo fixture
    res_demo = client.post("/api/datasets/switch", json={"dataset_type": "demo_fixture"})
    assert res_demo.status_code == 200
    assert res_demo.json()["active_dataset"] == "demo_fixture"
    assert res_demo.json()["task_count"] == 29


def test_api_plan_comparison_reports_possession_hours_saved(client):
    """The balanced profile runs the possession-minimising pass and uses fewer block-hours than the baselines.

    The balanced profile has flexible block timing, so the baselines are compared with trimmed
    possessions (P27: each block possessed only around its tasks). On the one-week fixture the
    greedy baselines still open a separate possession per department for work on the same
    section, so the optimiser saves block-hours.
    """
    client.post("/api/plans/baseline?horizon=WEEKLY")
    opt = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "balanced"}).json()
    assert opt["objective_breakdown"]["possession_pass_applied"] == 1.0

    data = client.get("/api/plans/comparison").json()
    # Saved against the baseline with the fewest block-hours (the strongest one on this KPI).
    fewest = min(b["total_block_hours"] for b in data["baselines"])
    saved = fewest - data["optimized_metrics"]["total_block_hours"]
    assert data["possession_hours_saved"] == pytest.approx(saved)
    assert data["possession_hours_saved"] > 0
    assert data["optimized_metrics"]["critical_tasks_completed"] >= data["baseline_metrics"]["critical_tasks_completed"]


def test_api_pure_csp_profile_skips_possession_pass(client):
    opt = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "pure_csp"}).json()
    assert "possession_pass_applied" not in (opt["objective_breakdown"] or {})
    # Restore the default balanced plan for later tests in this module.
    client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "balanced"})
