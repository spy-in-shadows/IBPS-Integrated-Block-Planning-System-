"""
Rolling Block Programme export (P18): CSV and PDF with section, date, block time,
departments, tasks and approver, one row per used block and track section.
"""

import csv
import io
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.export_service import RBP_COLUMNS
from app.services.state_service import WORKSPACE_HEADER

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = [pytest.mark.real_auth, pytest.mark.serial]

_TOKENS: dict = {}


@pytest.fixture
def client(login):
    test_client = TestClient(app, headers={WORKSPACE_HEADER: f"rbp-{uuid.uuid4().hex[:12]}"})
    if "planner" not in _TOKENS:
        _TOKENS["planner"] = login(f"rbp-{uuid.uuid4().hex[:8]}", "PLANNER", display_name="Sr. DEN Pune")
    test_client.headers.update(_TOKENS["planner"])
    res = test_client.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "fixed_windows"})
    assert res.status_code == 200, res.text
    return test_client


def _rbp_rows(text):
    rows = list(csv.reader(io.StringIO(text)))
    meta = {r[0]: r[1] for r in rows if len(r) >= 2 and r[0].startswith("#")}
    header_at = next(i for i, r in enumerate(rows) if r and r[0] == "S.No")
    header = rows[header_at]
    body = [dict(zip(header, r)) for r in rows[header_at + 1:] if r]
    return meta, header, body


def test_rbp_csv_has_one_row_per_block_and_section(client):
    plan = client.get("/api/plans/latest").json()
    res = client.get(f"/api/plans/{plan['plan_id']}/export/rbp/csv")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert "ibps_rolling_block_programme_" in res.headers["content-disposition"]

    meta, header, body = _rbp_rows(res.text)
    assert header == RBP_COLUMNS
    assert meta["# Plan ID"] == plan["plan_id"]
    assert meta["# Plan Status"] == "DRAFT"

    # Every scheduled task appears exactly once, in the row of its own block.
    block_of = {st["task_id"]: st["block_id"] for st in plan["scheduled_tasks"]}
    listed = {}
    for row in body:
        for label in row["Tasks"].split("; "):
            task_id = label.split(" ", 1)[0]
            assert task_id not in listed
            listed[task_id] = row["Block ID"]
    assert listed == block_of

    # Rows are unique per (block, section), numbered from 1, sorted by date + block time.
    keys = [(r["Block ID"], r["Section"]) for r in body]
    assert len(keys) == len(set(keys))
    assert [r["S.No"] for r in body] == [str(i) for i in range(1, len(body) + 1)]
    starts = [(r["Date"], r["Block Time"][:5]) for r in body]
    assert starts == sorted(starts)

    for row in body:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["Date"])
        assert re.fullmatch(r"\d{2}:\d{2}-\d{2}:\d{2}", row["Block Time"])
        assert int(row["Duration (min)"]) > 0
        assert row["Section"]
        assert row["Departments"]
        assert row["Approver"] == "Not approved (DRAFT)"


def test_rbp_block_time_and_departments_match_the_plan(client):
    plan = client.get("/api/plans/latest").json()
    blocks = {b["block_id"]: b for b in client.get("/api/blocks").json()}
    tasks = {t["task_id"]: t for t in client.get("/api/tasks").json()}
    _, _, body = _rbp_rows(client.get(f"/api/plans/{plan['plan_id']}/export/rbp/csv").text)
    for row in body:
        block = blocks[row["Block ID"]]
        # Fixed-window plan: the possession is the whole block window (IST, "+05:30" in the API).
        assert row["Date"] == block["start_time"][:10]
        assert row["Block Time"] == f"{block['start_time'][11:16]}-{block['end_time'][11:16]}"
        row_tasks = [label.split(" ", 1)[0] for label in row["Tasks"].split("; ")]
        assert row["Departments"] == ", ".join(sorted({tasks[t]["department"] for t in row_tasks}))
        for task_id in row_tasks:
            assert tasks[task_id]["section_id"] == row["Section"]
            assert f"{task_id} ({tasks[task_id]['defect_type']})" in row["Tasks"]


def test_rbp_names_the_approver_once_approved(client):
    plan_id = client.get("/api/plans/latest").json()["plan_id"]
    assert client.post(f"/api/plans/{plan_id}/status", json={"status": "REVIEWED"}).status_code == 200
    assert client.post(f"/api/plans/{plan_id}/status", json={"status": "APPROVED"}).status_code == 200

    meta, _, body = _rbp_rows(client.get(f"/api/plans/{plan_id}/export/rbp/csv").text)
    assert meta["# Plan Status"] == "APPROVED"
    assert meta["# Approved By"] == "Sr. DEN Pune"
    assert body and all(r["Approver"] == "Sr. DEN Pune" for r in body)


def test_rbp_pdf_is_a_valid_pdf_with_the_rows(client):
    plan_id = client.get("/api/plans/latest").json()["plan_id"]
    _, _, body = _rbp_rows(client.get(f"/api/plans/{plan_id}/export/rbp/csv").text)

    res = client.get(f"/api/plans/{plan_id}/export/rbp/pdf")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert res.headers["content-disposition"].endswith('.pdf"')
    pdf = res.content
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    text = pdf.decode("latin-1")
    assert "IBPS Rolling Block Programme" in text
    for column in ("Section", "Date", "Block Time", "Departments", "Tasks", "Approver"):
        assert f"({column})" in text
    for row in body:
        assert f"({row['Block ID']})" in text


def test_rbp_unknown_plan_is_404(client):
    for fmt in ("csv", "pdf"):
        assert client.get(f"/api/plans/NO-SUCH-PLAN/export/rbp/{fmt}").status_code == 404


def test_rbp_is_readable_anonymously_from_the_shared_workspace():
    anon = TestClient(app)
    plan_id = anon.get("/api/plans/latest").json()["plan_id"]
    assert anon.get(f"/api/plans/{plan_id}/export/rbp/csv").status_code == 200
    assert anon.get(f"/api/plans/{plan_id}/export/rbp/pdf").status_code == 200
