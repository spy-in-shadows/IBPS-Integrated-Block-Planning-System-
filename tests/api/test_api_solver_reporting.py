"""
API checks for honest solver reporting (task P03): plan and diagnostics responses carry
solver_status, wall_time_seconds and optimality_gap_pct.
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
    return TestClient(app, headers={WORKSPACE_HEADER: f"test-solver-reporting-{uuid.uuid4().hex[:8]}"})


def test_optimized_plan_response_reports_status_time_and_gap(client):
    data = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "balanced"}).json()
    assert data["solver_status"] == "OPTIMAL"
    assert data["optimality_gap_pct"] == 0.0
    assert data["wall_time_seconds"] > 0
    assert 0 < data["model_build_seconds"] <= data["wall_time_seconds"]

    latest = client.get("/api/plans/latest?plan_type=optimized").json()
    assert latest["plan_id"] == data["plan_id"]
    assert latest["wall_time_seconds"] == data["wall_time_seconds"]
    assert latest["optimality_gap_pct"] == data["optimality_gap_pct"]


def test_pure_csp_plan_has_no_gap(client):
    data = client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "pure_csp"}).json()
    assert data["solver_status"] in ("OPTIMAL", "FEASIBLE")
    assert data["optimality_gap_pct"] is None
    assert data["wall_time_seconds"] > 0
    # Restore the default balanced plan for later tests.
    client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "balanced"})


def test_baseline_plan_has_no_solver_timing(client):
    data = client.post("/api/plans/baseline?horizon=WEEKLY").json()
    assert "wall_time_seconds" in data and data["wall_time_seconds"] is None
    assert "optimality_gap_pct" in data and data["optimality_gap_pct"] is None


def test_diagnostics_reports_status_gap_and_timing(client):
    data = client.get("/api/plans/diagnostics").json()
    assert data["solver_status"] == "OPTIMAL"
    assert data["optimality_gap_pct"] == 0.0
    assert data["wall_time_seconds"] >= data["solver_wall_time_seconds"] > 0
    assert data["model_build_seconds"] > 0
    assert data["objective_value"] == data["objective_contributions"]["total_objective_value"]
    assert data["num_search_workers"] >= 1
    assert data["time_limit_seconds"] > 0
