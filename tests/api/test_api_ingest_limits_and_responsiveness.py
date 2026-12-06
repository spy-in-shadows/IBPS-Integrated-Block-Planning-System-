"""
Task P06: heavy ingest work must not block the event loop, and uploads are capped.

- /api/health answers within 1 s while a full-dataset ingest (CSV parse + baseline +
  CP-SAT solve) is running in the same app.
- Each CSV is limited to 2 MB and 5,000 data rows; anything larger gets 413.
"""

import csv
import io
import threading
import time
import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.routes.ingestion import MAX_UPLOAD_BYTES, MAX_UPLOAD_ROWS, _check_csv_limits
from app.data.generator import generate_full_synthetic_dataset, generate_full_synthetic_resources
from app.main import app
from app.services.state_service import WORKSPACE_HEADER, workspace_registry

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial

TASK_HEADER = (
    "task_id,department,asset_id,asset_type,corridor_id,location,defect_type,severity,"
    "criticality,safety_risk,overdue_days,estimated_duration_min,crew_required\n"
)
TASK_ROW = "T-{i},ENGINEERING,AST-{i},RAIL_TRACK,CSTM-KYN,KM 10/2,RAIL_CRACK,MAJOR,6,5,1,60,4\n"


def _ws() -> str:
    return f"p06-{uuid.uuid4().hex[:12]}"


def _models_to_csv(items, exclude=()) -> str:
    """Serialise pydantic models to a CSV the ingestion parser reads back."""
    rows = [item.model_dump(mode="json", exclude=set(exclude)) for item in items]
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ";".join(map(str, v)) if isinstance(v, list) else ("" if v is None else v) for k, v in row.items()})
    return out.getvalue()


@pytest.fixture(scope="module")
def full_dataset_payload():
    tasks, blocks, trains, _ = generate_full_synthetic_dataset(seed=42)
    resources = generate_full_synthetic_resources()
    return {
        "tasks_csv": _models_to_csv(tasks, exclude=("priority_score", "risk_score", "priority_band", "score_breakdown")),
        "blocks_csv": _models_to_csv(blocks),
        "trains_csv": _models_to_csv(trains),
        # P28: the dataset's tasks name its machines, so its pools and machines are uploaded too.
        "crew_pools_csv": _models_to_csv(resources.crew_pools),
        "machines_csv": _models_to_csv(resources.machines),
    }


# slow: the ingest solves the full dataset (both CP-SAT passes run to their limits, about 60 s).
@pytest.mark.slow
def test_health_answers_within_1s_while_full_dataset_ingest_runs(full_dataset_payload):
    ws = _ws()
    state = workspace_registry.get(ws)  # the instance the ingest request will use
    solve_started = threading.Event()
    original = state.set_user_dataset

    def tracked_set_user_dataset(*args, **kwargs):
        solve_started.set()
        return original(*args, **kwargs)

    state.set_user_dataset = tracked_set_user_dataset  # instance attribute, this workspace only

    # One TestClient context = one event loop shared by every request, like a real server.
    with TestClient(app, headers={WORKSPACE_HEADER: ws}) as client:
        result = {}

        def run_ingest():
            started = time.perf_counter()
            result["response"] = client.post("/api/ingest/csv", json=full_dataset_payload)
            result["seconds"] = time.perf_counter() - started

        ingest = threading.Thread(target=run_ingest)
        ingest.start()
        assert solve_started.wait(timeout=60), "ingest never reached the solve"

        started = time.perf_counter()
        health = client.get("/api/health")
        health_seconds = time.perf_counter() - started
        ingest_still_running = ingest.is_alive()

        ingest.join(timeout=300)

    assert health.status_code == 200
    assert health_seconds < 1.0, f"/api/health took {health_seconds:.2f}s during an ingest"
    assert ingest_still_running, "ingest finished before /api/health was called; the check proved nothing"
    res = result["response"]
    assert res.status_code == 200, res.text
    assert res.json()["report"]["summary"]["total_tasks_ingested"] == 200
    assert res.json()["optimized_plan_id"]


def _client() -> TestClient:
    return TestClient(app, headers={WORKSPACE_HEADER: _ws()})


def test_oversized_multipart_upload_returns_413():
    big = TASK_HEADER + "x" * (MAX_UPLOAD_BYTES + 10)
    res = _client().post("/api/ingest/upload-files", files={"tasks_file": ("big.csv", big, "text/csv")})
    assert res.status_code == 413
    msg = res.json()["error"]["message"]
    assert "Tasks CSV is too large" in msg and "2 MB" in msg


def test_oversized_optional_file_returns_413():
    big = "block_id\n" + "x" * (MAX_UPLOAD_BYTES + 10)
    res = _client().post(
        "/api/ingest/upload-files",
        files={
            "tasks_file": ("t.csv", TASK_HEADER + TASK_ROW.format(i=1), "text/csv"),
            "blocks_file": ("b.csv", big, "text/csv"),
        },
    )
    assert res.status_code == 413
    assert "Blocks CSV is too large" in res.json()["error"]["message"]


def test_oversized_json_payload_returns_413():
    res = _client().post("/api/ingest/csv", json={"tasks_csv": TASK_HEADER + "x" * (MAX_UPLOAD_BYTES + 10)})
    assert res.status_code == 413
    assert "2 MB" in res.json()["error"]["message"]


def test_too_many_rows_returns_413():
    rows = "".join(TASK_ROW.format(i=i) for i in range(MAX_UPLOAD_ROWS + 1))
    csv_text = TASK_HEADER + rows
    assert len(csv_text.encode()) <= MAX_UPLOAD_BYTES  # rejected for rows, not size
    res = _client().post("/api/ingest/upload-files", files={"tasks_file": ("rows.csv", csv_text, "text/csv")})
    assert res.status_code == 413
    msg = res.json()["error"]["message"]
    assert "5,001 data rows" in msg and "5,000" in msg


def test_csv_at_the_limits_passes_the_check():
    # Checked directly: actually ingesting 5,000 tasks would run a long solve.
    rows = "".join(TASK_ROW.format(i=i) for i in range(MAX_UPLOAD_ROWS))
    _check_csv_limits("Tasks", TASK_HEADER + rows + "\n\n")  # blank lines are not rows
    _check_csv_limits("Tasks", '"quoted\nnewline"\n' * 2)  # one header + one record
    _check_csv_limits("Blocks", None)
    with pytest.raises(HTTPException) as exc:
        _check_csv_limits("Tasks", TASK_HEADER + rows + TASK_ROW.format(i=-1))
    assert exc.value.status_code == 413


def test_small_multipart_upload_still_works():
    client = _client()
    res = client.post(
        "/api/ingest/upload-files",
        files={"tasks_file": ("t.csv", TASK_HEADER + TASK_ROW.format(i=1) + TASK_ROW.format(i=2), "text/csv")},
    )
    assert res.status_code == 200, res.text
    assert res.json()["report"]["summary"]["total_tasks_ingested"] == 2
    assert client.get("/api/dashboard").json()["tasks"]["total"] == 2
