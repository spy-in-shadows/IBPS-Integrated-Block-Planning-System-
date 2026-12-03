"""
Workspace isolation (task P05): one visitor's upload or reset must not change what
other visitors see. Each browser sends a random X-Workspace-Id; requests without it
read a shared default workspace that refuses changes with 403.
"""

import threading
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.state_service import (
    WORKSPACE_HEADER,
    StateService,
    WorkspaceRegistry,
    bind_state,
    get_state,
    workspace_registry,
)

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial

TASKS_CSV = (
    "task_id,department,asset_id,asset_type,corridor_id,location,defect_type,severity,"
    "criticality,safety_risk,overdue_days,estimated_duration_min,crew_required\n"
    "WS-T1,ENGINEERING,AST-1,RAIL_TRACK,CSTM-KYN,KM 10/2,RAIL_CRACK,CRITICAL,9,9,3,60,4\n"
    "WS-T2,TRD,AST-2,OHE,CSTM-KYN,KM 12/0,OHE_SAG,MAJOR,6,5,1,45,3\n"
)

EMERGENCY = {
    "task": {
        "task_id": "EMG-WS-1",
        "department": "ENGINEERING",
        "corridor_id": "KYN-PUN",
        "severity": "CRITICAL",
        "duration_minutes": 60,
        "crew_required": 2,
    }
}


def _ws(name: str) -> str:
    return f"{name}-{uuid.uuid4().hex[:8]}"


@pytest.fixture(scope="module")
def anon():
    return TestClient(app)


def _client(workspace_id: str) -> TestClient:
    return TestClient(app, headers={WORKSPACE_HEADER: workspace_id})


def test_upload_in_workspace_a_does_not_change_dashboard_in_b(anon):
    a, b = _client(_ws("ws-a")), _client(_ws("ws-b"))
    before_b = b.get("/api/dashboard").json()
    before_default = anon.get("/api/dashboard").json()
    assert before_b["tasks"]["total"] == 29

    res = a.post("/api/ingest/csv", json={"tasks_csv": TASKS_CSV})
    assert res.status_code == 200, res.text

    assert a.get("/api/dashboard").json()["tasks"]["total"] == 2
    assert b.get("/api/dashboard").json() == before_b
    assert anon.get("/api/dashboard").json() == before_default
    assert b.get("/api/ingest/cleaning-report").json()["report"] is None


# slow: switching workspace B to the full dataset solves it (both CP-SAT passes run to their limits, about 60 s).
@pytest.mark.slow
def test_reset_and_dataset_switch_stay_in_their_workspace():
    a, b = _client(_ws("ws-a")), _client(_ws("ws-b"))
    assert a.post("/api/ingest/csv", json={"tasks_csv": TASKS_CSV}).status_code == 200
    assert b.post("/api/datasets/switch", json={"dataset_type": "full_dataset"}).status_code == 200
    full_total = b.get("/api/dashboard").json()["tasks"]["total"]

    assert a.post("/api/ingest/reset-demo").status_code == 200
    assert a.get("/api/dashboard").json()["tasks"]["total"] == 29
    assert b.get("/api/dashboard").json()["tasks"]["total"] == full_total
    assert b.get("/api/datasets").json()["active_dataset"] == "full_dataset"


def test_plan_registry_and_contingency_are_per_workspace():
    a, b = _client(_ws("ws-a")), _client(_ws("ws-b"))
    registry_b = b.get("/api/plans/registry").json()
    res = a.post("/api/plans/what-if", json=EMERGENCY)
    assert res.status_code == 200, res.text
    new_id = res.json()["after"]["plan_id"]
    assert new_id.endswith("-CONT-01")

    assert new_id in {p["plan_id"] for p in a.get("/api/plans/registry").json()}
    assert b.get("/api/plans/registry").json() == registry_b
    assert a.get(f"/api/plans/{new_id}/export/csv").status_code == 200
    assert b.get(f"/api/plans/{new_id}/export/csv").status_code == 404
    # Download links cannot send headers, so the query parameter selects the workspace too.
    ws_a = a.headers[WORKSPACE_HEADER]
    assert TestClient(app).get(f"/api/plans/{new_id}/export/json?workspace_id={ws_a}").status_code == 200


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("post", "/api/ingest/csv", {"tasks_csv": TASKS_CSV}),
        ("post", "/api/ingest/reset-demo", None),
        ("post", "/api/datasets/switch", {"dataset_type": "full_dataset"}),
        ("post", "/api/plans/baseline", None),
        ("post", "/api/plans/optimize", {"horizon": "WEEKLY", "objective_profile": "balanced"}),
        ("post", "/api/plans/what-if", EMERGENCY),
        ("post", "/api/plans/contingency", EMERGENCY),
        ("post", "/api/plans/contingency/export/csv", EMERGENCY),
    ],
)
def test_default_workspace_rejects_changes_with_403(anon, method, path, body):
    before = anon.get("/api/plans/registry").json()
    res = getattr(anon, method)(path, json=body) if body is not None else getattr(anon, method)(path)
    assert res.status_code == 403
    assert WORKSPACE_HEADER in res.json()["error"]["message"]
    assert anon.get("/api/plans/registry").json() == before


def test_default_workspace_rejects_multipart_upload(anon):
    res = anon.post("/api/ingest/upload-files", files={"tasks_file": ("t.csv", TASKS_CSV, "text/csv")})
    assert res.status_code == 403


def test_default_workspace_is_readable(anon):
    assert anon.get("/api/health").status_code == 200
    assert anon.get("/api/dashboard").json()["tasks"]["total"] == 29
    assert anon.get("/api/plans/comparison").status_code == 200


@pytest.mark.parametrize("bad", ["short", "has space here", "x" * 65, "semi;colon-1234"])
def test_invalid_workspace_id_is_rejected(bad):
    res = TestClient(app, headers={WORKSPACE_HEADER: bad}).get("/api/dashboard")
    assert res.status_code == 400


def test_registry_evicts_least_recently_used_beyond_max():
    reg = WorkspaceRegistry(max_workspaces=2, idle_seconds=10_000)
    s1 = reg.get("workspace-1")
    reg.get("workspace-2")
    assert reg.get("workspace-1") is s1  # touch 1 so 2 is least recently used
    reg.get("workspace-3")
    assert len(reg) == 2
    assert "workspace-2" not in reg
    assert "workspace-1" in reg and "workspace-3" in reg


def test_registry_evicts_idle_workspaces():
    now = [0.0]
    reg = WorkspaceRegistry(max_workspaces=50, idle_seconds=2 * 60 * 60, clock=lambda: now[0])
    s1 = reg.get("workspace-1")
    now[0] = 60 * 60
    reg.get("workspace-2")
    now[0] = 2 * 60 * 60 + 1  # workspace-1 idle > 2 h, workspace-2 idle 1 h
    reg.get("workspace-3")
    assert "workspace-1" not in reg
    assert "workspace-2" in reg
    assert reg.get("workspace-1") is not s1  # comes back as a fresh demo workspace


def test_module_registry_limits_match_spec():
    assert workspace_registry.max_workspaces == 50
    assert workspace_registry.idle_seconds == 2 * 60 * 60
    assert workspace_registry.default.read_only is True


def test_get_state_follows_bound_workspace():
    state = StateService()
    assert get_state() is workspace_registry.default
    with bind_state(state):
        assert get_state() is state
    assert get_state() is workspace_registry.default


def test_each_workspace_has_its_own_lock():
    assert StateService()._lock is not StateService()._lock


def test_concurrent_plan_sequence_and_registration_are_atomic():
    state = StateService()
    base = state.optimized_plan
    errors = []

    def worker():
        try:
            for _ in range(20):
                plan = base.model_copy(deep=True)
                state.register_contingency_plan(base.plan_id, plan, tasks=state.tasks, emergency_task=state.tasks[0])
        except Exception as exc:  # pragma: no cover - surfaced by the assert below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert state.plan_sequence == 160
    cont_ids = [pid for pid in state.plans_registry if "-CONT-" in pid]
    assert len(cont_ids) == 160 == len(set(cont_ids))
    assert set(state.plan_tasks_registry) == set(state.plans_registry)
