"""The Joint Weekly Plan endpoints: the Durg-Nagpur week loaded, planned and explained."""

import uuid
from collections import Counter
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.data.durg_nagpur import DATASET_ID, corridor_resources, pending_jobs
from app.main import app
from app.services.state_service import WORKSPACE_HEADER

# serial: loading the week runs CP-SAT with wall-clock time limits.
pytestmark = pytest.mark.serial


def _client(headers=None):
    return TestClient(app, headers={WORKSPACE_HEADER: f"joint-{uuid.uuid4().hex[:12]}", **(headers or {})})


@pytest.fixture(scope="module")
def shared():
    """One planned week, reused by the tests that only read it."""
    return {}


@pytest.fixture
def week(shared):
    if not shared:
        client = _client()
        res = client.post("/api/joint-plan/load")
        assert res.status_code == 200, res.text
        shared.update(client=client, data=res.json())
    return shared["client"], shared["data"]


def _t(value):
    return datetime.fromisoformat(value)


def test_without_the_week_only_the_line_is_described():
    data = _client().get("/api/joint-plan").json()
    assert data["plan"] is None
    assert len(data["sections"]) == 31
    assert any("made up" in a for a in data["assumptions"])


def test_every_job_is_planned_in_time_or_explained(week):
    _, data = week
    plan = data["plan"]
    planned = [j for b in plan["blocks"] for j in b["jobs"]]
    left_out = [u["job"] for u in plan["unplanned"]]
    ids = Counter(j["job_id"] for j in planned + left_out)
    assert ids == Counter(j.task_id for j in pending_jobs())
    assert plan["jobs_total"] == len(ids)
    assert all(_t(j["end"]) <= _t(j["deadline"]) for j in planned)
    assert all(u["reason"] and u["next_step"] for u in plan["unplanned"])
    # Both jobs that need both lines are in sections where the two windows never overlap.
    assert {u["job"]["section_id"]: u["reason_code"] for u in plan["unplanned"]} == {
        "DGG-PJB": "NO_BOTH_LINES_WINDOW", "SKS-AGN": "NO_BOTH_LINES_WINDOW",
    }


def test_blocks_lie_in_real_windows_and_close_no_line_twice(week):
    _, data = week
    closed = []
    for b in data["plan"]["blocks"]:
        assert _t(b["window_start"]) <= _t(b["start"]) < _t(b["end"]) <= _t(b["window_end"])
        assert all(_t(b["start"]) <= _t(j["start"]) and _t(j["end"]) <= _t(b["end"]) for j in b["jobs"])
        assert all(j["section_id"] == b["section_id"] and b["line"] in (j["line"], "BOTH") for j in b["jobs"])
        for line in ("UP", "DN") if b["line"] == "BOTH" else (b["line"],):
            closed.append((b["section_id"], line, _t(b["start"]), _t(b["end"])))
    closed.sort()
    for a, b in zip(closed, closed[1:]):
        assert a[:2] != b[:2] or a[3] <= b[2]


def test_gangs_are_never_in_two_places(week):
    _, data = week
    resources = corridor_resources()
    jobs = {j.task_id: j for j in pending_jobs()}
    uses = {}
    for b in data["plan"]["blocks"]:
        for j in b["jobs"]:
            pool = resources.pool_for(jobs[j["job_id"]])
            uses.setdefault(pool.pool_id, (pool, []))[1].append(
                (_t(j["start"]), _t(j["end"]), pool.gangs_needed(jobs[j["job_id"]].crew_required))
            )
    for pool, items in uses.values():
        for start, _, _ in items:
            assert sum(g for s, e, g in items if s <= start < e) <= pool.gangs


def test_joint_plan_does_the_same_work_with_less_closure(week):
    plan = week[1]["plan"]
    ibps, alone = plan["ibps"], plan["departments_alone"]
    assert ibps["jobs_planned"] >= alone["jobs_planned"]
    assert ibps["urgent_planned"] >= alone["urgent_planned"]
    # How much less over many weeks: results/joint_plan_check.json.
    assert ibps["line_hours"] < alone["line_hours"]
    never = plan["departments_never_share"]
    assert ibps["jobs_planned"] >= never["jobs_planned"] and ibps["line_hours"] < never["line_hours"]
    assert never["joint_blocks"] == 0 < alone["joint_blocks"]
    assert ibps["joint_blocks"] == sum(len(b["departments"]) > 1 for b in plan["blocks"])
    assert ibps["blocks"] == len(plan["blocks"])


def test_the_plan_works_on_the_other_screens(week):
    client, data = week
    plan_id = data["plan"]["plan_id"]
    assert client.get("/api/datasets").json()["active_dataset"] == DATASET_ID
    for path in ("/api/dashboard", "/api/tasks", "/api/blocks", "/api/plans/comparison",
                 f"/api/plans/{plan_id}/review", f"/api/plans/{plan_id}/export/rbp/csv",
                 f"/api/plans/{plan_id}/export/rbp/pdf"):
        assert client.get(path).status_code == 200, path


def test_a_move_onto_a_line_that_is_already_closed_is_refused(week):
    """A single-line job fits a both-lines window, but not while its own line is closed."""
    client, data = week
    plan = data["plan"]
    both = {s["section_id"] for s in data["sections"] if s["both_lines_minutes"]}
    refused = [
        reason
        for block in plan["blocks"] if block["section_id"] in both
        for job in block["jobs"]
        for option in client.get(f"/api/plans/{plan['plan_id']}/tasks/{job['job_id']}/feasible-blocks").json()
        for reason in option["reasons"] if reason.startswith("LINE_ALREADY_BLOCKED")
    ]
    assert refused


@pytest.mark.real_auth
def test_a_guest_can_plan_the_week_and_a_viewer_cannot(week, login):
    guest = _client()
    res = guest.post("/api/joint-plan/load")
    assert res.status_code == 200, res.text
    assert res.json()["plan"]["ibps"] == week[1]["plan"]["ibps"]
    viewer = _client(login(f"viewer-{uuid.uuid4().hex[:8]}", "VIEWER"))
    assert viewer.post("/api/joint-plan/load").status_code == 403
