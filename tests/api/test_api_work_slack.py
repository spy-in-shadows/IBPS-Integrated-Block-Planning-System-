"""
Work slack over HTTP (P20): GET /api/benchmark/tradeoff serves results/tradeoff.json, and
POST /api/plans/optimize takes work_slack_pct (0 to 10), stores it on the plan and in the
audit log.
"""

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.api.routes import benchmark as benchmark_route
from app.config import REPO_ROOT
from app.main import app
from app.services.state_service import WORKSPACE_HEADER

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial


@pytest.fixture
def client():
    return TestClient(app, headers={WORKSPACE_HEADER: f"slack-{uuid.uuid4().hex[:12]}"})


def test_tradeoff_endpoint_returns_the_committed_json(client):
    res = client.get("/api/benchmark/tradeoff")
    assert res.status_code == 200, res.text
    committed = json.loads((REPO_ROOT / "results" / "tradeoff.json").read_text(encoding="utf-8"))
    body = res.json()
    assert body == committed
    assert body["synthetic"] is True
    kinds = [p["kind"] for p in body["points"]]
    assert kinds.count("ibps") == len(body["work_slack_pct"]) and kinds.count("baseline") == 3


def test_tradeoff_endpoint_404_without_results(client, tmp_path, monkeypatch):
    monkeypatch.setenv(benchmark_route.ENV_RESULTS_DIR, str(tmp_path))
    res = client.get("/api/benchmark/tradeoff")
    assert res.status_code == 404


def test_plan_request_stores_work_slack_on_plan_and_audit_log(client):
    res = client.post(
        "/api/plans/optimize",
        json={"horizon": "WEEKLY", "objective_profile": "fixed_windows", "work_slack_pct": 3},
    )
    assert res.status_code == 200, res.text
    plan = res.json()
    assert plan["work_slack_pct"] == 3
    created = [e for e in plan["audit_log"] if e["action"] == "CREATED"]
    assert len(created) == 1 and created[0]["after"]["work_slack_pct"] == 3

    # Stored: the review endpoint and the latest plan read it back.
    review = client.get(f"/api/plans/{plan['plan_id']}/review").json()
    assert review["work_slack_pct"] == 3
    assert client.get("/api/plans/latest").json()["work_slack_pct"] == 3


def test_plan_request_defaults_to_zero_work_slack(client):
    res = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "fixed_windows"})
    assert res.status_code == 200, res.text
    plan = res.json()
    assert plan["work_slack_pct"] == 0
    assert plan["objective_breakdown"]["primary_pass_objective_floor"] == plan["objective_breakdown"]["primary_pass_objective_value"]


@pytest.mark.parametrize("value", [-1, 10.5, 50])
def test_out_of_range_work_slack_is_rejected(client, value):
    res = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "work_slack_pct": value})
    assert res.status_code == 422, res.text
