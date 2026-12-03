"""
Emergency task department/severity parsing (task P08, issue #13).

The what-if payload used to take free text and guess the department from
substrings, so "TRD substation" became S&T. Department and severity are now
enums: known values (or enum names) are accepted, anything else is a 422.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app
from app.domain.enums import Department, Severity
from app.schemas.what_if import EmergencyTaskInput, WhatIfReplanRequest
from app.services.state_service import WORKSPACE_HEADER, StateService, bind_state
from app.services.what_if_service import WhatIfService

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial


@pytest.fixture(scope="module")
def client():
    return TestClient(app, headers={WORKSPACE_HEADER: f"test-what-if-enums-{uuid.uuid4().hex[:8]}"})


def _payload(**overrides):
    task = {
        "task_id": "EMERGENCY-P08-001",
        "department": "ENGINEERING",
        "corridor_id": "KYN-PUN",
        "severity": "CRITICAL",
    }
    task.update(overrides)
    return {"task": task}


# ─── Schema level ────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "raw, expected",
    [
        ("TRD", Department.TRD),
        ("S_AND_T", Department.S_AND_T),
        ("S&T", Department.S_AND_T),
        ("ENGINEERING", Department.ENGINEERING),
        (" trd ", Department.TRD),
        ("s_and_t", Department.S_AND_T),
    ],
)
def test_department_accepts_enum_values_and_names(raw, expected):
    assert EmergencyTaskInput(department=raw).department is expected


@pytest.mark.parametrize("raw", ["TRD substation", "Signals", "OHE", "", "ENG", "S and T"])
def test_department_rejects_unknown_values(raw):
    with pytest.raises(ValidationError):
        EmergencyTaskInput(department=raw)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("CRITICAL", Severity.CRITICAL),
        ("major", Severity.MAJOR),
        ("MINOR", Severity.MINOR),
        ("ROUTINE", Severity.ROUTINE),
    ],
)
def test_severity_accepts_enum_values(raw, expected):
    assert EmergencyTaskInput(severity=raw).severity is expected


@pytest.mark.parametrize("raw", ["CRIT", "5", "Critical defect", "", "URGENT"])
def test_severity_rejects_unknown_values(raw):
    with pytest.raises(ValidationError):
        EmergencyTaskInput(severity=raw)


def test_defaults_are_enums():
    task = EmergencyTaskInput()
    assert task.department is Department.ENGINEERING
    assert task.severity is Severity.CRITICAL


# ─── Service level: the department reaches the injected domain task ──────────

@pytest.mark.parametrize("raw, expected", [("TRD", Department.TRD), ("S_AND_T", Department.S_AND_T)])
def test_replan_uses_requested_department(raw, expected):
    state = StateService()
    request = WhatIfReplanRequest(task=EmergencyTaskInput(task_id=f"EMERGENCY-P08-{raw}", department=raw))
    with bind_state(state):
        response = WhatIfService.replan_emergency_task(request)
        tasks = state.get_tasks_for_plan(response.diff.new_plan_id)
    emergency = next(t for t in tasks if t.task_id == f"EMERGENCY-P08-{raw}")
    assert emergency.department is expected


# ─── API level ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "path", ["/api/plans/what-if", "/api/plans/contingency", "/api/plans/what-if/export/csv"]
)
def test_api_rejects_unknown_department_with_422(client, path):
    response = client.post(path, json=_payload(department="TRD substation"))
    assert response.status_code == 422
    details = " ".join(response.json()["error"]["details"])
    assert "department" in details
    assert "TRD substation" in details


def test_api_rejects_unknown_severity_with_422(client):
    response = client.post("/api/plans/what-if", json=_payload(severity="CRIT"))
    assert response.status_code == 422
    assert "severity" in " ".join(response.json()["error"]["details"])


def test_api_accepts_enum_name_for_department(client):
    response = client.post("/api/plans/what-if", json=_payload(department="S_AND_T", task_id="EMERGENCY-P08-ST"))
    assert response.status_code == 200
    assert response.json()["diff"]["emergency_task_id"] == "EMERGENCY-P08-ST"
