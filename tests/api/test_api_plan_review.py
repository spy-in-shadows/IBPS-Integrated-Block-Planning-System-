"""
Planner review & approval workflow (task P07, deck step 9).

A plan moves DRAFT -> REVIEWED -> APPROVED (or REJECTED). While DRAFT the planner can
pin, unpin and move tasks; moves are checked against candidate feasibility and block
capacity. Re-optimising keeps every pin as a hard constraint. Every action is logged.

Demo-fixture facts used below hold for the fixed-window plan (objective_profile
"fixed_windows", default 0% work slack), which each test client generates first.
TASK-ENG-012 (UP-line Engineering work on CSTM-KYN) shares BLK-CK-NIGHT-04-UP with the
critical TASK-SNT-009 in every optimal plan (tests/api/test_api_demo_path.py), so moving
it leaves that block in use. The "free block" is a CSTM-KYN block the plan leaves empty
that TASK-ENG-012 can use; which one is a solver tie-break, so `_free_block` looks it up.
TASK-ENG-001 is on corridor KYN-PUN, so any CSTM-KYN block is infeasible.

Since P30 the fixed-window plan schedules every task any window can hold (KYN-PUN's
windows are its timetable's gaps), so the pin test makes a 3% work-slack plan, which
leaves out routine work that still has a free block.

These tests log in for real (P15): the audit-log actor and ``approved_by`` are the
logged-in planner's name, so each named actor below is a real PLANNER account.
"""

import csv
import io
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.state_service import WORKSPACE_HEADER

MOVABLE_TASK = "TASK-ENG-012"
MOVABLE_TASK_HOME = "BLK-CK-NIGHT-04-UP"
# Moved, together with MOVABLE_TASK, into the free block by the capacity test: 3 of its 3
# job slots. MOVABLE_TASK works 150 of the block's 240 minutes with 5 of its 10 staff, so
# the 4th job, the 210-minute rail renewal with 6 staff, overlaps it wherever it starts
# (11 staff at once): no job slot and no crew.
FILL_TASKS = ("TASK-SNT-008", "TASK-TRD-007")
OVERFLOW_TASK = "TASK-ENG-010"

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = [pytest.mark.real_auth, pytest.mark.serial]

# Auth headers per planner name, so each name logs in (bcrypt) only once per run.
_TOKENS: dict = {}


@pytest.fixture
def client(login):
    test_client = TestClient(app, headers={WORKSPACE_HEADER: f"review-{uuid.uuid4().hex[:12]}"})

    def login_as(name):
        if name not in _TOKENS:
            _TOKENS[name] = login(f"user-{uuid.uuid4().hex[:8]}", "PLANNER", display_name=name)
        test_client.headers.update(_TOKENS[name])

    test_client.login_as = login_as
    login_as("planner")
    res = test_client.post(
        "/api/plans/optimize",
        json={"horizon": "WEEKLY", "objective_profile": "fixed_windows"},
    )
    assert res.status_code == 200, res.text
    return test_client


def _plan(client):
    res = client.get("/api/plans/latest")
    assert res.status_code == 200, res.text
    return res.json()


def _block_of(plan, task_id):
    for st in plan["scheduled_tasks"]:
        if st["task_id"] == task_id:
            return st["block_id"]
    return None


def _free_block(client, plan, task_ids=(MOVABLE_TASK,)):
    """A block the plan leaves empty in which every task of ``task_ids`` is feasible."""
    free = None
    for task_id in task_ids:
        options = client.get(f"/api/plans/{plan['plan_id']}/tasks/{task_id}/feasible-blocks").json()
        ok = {o["block_id"] for o in options if o["feasible"] and o["block_id"] not in plan["blocks_used"]}
        free = ok if free is None else free & ok
    assert free, f"no empty block takes {task_ids}"
    return sorted(free)[0]


def _after_created(audit):
    """Every generated plan's log starts with one CREATED entry; return the entries after it."""
    assert audit[0]["action"] == "CREATED" and audit[0]["after"]["work_slack_pct"] == 0.0
    assert [e["action"] for e in audit].count("CREATED") == 1
    return audit[1:]


def _status(client, plan_id, status, actor=None, note=None):
    """Change the plan status, logged in as ``actor`` (default: whoever is logged in)."""
    if actor is not None:
        client.login_as(actor)
    return client.post(f"/api/plans/{plan_id}/status", json={"status": status, "note": note})


# ---------------------------------------------------------------- status transitions

def test_new_plan_is_draft_without_approver(client):
    plan = _plan(client)
    assert plan["status"] == "DRAFT"
    assert plan["approved_by"] is None and plan["approved_at"] is None
    assert plan["pinned_assignments"] == {} and _after_created(plan["audit_log"]) == []
    registry = client.get("/api/plans/registry").json()
    assert {item["status"] for item in registry} == {"DRAFT"}


def test_draft_to_reviewed_to_approved_records_approver_and_audit(client):
    plan_id = _plan(client)["plan_id"]

    res = _status(client, plan_id, "REVIEWED", actor="R. Sharma", note="Checked crew rosters")
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "REVIEWED"
    assert res.json()["approved_by"] is None

    res = _status(client, plan_id, "APPROVED", actor="Sr. DEN Pune", note="Approved for week 49")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "APPROVED"
    assert body["approved_by"] == "Sr. DEN Pune"
    assert body["approved_at"] is not None
    assert body["status_note"] == "Approved for week 49"

    audit = client.get(f"/api/plans/{plan_id}/audit").json()
    assert [(e["action"], e["actor"], e["before"], e["after"]) for e in _after_created(audit)] == [
        ("STATUS_CHANGE", "R. Sharma", {"status": "DRAFT"}, {"status": "REVIEWED"}),
        ("STATUS_CHANGE", "Sr. DEN Pune", {"status": "REVIEWED"}, {"status": "APPROVED"}),
    ]
    assert all(e["timestamp"] for e in audit)


def test_draft_cannot_skip_review_and_approved_is_final(client):
    plan_id = _plan(client)["plan_id"]
    res = _status(client, plan_id, "APPROVED")
    assert res.status_code == 409
    assert "Allowed: REVIEWED, REJECTED" in res.json()["error"]["message"]

    assert _status(client, plan_id, "REVIEWED").status_code == 200
    assert _status(client, plan_id, "APPROVED").status_code == 200
    for target in ("DRAFT", "REVIEWED", "REJECTED", "APPROVED"):
        assert _status(client, plan_id, target).status_code == 409


def test_reject_and_reopen_transitions(client):
    plan_id = _plan(client)["plan_id"]
    # DRAFT -> REJECTED -> DRAFT
    res = _status(client, plan_id, "REJECTED", actor="Sr. DEN", note="Too many night blocks")
    assert res.status_code == 200 and res.json()["status"] == "REJECTED"
    assert res.json()["status_note"] == "Too many night blocks"
    assert res.json()["approved_by"] is None
    assert _status(client, plan_id, "REVIEWED").status_code == 409  # must reopen first
    assert _status(client, plan_id, "DRAFT").json()["status"] == "DRAFT"
    # DRAFT -> REVIEWED -> DRAFT (sent back) -> REVIEWED -> REJECTED
    assert _status(client, plan_id, "REVIEWED").status_code == 200
    assert _status(client, plan_id, "DRAFT").json()["status"] == "DRAFT"
    assert _status(client, plan_id, "REVIEWED").status_code == 200
    assert _status(client, plan_id, "REJECTED").json()["status"] == "REJECTED"
    assert len(_after_created(client.get(f"/api/plans/{plan_id}/audit").json())) == 6


def test_approved_and_reviewed_plans_are_read_only(client):
    plan = _plan(client)
    plan_id = plan["plan_id"]
    FREE_BLOCK = _free_block(client, plan)
    assert _status(client, plan_id, "REVIEWED").status_code == 200
    edits = [
        ("pin", {"task_id": MOVABLE_TASK}),
        ("unpin", {"task_id": MOVABLE_TASK}),
        ("move", {"task_id": MOVABLE_TASK, "new_block_id": FREE_BLOCK}),
    ]
    for path, body in edits:
        assert client.post(f"/api/plans/{plan_id}/{path}", json=body).status_code == 409

    assert _status(client, plan_id, "APPROVED").status_code == 200
    for path, body in edits:
        assert client.post(f"/api/plans/{plan_id}/{path}", json=body).status_code == 409
    assert client.post(f"/api/plans/{plan_id}/reoptimize", json={}).status_code == 409
    assert _block_of(client.get(f"/api/plans/{plan_id}/review").json(), MOVABLE_TASK) == _block_of(plan, MOVABLE_TASK)


# ---------------------------------------------------------------- moves

def test_infeasible_move_returns_422_with_reasons_and_changes_nothing(client):
    plan = _plan(client)
    plan_id = plan["plan_id"]
    res = client.post(
        f"/api/plans/{plan_id}/move",
        json={"task_id": "TASK-ENG-001", "new_block_id": "BLK-CK-NIGHT-02-UP"},
    )
    assert res.status_code == 422
    error = res.json()["error"]
    assert "rejected" in error["message"]
    assert any(r.startswith("CORRIDOR_MISMATCH") for r in error["reasons"])  # candidate-model feasibility

    after = client.get(f"/api/plans/{plan_id}/review").json()
    assert after["scheduled_tasks"] == plan["scheduled_tasks"]
    assert _after_created(after["audit_log"]) == []


def test_move_into_full_block_reports_capacity(client):
    # Fill an empty CSTM-KYN UP-line night block (3 jobs, 10 staff, 4 h) with TASK-ENG-012
    # (5 staff, 150 min), TASK-SNT-008 and TASK-TRD-007, then try TASK-ENG-010 (6 staff,
    # 210 min): no job slot, and no 210-minute slot with 6 staff free next to TASK-ENG-012.
    plan = _plan(client)
    plan_id = plan["plan_id"]
    free_block = _free_block(client, plan, (MOVABLE_TASK, *FILL_TASKS, OVERFLOW_TASK))
    for task_id in (MOVABLE_TASK, *FILL_TASKS):
        res = client.post(f"/api/plans/{plan_id}/move", json={"task_id": task_id, "new_block_id": free_block})
        assert res.status_code == 200, res.text

    res = client.post(
        f"/api/plans/{plan_id}/move",
        json={"task_id": OVERFLOW_TASK, "new_block_id": free_block},
    )
    assert res.status_code == 422
    reasons = res.json()["error"]["reasons"]
    assert any(r.startswith("BLOCK_SLOTS_FULL") for r in reasons)
    assert any(r.startswith("CREW_CAPACITY_EXCEEDED") for r in reasons)
    assert not any(r.startswith("CORRIDOR_MISMATCH") for r in reasons)  # feasible pair, capacity only

    options = client.get(f"/api/plans/{plan_id}/tasks/{OVERFLOW_TASK}/feasible-blocks").json()
    free = next(o for o in options if o["block_id"] == free_block)
    assert not free["feasible"] and free["reasons"] == reasons


def test_feasible_move_updates_plan_metrics_and_audit(client):
    plan = _plan(client)
    plan_id = plan["plan_id"]
    old_block = _block_of(plan, MOVABLE_TASK)
    assert old_block == MOVABLE_TASK_HOME
    FREE_BLOCK = _free_block(client, plan)

    options = client.get(f"/api/plans/{plan_id}/tasks/{MOVABLE_TASK}/feasible-blocks").json()
    by_id = {o["block_id"]: o for o in options}
    assert by_id[FREE_BLOCK]["feasible"] and by_id[FREE_BLOCK]["reasons"] == []
    assert by_id[old_block]["is_current"]

    client.login_as("A. Patil")
    res = client.post(
        f"/api/plans/{plan_id}/move",
        json={"task_id": MOVABLE_TASK, "new_block_id": FREE_BLOCK, "note": "Free night block"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert _block_of(body, MOVABLE_TASK) == FREE_BLOCK
    assert FREE_BLOCK in body["blocks_used"]
    assert body["metrics"]["blocks_used_count"] == plan["metrics"]["blocks_used_count"] + 1
    assert body["metrics"]["total_block_hours"] > plan["metrics"]["total_block_hours"]
    assert any("Adjusted by the planner" in w for w in body["warnings"])

    (entry,) = _after_created(body["audit_log"])
    assert entry["action"] == "MOVE" and entry["actor"] == "A. Patil" and entry["task_id"] == MOVABLE_TASK
    assert entry["before"] == {"block_id": old_block} and entry["after"] == {"block_id": FREE_BLOCK}
    assert entry["note"] == "Free night block"

    # The active plan (dashboard, latest, exports) sees the change.
    assert _block_of(_plan(client), MOVABLE_TASK) == FREE_BLOCK


def test_move_unknown_ids_return_404(client):
    plan = _plan(client)
    plan_id = plan["plan_id"]
    FREE_BLOCK = _free_block(client, plan)
    assert client.post(f"/api/plans/{plan_id}/move", json={"task_id": "NOPE", "new_block_id": FREE_BLOCK}).status_code == 404
    assert client.post(f"/api/plans/{plan_id}/move", json={"task_id": MOVABLE_TASK, "new_block_id": "NOPE"}).status_code == 404
    assert client.post("/api/plans/PLAN-NOPE/move", json={"task_id": MOVABLE_TASK, "new_block_id": FREE_BLOCK}).status_code == 404


# ---------------------------------------------------------------- pins

def test_pin_unpin_and_pinned_task_cannot_move(client):
    plan = _plan(client)
    plan_id = plan["plan_id"]
    current = _block_of(plan, MOVABLE_TASK)
    FREE_BLOCK = _free_block(client, plan)

    res = client.post(f"/api/plans/{plan_id}/pin", json={"task_id": MOVABLE_TASK})
    assert res.status_code == 200, res.text
    assert res.json()["pinned_assignments"] == {MOVABLE_TASK: current}

    res = client.post(f"/api/plans/{plan_id}/move", json={"task_id": MOVABLE_TASK, "new_block_id": FREE_BLOCK})
    assert res.status_code == 422
    assert any(r.startswith("TASK_PINNED") for r in res.json()["error"]["reasons"])

    res = client.post(f"/api/plans/{plan_id}/unpin", json={"task_id": MOVABLE_TASK})
    assert res.status_code == 200 and res.json()["pinned_assignments"] == {}
    assert client.post(f"/api/plans/{plan_id}/unpin", json={"task_id": MOVABLE_TASK}).status_code == 422

    actions = [(e["action"], e["before"], e["after"]) for e in _after_created(client.get(f"/api/plans/{plan_id}/audit").json())]
    assert actions == [
        ("PIN", {"block_id": current, "pinned_block_id": None}, {"block_id": current, "pinned_block_id": current}),
        ("UNPIN", {"pinned_block_id": current}, {"pinned_block_id": None}),
    ]


def test_pin_unscheduled_task_into_free_block(client):
    # A 3% work-slack plan leaves out routine work that still has an empty block it fits.
    res = client.post(
        "/api/plans/optimize",
        json={"horizon": "WEEKLY", "objective_profile": "fixed_windows", "work_slack_pct": 3.0},
    )
    assert res.status_code == 200, res.text
    plan = _plan(client)
    plan_id = plan["plan_id"]
    placeable = []
    for task_id in plan["unscheduled_tasks"]:
        options = client.get(f"/api/plans/{plan_id}/tasks/{task_id}/feasible-blocks").json()
        placeable += [(task_id, o["block_id"]) for o in options
                      if o["feasible"] and o["block_id"] not in plan["blocks_used"]]
    assert placeable, "the 3% slack plan should leave out work that still fits an empty block"
    unscheduled_task, free_block = sorted(placeable)[0]

    res = client.post(f"/api/plans/{plan_id}/pin", json={"task_id": unscheduled_task})
    assert res.status_code == 422  # no block to pin to yet
    assert res.json()["error"]["reasons"][0].startswith("TASK_NOT_SCHEDULED")

    res = client.post(f"/api/plans/{plan_id}/pin", json={"task_id": unscheduled_task, "block_id": free_block})
    assert res.status_code == 200, res.text
    body = res.json()
    assert _block_of(body, unscheduled_task) == free_block
    assert unscheduled_task not in body["unscheduled_tasks"]
    assert body["scheduled_tasks_count"] == plan["scheduled_tasks_count"] + 1

    res = client.post(f"/api/plans/{plan_id}/pin", json={"task_id": "TASK-ENG-001", "block_id": "BLK-CK-NIGHT-02-UP"})
    assert res.status_code == 422
    assert any(r.startswith("CORRIDOR_MISMATCH") for r in res.json()["error"]["reasons"])


# ---------------------------------------------------------------- re-optimise

def test_hard_pin_is_respected_after_reoptimize(client):
    plan = _plan(client)
    plan_id = plan["plan_id"]
    original_block = _block_of(plan, MOVABLE_TASK)
    FREE_BLOCK = _free_block(client, plan)
    assert original_block != FREE_BLOCK

    # Without a pin, re-optimising puts the moved task back where the optimizer prefers it.
    assert client.post(f"/api/plans/{plan_id}/move", json={"task_id": MOVABLE_TASK, "new_block_id": FREE_BLOCK}).status_code == 200
    unpinned = client.post(f"/api/plans/{plan_id}/reoptimize", json={})
    assert unpinned.status_code == 200, unpinned.text
    assert _block_of(unpinned.json(), MOVABLE_TASK) != FREE_BLOCK

    # With the pin as a hard constraint it stays in the pinned block.
    assert client.post(f"/api/plans/{plan_id}/pin", json={"task_id": MOVABLE_TASK}).status_code == 200
    client.login_as("R. Sharma")
    res = client.post(f"/api/plans/{plan_id}/reoptimize", json={"note": "Keep early block"})
    assert res.status_code == 200, res.text
    new_plan = res.json()
    assert _block_of(new_plan, MOVABLE_TASK) == FREE_BLOCK
    assert new_plan["pinned_assignments"] == {MOVABLE_TASK: FREE_BLOCK}
    assert new_plan["solver_status"] in ("OPTIMAL", "FEASIBLE")
    assert new_plan["status"] == "DRAFT"
    assert new_plan["plan_id"].startswith(f"{plan_id}-REOPT-")
    pinned_row = next(st for st in new_plan["scheduled_tasks"] if st["task_id"] == MOVABLE_TASK)
    assert "Pinned by planner" in pinned_row["explanation"]

    # New version is registered and active; both plans log the re-optimisation.
    assert _plan(client)["plan_id"] == new_plan["plan_id"]
    registry = {item["plan_id"]: item for item in client.get("/api/plans/registry").json()}
    assert registry[new_plan["plan_id"]]["is_active"]
    (created,) = new_plan["audit_log"]
    assert created["action"] == "CREATED_BY_REOPTIMIZE" and created["actor"] == "R. Sharma"
    assert created["before"]["plan_id"] == plan_id and created["after"]["hard_pins"] == 1
    source_actions = [e["action"] for e in _after_created(client.get(f"/api/plans/{plan_id}/audit").json())]
    assert source_actions == ["MOVE", "REOPTIMIZE", "PIN", "REOPTIMIZE"]

    # Re-optimising the new version keeps the plan-id root short.
    again = client.post(f"/api/plans/{new_plan['plan_id']}/reoptimize").json()
    assert again["plan_id"].count("-REOPT-") == 1
    assert _block_of(again, MOVABLE_TASK) == FREE_BLOCK


# ---------------------------------------------------------------- exports & access

def test_exports_include_status_and_approver(client):
    plan_id = _plan(client)["plan_id"]
    client.post(f"/api/plans/{plan_id}/pin", json={"task_id": MOVABLE_TASK})
    _status(client, plan_id, "REVIEWED")
    _status(client, plan_id, "APPROVED", actor="Sr. DEN Pune", note="OK")

    rows = list(csv.reader(io.StringIO(client.get(f"/api/plans/{plan_id}/export/csv").text)))
    meta = {r[0]: r[1] for r in rows if len(r) >= 2 and r[0].startswith("#")}
    assert meta["# Plan Status"] == "APPROVED"
    assert meta["# Approved By"] == "Sr. DEN Pune"
    assert meta["# Approved At"]
    assert meta["# Status Note"] == "OK"
    header = next(r for r in rows if r and r[0] == "Task ID")
    assert header[-1] == "Pinned By Planner"
    pinned = [r for r in rows if r and r[0] == MOVABLE_TASK]
    assert pinned and pinned[0][-1] == "YES"

    payload = json.loads(client.get(f"/api/plans/{plan_id}/export/json").text)
    assert payload["status"] == "APPROVED"
    assert payload["approved_by"] == "Sr. DEN Pune"
    assert payload["approved_at"]
    assert payload["pinned_assignments"] == {MOVABLE_TASK: _block_of(_plan(client), MOVABLE_TASK)}
    assert [e["action"] for e in _after_created(payload["audit_log"])] == ["PIN", "STATUS_CHANGE", "STATUS_CHANGE"]

    latest = json.loads(client.get("/api/plans/export/json").text)
    assert latest["status"] == "APPROVED"


def test_shared_read_only_workspace_rejects_review_actions(login):
    anon = TestClient(app)
    plan_id = anon.get("/api/plans/latest").json()["plan_id"]
    actions = [
        (f"/api/plans/{plan_id}/status", {"status": "REVIEWED"}),
        (f"/api/plans/{plan_id}/pin", {"task_id": MOVABLE_TASK}),
        (f"/api/plans/{plan_id}/move", {"task_id": MOVABLE_TASK, "new_block_id": "BLK-CK-NIGHT-02-UP"}),
        (f"/api/plans/{plan_id}/reoptimize", {}),
    ]
    planner = TestClient(app, headers=login(f"shared-{uuid.uuid4().hex[:8]}", "PLANNER"))
    for path, body in actions:
        # Anonymous: log in first. A planner still cannot change the shared demo workspace.
        assert anon.post(path, json=body).status_code == 401
        res = planner.post(path, json=body)
        assert res.status_code == 403 and "read-only" in res.json()["error"]["message"]
    # Reads still work without a login (public demo mode).
    assert anon.get(f"/api/plans/{plan_id}/audit").status_code == 200
    assert anon.get(f"/api/plans/{plan_id}/tasks/{MOVABLE_TASK}/feasible-blocks").status_code == 200


def test_status_is_validated_and_body_actor_is_ignored(client):
    plan_id = _plan(client)["plan_id"]
    assert client.post(f"/api/plans/{plan_id}/status", json={"status": "DONE"}).status_code == 422
    # A client cannot claim to be someone else: the logged-in planner is recorded.
    res = client.post(f"/api/plans/{plan_id}/status", json={"status": "REVIEWED", "actor": "Someone Else"})
    assert res.status_code == 200
    assert res.json()["audit_log"][-1]["actor"] == "planner"
