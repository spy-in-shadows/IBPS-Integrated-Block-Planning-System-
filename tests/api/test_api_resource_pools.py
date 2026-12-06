"""
P28: crew pools and named machines through the API (CSV ingestion, persistence, planner
moves). All data is synthetic.
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.db.store import reset_store
from app.main import app
from app.services.state_service import WORKSPACE_HEADER, workspace_registry

# serial: ingesting runs CP-SAT solves with wall-clock limits (see test_api_persistence.py).
pytestmark = pytest.mark.serial

TASKS_HEADER = (
    "Task ID,Department,Asset ID,Asset Type,Corridor,Location,Defect Type,Severity,Criticality,Safety Risk,"
    "Overdue Days,Duration (min),Crew,Earliest Start,Deadline,Machines\n"
)
# Two OHE jobs at the same time of night on different corridors, both needing tower wagon TW-X.
TWO_WAGON_TASKS = TASKS_HEADER + (
    "RP-KP,TRD,OHE-1,OHE_WIRE,KYN-PUN,KM 70/1,CONTACT_WIRE_ADJUSTMENT,MAJOR,80,80,1,120,2,"
    "2026-09-01 00:00,2026-09-02 23:59,TW-X\n"
    "RP-CK,TRD,OHE-2,OHE_WIRE,CSTM-KYN,KM 20/1,CONTACT_WIRE_ADJUSTMENT,MAJOR,70,70,1,120,2,"
    "2026-09-01 00:00,2026-09-02 23:59,TW-X\n"
)
BLOCKS = (
    "Block ID,Corridor,Track Sections,Start Time,End Time,Available Capacity,Resource Capacity,"
    "Safety Constraints,Permitted Departments,Traffic Density\n"
    "RP-B-KP,KYN-PUN,,2026-09-01 01:00,2026-09-01 03:00,3,10,POWER_BLOCK_AVAILABLE;TRAFFIC_BLOCK_GRANTED,"
    "ENGINEERING;S&T;TRD,LOW\n"
    "RP-B-CK,CSTM-KYN,,2026-09-01 01:00,2026-09-01 03:00,3,10,POWER_BLOCK_AVAILABLE;TRAFFIC_BLOCK_GRANTED,"
    "ENGINEERING;S&T;TRD,LOW\n"
)
MACHINES = "Machine ID,Machine Type,Department,Home Corridor,Buffer (min)\nTW-X,TOWER_WAGON,TRD,KYN-PUN,30\n"
POOLS = "Pool ID,Department,Depot,Corridors,Gangs,Gang Size\nTRD-X,TRD,KALYAN,KYN-PUN;CSTM-KYN,4,3\n"


def _client() -> TestClient:
    return TestClient(app, headers={WORKSPACE_HEADER: f"rp-{uuid.uuid4().hex[:10]}"})


def test_templates_for_crew_pools_and_machines():
    client = _client()
    pools = client.get("/api/ingest/templates/crew_pools")
    machines = client.get("/api/ingest/templates/machines")
    assert pools.status_code == machines.status_code == 200
    assert pools.text.startswith("Pool ID,Department,Depot,Corridors,Gangs,Gang Size")
    assert "TW-KYN-01,TOWER_WAGON" in machines.text
    tasks = client.get("/api/ingest/templates/tasks").text
    assert tasks.splitlines()[0].endswith(",Machines")


def test_template_upload_with_crew_pools_and_machines_is_accepted():
    client = _client()
    payload = {
        "tasks_csv": client.get("/api/ingest/templates/tasks").text,
        "blocks_csv": client.get("/api/ingest/templates/blocks").text,
        "crew_pools_csv": client.get("/api/ingest/templates/crew_pools").text,
        "machines_csv": client.get("/api/ingest/templates/machines").text,
    }
    res = client.post("/api/ingest/csv", json=payload)
    assert res.status_code == 200, res.text
    report = res.json()["report"]
    assert report["crew_pools"]["valid_rows"] == 4 and report["machines"]["valid_rows"] == 6
    assert report["summary"]["total_crew_pools"] == 4 and report["summary"]["total_machines"] == 6


def test_unknown_machine_fails_the_upload_with_a_clear_error_and_changes_nothing():
    client = _client()
    before = client.get("/api/plans/latest").json()["plan_id"]
    bad = TASKS_HEADER + (
        "RP-1,TRD,OHE-1,OHE_WIRE,KYN-PUN,KM 70/1,CONTACT_WIRE_ADJUSTMENT,MAJOR,80,80,1,60,2,"
        "2026-09-01 00:00,2026-09-02 23:59,TOWER-WAGON-9\n"
    )
    res = client.post("/api/ingest/csv", json={"tasks_csv": bad})
    assert res.status_code == 422
    message = res.json()["error"]["message"]
    assert "RP-1" in message and "TOWER-WAGON-9" in message and "TW-KYN-01" in message
    assert client.get("/api/plans/latest").json()["plan_id"] == before
    # A machines CSV without it fails too, even though the fixture had other machines.
    res = client.post("/api/ingest/csv", json={"tasks_csv": TWO_WAGON_TASKS, "machines_csv": MACHINES.replace("TW-X", "TW-Y")})
    assert res.status_code == 422 and "TW-X" in res.json()["error"]["message"]


def test_bad_crew_pool_rows_are_rejected_and_two_depots_for_one_corridor_fail():
    client = _client()
    pools = POOLS + "TRD-Y,TRD,PUNE,KYN-PUN,0,3\n"
    res = client.post("/api/ingest/csv", json={
        "tasks_csv": TWO_WAGON_TASKS, "blocks_csv": BLOCKS, "machines_csv": MACHINES, "crew_pools_csv": pools,
    })
    assert res.status_code == 200
    assert res.json()["report"]["crew_pools"]["rejected_count"] == 1
    clash = POOLS + "TRD-Z,TRD,PUNE,KYN-PUN,2,3\n"
    res = client.post("/api/ingest/csv", json={
        "tasks_csv": TWO_WAGON_TASKS, "blocks_csv": BLOCKS, "machines_csv": MACHINES, "crew_pools_csv": clash,
    })
    assert res.status_code == 422 and "two crew pools" in res.json()["error"]["message"]


def _upload_two_wagon_dataset(client: TestClient) -> dict:
    res = client.post("/api/ingest/csv", json={
        "tasks_csv": TWO_WAGON_TASKS, "blocks_csv": BLOCKS, "machines_csv": MACHINES, "crew_pools_csv": POOLS,
    })
    assert res.status_code == 200, res.text
    return client.get("/api/plans/latest").json()


def test_one_tower_wagon_serves_one_of_two_overlapping_blocks_and_moves_respect_it():
    client = _client()
    plan = _upload_two_wagon_dataset(client)
    # The upload keeps the workspace's trains: KYN-PUN carries the real KYN-KJT timetable
    # (P29), whose trains run through RP-B-KP, and CSTM-KYN has none at that hour, so the
    # wagon goes to the CSTM-KYN job.
    assert [st["task_id"] for st in plan["scheduled_tasks"]] == ["RP-CK"]
    assert plan["unscheduled_tasks"] == ["RP-KP"]
    # Diagnostics name the machine and the task holding it.
    diag = client.get("/api/plans/diagnostics").json()
    reasons = diag["unscheduled_tasks_diagnostics"]["RP-KP"]
    assert any("MACHINE_CLASH" in r and "TW-X" in r and "RP-CK" in r for r in reasons), reasons
    # A planner cannot move the other job into the same night: the wagon is busy.
    res = client.post(f"/api/plans/{plan['plan_id']}/move", json={"task_id": "RP-KP", "new_block_id": "RP-B-KP"})
    assert res.status_code == 422
    reasons = res.json()["error"]["reasons"]
    assert any(r.startswith("RESOURCE_CLASH") and "TW-X" in r and "RP-CK" in r for r in reasons), reasons


def test_uploaded_machines_survive_a_restart():
    ws = f"rp-{uuid.uuid4().hex[:10]}"
    client = TestClient(app, headers={WORKSPACE_HEADER: ws})
    _upload_two_wagon_dataset(client)
    workspace_registry.clear()
    reset_store()
    client = TestClient(app, headers={WORKSPACE_HEADER: ws})
    # Tasks only: the machine list is the stored one, so TW-X is still known.
    res = client.post("/api/ingest/csv", json={"tasks_csv": TWO_WAGON_TASKS, "blocks_csv": BLOCKS})
    assert res.status_code == 200, res.text
    assert res.json()["report"]["summary"]["total_machines"] == 1
