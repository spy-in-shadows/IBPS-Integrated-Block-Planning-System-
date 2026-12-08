"""
API behaviour of flexible block timing (task P11, issue #8).

Weighted profiles let the solver choose each block's start and length; the
"fixed_windows" profile keeps whole-window possessions. The Blocks page reads the
chosen possession and traffic gaps from /api/blocks and train paths from /api/trains.
"""

import csv
import io
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.state_service import WORKSPACE_HEADER

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial


@pytest.fixture
def client():
    return TestClient(app, headers={WORKSPACE_HEADER: f"timing-{uuid.uuid4().hex[:12]}"})


def _optimize(client, profile):
    res = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": profile})
    assert res.status_code == 200, res.text
    return res.json()


def test_balanced_profile_chooses_block_timing_and_saves_hours_vs_fixed_windows(client):
    fixed = _optimize(client, "fixed_windows")
    assert fixed["block_timing"] == "fixed" and fixed["block_windows"] == {}
    assert fixed["metrics"]["total_block_hours"] == 12.0

    flexible = _optimize(client, "balanced")
    assert flexible["block_timing"] == "flexible"
    assert set(flexible["block_windows"]) == set(flexible["blocks_used"])
    assert flexible["metrics"]["total_block_hours"] == 8.12
    assert flexible["metrics"]["total_block_hours"] < fixed["metrics"]["total_block_hours"]

    # README "Flexible block timing vs fixed windows", demo fixture columns (results/block_timing.md).
    # Since P30 KYN-PUN's windows are its timetable's gaps, so both plans do the same work
    # with no train in any possession; flexible timing only shortens the possessions.
    expected = {
        "fixed": (fixed, 17, 3, 59.0, 95.95, 0),
        "flexible": (flexible, 17, 3, 59.0, 97.26, 0),
    }
    for name, (plan, tasks, clubbed, priority, availability, conflicts) in expected.items():
        m = plan["metrics"]
        assert m["scheduled_tasks_count"] == tasks, name
        assert m["critical_tasks_completed"] == 5, name
        assert m["multi_department_clubbed_blocks_count"] == clubbed, name
        assert round(m["priority_score_completion_pct"], 1) == priority, name
        assert round(m["track_availability_pct"], 2) == availability, name
        assert m["train_conflicts_count"] == conflicts, name

    # pure_csp has no objective to size blocks by: whole windows.
    assert _optimize(client, "pure_csp")["block_timing"] == "fixed"


def test_blocks_endpoint_reports_possession_and_traffic_gaps(client):
    plan = _optimize(client, "balanced")
    blocks = {b["block_id"]: b for b in client.get("/api/blocks").json()}

    for b_id, window in plan["block_windows"].items():
        item = blocks[b_id]
        assert item["timing_chosen_by_solver"] is True
        assert item["possession_start_time"] == window["start_time"]
        assert item["possession_end_time"] == window["end_time"]
        assert 1.0 <= item["possession_hours"] <= item["duration_hours"]
    unused = [b for b in blocks.values() if b["block_id"] not in plan["blocks_used"]]
    assert all(b["possession_start_time"] is None and b["possession_hours"] == 0.0 for b in unused)

    # Traffic gaps are the periods free of premium (priority-1) trains on the block's line.
    # The KYN-KJT section has no premium train (data/sections/KYN-KJT.json), and since P30
    # KYN-PUN's windows are its timetable's gaps, so each KYN-PUN window is one gap.
    gap = blocks["BLK-KP-GAP-02-0245-DN"]
    assert gap["line"] == "DN"
    assert gap["traffic_gaps"] == [{"start_time": "2026-09-02T02:45:00+05:30", "end_time": "2026-09-02T04:15:00+05:30"}]
    detail = client.get("/api/blocks/BLK-KP-GAP-02-0245-DN").json()["block"]
    assert detail["traffic_gaps"] == gap["traffic_gaps"]

    fixed = _optimize(client, "fixed_windows")
    blocks = {b["block_id"]: b for b in client.get("/api/blocks").json()}
    for b_id in fixed["blocks_used"]:
        assert blocks[b_id]["timing_chosen_by_solver"] is False
        assert blocks[b_id]["possession_hours"] == blocks[b_id]["duration_hours"]


def test_trains_endpoint_lists_train_paths(client):
    trains = client.get("/api/trains").json()
    # One week on two corridors: 49 synthetic trains on CSTM-KYN; on KYN-PUN the real
    # KYN-KJT timetable, 58 UP and 62 DN paths a day (data/sections/KYN-KJT.json).
    assert len(trains) == 49 + 7 * (58 + 62)
    assert [t["start_time"] for t in trains] == sorted(t["start_time"] for t in trains)
    kp = client.get("/api/trains", params={"corridor": "kyn-pun"}).json()
    assert len(kp) == 7 * (58 + 62) and {t["corridor_id"] for t in kp} == {"KYN-PUN"}
    for day in range(1, 8):
        assert {t["direction"] for t in kp if t["start_time"].startswith(f"2026-09-0{day}")} == {"UP", "DOWN"}
    # A Karjat local (96xxx) and a mail/express, with the section file's priority classes.
    assert next(t for t in kp if t["train_id"].startswith("961"))["operational_priority"] == 3
    assert next(t for t in kp if t["train_type"] == "MAIL_EXPRESS")["operational_priority"] == 2


def test_reoptimize_keeps_the_plans_block_timing(client):
    for profile, mode in (("fixed_windows", "fixed"), ("balanced", "flexible")):
        plan = _optimize(client, profile)
        res = client.post(f"/api/plans/{plan['plan_id']}/reoptimize", json={"actor": "planner"})
        assert res.status_code == 200, res.text
        assert res.json()["block_timing"] == mode


def test_csv_export_has_the_chosen_possession(client):
    plan = _optimize(client, "balanced")
    rows = list(csv.reader(io.StringIO(client.get(f"/api/plans/{plan['plan_id']}/export/csv").text)))
    header = next(r for r in rows if r and r[0] == "Task ID")
    start_col, end_col = header.index("Possession Start"), header.index("Possession End")
    block_col = header.index("Assigned Block ID")
    body = rows[rows.index(header) + 1:]
    task_rows = [r for r in body if r and r[0].startswith("TASK-")][: plan["scheduled_tasks_count"]]
    assert task_rows
    for row in task_rows:
        window = plan["block_windows"][row[block_col]]
        assert row[start_col] == window["start_time"].replace("T", " ")[:16]
        assert row[end_col] == window["end_time"].replace("T", " ")[:16]


def test_comparison_uses_trimmed_baselines_for_a_flexible_plan(client):
    """P27: a flexible plan's possession saving is claimed only against baselines that also end a
    possession when their work is done (trimmed possessions); a fixed-window plan is compared with
    whole-window baselines, as in the benchmark's main tables."""
    client.post("/api/plans/baseline?horizon=WEEKLY")

    _optimize(client, "fixed_windows")
    whole = client.get("/api/plans/comparison").json()
    assert whole["baseline_possessions"] == "whole_window"
    whole_hours = {b["strategy"]: b["total_block_hours"] for b in whole["baselines"]}

    _optimize(client, "balanced")
    data = client.get("/api/plans/comparison").json()
    assert data["baseline_possessions"] == "trimmed"
    trimmed_hours = {b["strategy"]: b["total_block_hours"] for b in data["baselines"]}
    assert set(trimmed_hours) == set(whole_hours)
    for name, hours in trimmed_hours.items():
        assert hours < whole_hours[name], name  # every baseline block ends with its work
    # The stored (siloed) baseline is reported trimmed too, and the saving is against the trimmed ones.
    assert data["baseline_metrics"]["total_block_hours"] == trimmed_hours["siloed"]
    saved = min(trimmed_hours.values()) - data["optimized_metrics"]["total_block_hours"]
    assert data["possession_hours_saved"] == pytest.approx(saved)
    row = next(c for c in data["comparisons"] if c["metric_name"] == "total_block_hours")
    assert row["baseline_value"] == min(trimmed_hours.values())
    # Trimming changes possession only: the baselines do the same work.
    for b_whole, b_trim in zip(whole["baselines"], data["baselines"]):
        assert b_trim["scheduled_tasks_count"] == b_whole["scheduled_tasks_count"]

    # The dashboard's baseline possession hours follow the same rule.
    dash = client.get("/api/dashboard").json()
    assert dash["blocks"]["total_possession_hours_baseline"] == trimmed_hours["siloed"]
