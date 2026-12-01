"""
Rolling horizon over HTTP (task P12): horizon fields on plans, and POST /api/plans/optimize
with rolling=true (needs an APPROVED plan; frozen blocks come back unchanged).

The demo fixture's blocks all start on its first two days, so with the default
freeze_days=2 every block is frozen and the rolling plan equals the approved one.
"""

import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

backend_dir = Path(__file__).resolve().parent.parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.main import app
from app.services.state_service import WORKSPACE_HEADER


@pytest.fixture
def client():
    test_client = TestClient(app, headers={WORKSPACE_HEADER: f"rolling-{uuid.uuid4().hex[:12]}"})
    res = test_client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "fixed_windows"})
    assert res.status_code == 200, res.text
    return test_client


def _approve(client, plan_id):
    for status in ("REVIEWED", "APPROVED"):
        res = client.post(f"/api/plans/{plan_id}/status", json={"status": status, "actor": "planner"})
        assert res.status_code == 200, res.text


def _assignments(plan):
    return sorted((st["task_id"], st["block_id"], st["scheduled_start"], st["scheduled_end"]) for st in plan["scheduled_tasks"])


def test_plans_report_their_horizon(client):
    plan = client.get("/api/plans/latest").json()
    start = datetime.fromisoformat(plan["plan_start"])
    end = datetime.fromisoformat(plan["horizon_end"])
    assert end - start == timedelta(days=7)
    assert (start.hour, start.minute) == (0, 0)

    res = client.post("/api/plans/baseline?horizon=MONTHLY")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["horizon"] == "MONTHLY"
    assert datetime.fromisoformat(body["horizon_end"]) - datetime.fromisoformat(body["plan_start"]) == timedelta(days=30)


def test_rolling_without_an_approved_plan_is_409(client):
    res = client.post("/api/plans/optimize", json={"rolling": True})
    assert res.status_code == 409
    assert "APPROVED" in res.json()["error"]["message"]


def test_rolling_replan_over_http_keeps_frozen_blocks(client):
    approved = client.get("/api/plans/latest").json()
    _approve(client, approved["plan_id"])

    res = client.post("/api/plans/optimize", json={"rolling": True, "freeze_days": 8})
    assert res.status_code == 422
    assert any(r.startswith("FREEZE_TOO_LONG") for r in res.json()["error"]["reasons"])

    res = client.post(
        "/api/plans/optimize",
        json={"rolling": True, "objective_profile": "fixed_windows", "source_plan_id": approved["plan_id"]},
    )
    assert res.status_code == 200, res.text
    rolled = res.json()
    assert rolled["plan_id"].startswith(f"{approved['plan_id']}-ROLL-")
    assert rolled["status"] == "DRAFT"
    assert rolled["rolled_from_plan_id"] == approved["plan_id"]
    assert rolled["plan_start"] == approved["plan_start"]
    assert datetime.fromisoformat(rolled["frozen_until"]) == datetime.fromisoformat(approved["plan_start"]) + timedelta(days=2)
    assert set(approved["blocks_used"]) <= set(rolled["frozen_block_ids"])
    assert _assignments(rolled) == _assignments(approved)
    assert client.get("/api/plans/latest").json()["plan_id"] == rolled["plan_id"]

    # Frozen blocks cannot be edited in the rolling draft.
    frozen_task = rolled["scheduled_tasks"][0]
    other = next(b for b in rolled["frozen_block_ids"] if b != frozen_task["block_id"])
    res = client.post(
        f"/api/plans/{rolled['plan_id']}/move",
        json={"task_id": frozen_task["task_id"], "new_block_id": other, "actor": "planner"},
    )
    assert res.status_code == 422
    assert any(r.startswith("FROZEN_BLOCK") for r in res.json()["error"]["reasons"])
