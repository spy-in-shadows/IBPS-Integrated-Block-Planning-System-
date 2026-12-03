"""
PostgreSQL/SQLite persistence (P14): workspace state survives an API restart.

``_restart()`` simulates a restart in-process: it drops every in-memory workspace and
closes the database engine, so the next request rebuilds the workspace from the
(temporary SQLite) database. ``test_approved_plan_survives_a_real_process_restart``
does it for real with two separate Python processes.
"""

import json
import os
import subprocess
import sys
import textwrap
import uuid
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

from app.db.store import get_store, reset_store
from app.main import app
from app.services.state_service import WORKSPACE_HEADER, workspace_registry

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"

TASKS_CSV = (
    "task_id,department,asset_id,asset_type,corridor_id,location,defect_type,severity,"
    "criticality,safety_risk,overdue_days,estimated_duration_min,crew_required\n"
    "DB-T1,ENGINEERING,AST-1,RAIL_TRACK,CSTM-KYN,KM 10/2,RAIL_CRACK,CRITICAL,9,9,3,60,4\n"
    "DB-T2,TRD,AST-2,OHE,CSTM-KYN,KM 12/0,OHE_SAG,MAJOR,6,5,1,45,3\n"
)

EMERGENCY = {
    "task": {
        "task_id": "EMG-DB-1",
        "department": "ENGINEERING",
        "corridor_id": "KYN-PUN",
        "severity": "CRITICAL",
        "duration_minutes": 60,
        "crew_required": 2,
    }
}


def _client(workspace_id: str) -> TestClient:
    return TestClient(app, headers={WORKSPACE_HEADER: workspace_id})


def _new_ws(name: str) -> str:
    return f"{name}-{uuid.uuid4().hex[:10]}"


def _restart() -> None:
    workspace_registry.clear()
    reset_store()


def _approve(client: TestClient, plan_id: str) -> None:
    for status in ("REVIEWED", "APPROVED"):
        res = client.post(f"/api/plans/{plan_id}/status", json={"status": status, "note": status})
        assert res.status_code == 200, res.text


def test_approved_plan_and_audit_log_survive_restart():
    ws = _new_ws("persist-approve")
    client = _client(ws)
    plan_id = client.get("/api/plans/latest").json()["plan_id"]
    _approve(client, plan_id)
    before_review = client.get(f"/api/plans/{plan_id}/review").json()
    before_audit = client.get(f"/api/plans/{plan_id}/audit").json()
    before_registry = client.get("/api/plans/registry").json()
    before_dashboard = client.get("/api/dashboard").json()
    assert before_review["status"] == "APPROVED" and len(before_audit) == 2

    _restart()
    assert ws not in workspace_registry

    client = _client(ws)
    after_review = client.get(f"/api/plans/{plan_id}/review").json()
    assert after_review == before_review
    assert after_review["status"] == "APPROVED" and after_review["approved_by"] == "planner"
    assert client.get(f"/api/plans/{plan_id}/audit").json() == before_audit
    assert client.get("/api/plans/registry").json() == before_registry
    assert client.get("/api/plans/latest").json()["plan_id"] == plan_id
    assert client.get("/api/dashboard").json() == before_dashboard


def test_uploaded_dataset_and_cleaning_report_survive_restart():
    ws = _new_ws("persist-upload")
    client = _client(ws)
    assert client.post("/api/ingest/csv", json={"tasks_csv": TASKS_CSV}).status_code == 200
    report = client.get("/api/ingest/cleaning-report").json()
    assert report["report"] is not None

    _restart()

    client = _client(ws)
    assert client.get("/api/dashboard").json()["tasks"]["total"] == 2
    assert client.get("/api/ingest/cleaning-report").json() == report
    assert client.get("/api/datasets").json()["active_dataset"] == "user_uploaded"


def test_contingency_plan_and_plan_numbering_survive_restart():
    ws = _new_ws("persist-cont")
    client = _client(ws)
    res = client.post("/api/plans/contingency", json=EMERGENCY)
    assert res.status_code == 200, res.text
    first_ids = {p["plan_id"] for p in client.get("/api/plans/registry").json()}
    cont_ids = [pid for pid in first_ids if "-CONT-" in pid]
    assert len(cont_ids) == 1

    _restart()

    client = _client(ws)
    assert {p["plan_id"] for p in client.get("/api/plans/registry").json()} == first_ids
    assert client.get("/api/plans/latest").json()["plan_id"] == cont_ids[0]
    # The plan counter was restored, so a new contingency gets a fresh number.
    assert client.post("/api/plans/contingency", json=EMERGENCY).status_code == 200
    ids = {p["plan_id"] for p in client.get("/api/plans/registry").json()}
    assert len(ids) == len(first_ids) + 1


def test_dataset_reset_replaces_stored_plans():
    ws = _new_ws("persist-reset")
    client = _client(ws)
    old_plan = client.get("/api/plans/latest").json()["plan_id"]
    _approve(client, old_plan)
    assert client.post("/api/ingest/csv", json={"tasks_csv": TASKS_CSV}).status_code == 200

    _restart()

    client = _client(ws)
    ids = {p["plan_id"] for p in client.get("/api/plans/registry").json()}
    assert old_plan not in ids
    assert client.get(f"/api/plans/{old_plan}/review").status_code == 404


def test_default_workspace_is_not_stored():
    TestClient(app).get("/api/dashboard")
    assert get_store().load_workspace("default") is None


def test_approved_plan_survives_a_real_process_restart(tmp_path):
    """Acceptance check: two separate API processes share one database file.

    Real login (no test stand-in): the first process seeds the demo planner "alice"
    from environment variables at startup and approves as her.
    """
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{tmp_path / 'restart.db'}",
        "PYTHONPATH": str(BACKEND_DIR),
        "IBPS_DEMO_PLANNER_USERNAME": "alice",
        "IBPS_DEMO_PLANNER_PASSWORD": uuid.uuid4().hex,
    }
    ws = _new_ws("persist-proc")
    first = textwrap.dedent(f"""
        import json
        from fastapi.testclient import TestClient
        from app.main import app
        import os
        with TestClient(app, headers={{"X-Workspace-Id": "{ws}"}}) as c:
            token = c.post("/api/auth/token", data={{
                "username": "alice", "password": os.environ["IBPS_DEMO_PLANNER_PASSWORD"],
            }}).json()["access_token"]
            c.headers["Authorization"] = f"Bearer {{token}}"
            pid = c.get("/api/plans/latest").json()["plan_id"]
            for s in ("REVIEWED", "APPROVED"):
                assert c.post(f"/api/plans/{{pid}}/status", json={{"status": s}}).status_code == 200
            print(json.dumps({{"review": c.get(f"/api/plans/{{pid}}/review").json(),
                               "audit": c.get(f"/api/plans/{{pid}}/audit").json()}}))
    """)
    # The second process reads as alice too: without a login, a request with a workspace id
    # is a guest and reads that id's guest workspace, which is never saved (P24). The
    # anonymous read is checked as well: it must not see the saved plan.
    second = textwrap.dedent(f"""
        import json, os, sys
        from fastapi.testclient import TestClient
        from app.main import app
        pid = sys.argv[1]
        with TestClient(app, headers={{"X-Workspace-Id": "{ws}"}}) as c:
            anonymous_status = c.get(f"/api/plans/{{pid}}/review").status_code
            token = c.post("/api/auth/token", data={{
                "username": "alice", "password": os.environ["IBPS_DEMO_PLANNER_PASSWORD"],
            }}).json()["access_token"]
            c.headers["Authorization"] = f"Bearer {{token}}"
            print(json.dumps({{"review": c.get(f"/api/plans/{{pid}}/review").json(),
                               "audit": c.get(f"/api/plans/{{pid}}/audit").json(),
                               "anonymous_status": anonymous_status}}))
    """)

    def run(code: str, *args: str) -> dict:
        proc = subprocess.run(
            [sys.executable, "-c", code, *args], env=env, cwd=tmp_path,
            capture_output=True, text=True, timeout=300,
        )
        assert proc.returncode == 0, proc.stderr[-3000:]
        return json.loads(proc.stdout.strip().splitlines()[-1])

    before = run(first)
    plan_id = before["review"]["plan_id"]
    assert before["review"]["status"] == "APPROVED"
    assert before["review"]["approved_by"] == "alice"

    after = run(second, plan_id)
    assert after.pop("anonymous_status") == 404
    assert after == before
    assert [e["after"]["status"] for e in after["audit"]] == ["REVIEWED", "APPROVED"]
