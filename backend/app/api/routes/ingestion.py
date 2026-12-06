"""
API Router - Data Ingestion, Cleaning & Template Downloads.

The ingest routes are plain ``def`` on purpose: they parse CSVs and run the CP-SAT
solve, which takes seconds on a large dataset. FastAPI runs sync routes in its
threadpool, so the event loop keeps answering other requests (``/api/health``,
dashboard reads) while a solve is running.
"""

import csv
import io
from typing import BinaryIO, Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Response, status
from pydantic import BaseModel, ValidationError

from app.domain.models import ResourcePools

from app.services.data_ingestion_service import DataIngestionService
from app.services.state_service import get_state
from app.api.workspace import require_guest_writable_workspace, require_writable_workspace

router = APIRouter(tags=["Data Ingestion"])
ingestion_service = DataIngestionService()

# Per-file upload limits (each of tasks / blocks / trains is checked on its own).
MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_ROWS = 5_000


class IngestCsvPayload(BaseModel):
    tasks_csv: str
    blocks_csv: Optional[str] = None
    trains_csv: Optional[str] = None
    # Crew pools and named machines (P28). Each one left out keeps the current list.
    crew_pools_csv: Optional[str] = None
    machines_csv: Optional[str] = None


def _too_large(label: str, reason: str) -> HTTPException:
    return HTTPException(
        status_code=413,  # Content Too Large (named constant differs across Starlette versions)
        detail=(
            f"{label} CSV is too large: {reason}. Limits are 2 MB and "
            f"{MAX_UPLOAD_ROWS:,} data rows per file; split the file and upload it in parts."
        ),
    )


def _check_csv_limits(label: str, text: Optional[str]) -> None:
    """Raise 413 if one CSV is over 2 MB or has more than 5,000 data rows."""
    if not text:
        return
    size = len(text.encode("utf-8"))
    if size > MAX_UPLOAD_BYTES:
        raise _too_large(label, f"{size / (1024 * 1024):.1f} MB")
    # Count records the same way the parser sees them (quoted newlines stay in one
    # row, blank lines are skipped); the first record is the header.
    records = sum(1 for row in csv.reader(io.StringIO(text)) if row)
    data_rows = max(records - 1, 0)
    if data_rows > MAX_UPLOAD_ROWS:
        raise _too_large(label, f"{data_rows:,} data rows")


def _read_upload(label: str, upload: Optional[UploadFile]) -> Optional[str]:
    """Read an uploaded file synchronously, stopping just past the 2 MB limit."""
    if upload is None:
        return None
    fh: BinaryIO = upload.file
    raw = fh.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise _too_large(label, "more than 2 MB")
    return raw.decode("utf-8", errors="replace")


def _parse_resources(payload: IngestCsvPayload, current: Optional[ResourcePools]):
    """(resources, crew pool report, machine report). An uploaded list replaces the
    current one; a list left out is kept. 422 if the lists contradict each other."""
    pools = machines = None
    pool_report = machine_report = None
    if payload.crew_pools_csv and payload.crew_pools_csv.strip():
        pools, pool_report = ingestion_service.clean_and_parse_crew_pools(payload.crew_pools_csv)
    if payload.machines_csv and payload.machines_csv.strip():
        machines, machine_report = ingestion_service.clean_and_parse_machines(payload.machines_csv)
    if pools is None and machines is None:
        return current, None, None
    try:
        resources = ResourcePools(
            crew_pools=pools if pools is not None else (current.crew_pools if current else []),
            machines=machines if machines is not None else (current.machines if current else []),
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,  # Unprocessable (named constant differs across Starlette versions)
            detail="Invalid crew pools or machines: " + "; ".join(e["msg"] for e in exc.errors()),
        )
    return resources, pool_report, machine_report


@router.post(
    "/ingest/csv",
    summary="Ingest CSV Data (Tasks, Blocks, Trains, Crew Pools, Machines)",
    description=(
        "Parses, sanitizes, and cleans CSV data from railway officials. Triggers priority recalculation "
        "and initial baseline/optimized planning. Each CSV may be at most 2 MB and 5,000 data rows; "
        "larger input gets 413. Crew pools and machines are optional (each left out keeps the current "
        "list); every machine a task lists in its Machines column must be in the machine list, "
        "otherwise the upload fails with 422 naming the task and the unknown machine."
    ),
    dependencies=[Depends(require_writable_workspace)],
)
def ingest_csv_payload(payload: IngestCsvPayload):
    _check_csv_limits("Tasks", payload.tasks_csv)
    _check_csv_limits("Blocks", payload.blocks_csv)
    _check_csv_limits("Trains", payload.trains_csv)
    _check_csv_limits("Crew pools", payload.crew_pools_csv)
    _check_csv_limits("Machines", payload.machines_csv)

    state = get_state()

    # 1. Parse and clean tasks
    tasks, task_report = ingestion_service.clean_and_parse_tasks(payload.tasks_csv)
    if not tasks:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to ingest tasks: {task_report.rejected_rows[0]['reason'] if task_report.rejected_rows else 'No valid task rows found.'}"
        )

    # 2. Parse blocks if provided, else keep existing corridor blocks
    blocks = None
    block_report = None
    if payload.blocks_csv and payload.blocks_csv.strip():
        blocks, block_report = ingestion_service.clean_and_parse_blocks(payload.blocks_csv)

    # 3. Parse trains if provided, else keep existing timetable
    trains = None
    train_report = None
    if payload.trains_csv and payload.trains_csv.strip():
        trains, train_report = ingestion_service.clean_and_parse_trains(payload.trains_csv)

    # 4. Crew pools and machines (P28): uploaded lists replace the current ones.
    resources, pool_report, machine_report = _parse_resources(payload, state.resources)
    machine_errors = ingestion_service.task_machine_errors(tasks, resources)
    if machine_errors:
        raise HTTPException(
            status_code=422,  # Unprocessable (named constant differs across Starlette versions)
            detail="Unknown machine names in the tasks CSV: " + "; ".join(machine_errors[:20])
            + (f"; and {len(machine_errors) - 20} more" if len(machine_errors) > 20 else ""),
        )

    reports = [r for r in (task_report, block_report, train_report, pool_report, machine_report) if r]
    # Combine audit reports
    combined_report = {
        "tasks": task_report.to_dict(),
        "blocks": block_report.to_dict() if block_report else None,
        "trains": train_report.to_dict() if train_report else None,
        "crew_pools": pool_report.to_dict() if pool_report else None,
        "machines": machine_report.to_dict() if machine_report else None,
        "summary": {
            "total_tasks_ingested": len(tasks),
            "total_blocks_available": len(blocks) if blocks else len(state.blocks),
            "total_trains_scheduled": len(trains) if trains else len(state.trains),
            "total_crew_pools": len(resources.crew_pools) if resources else 0,
            "total_machines": len(resources.machines) if resources else 0,
            "corrections_count": sum(r.auto_corrected_count for r in reports),
            "warnings_count": sum(r.warnings_count for r in reports),
            "rejected_count": sum(r.rejected_count for r in reports),
        }
    }

    # Update state and pre-compute plans
    state.set_user_dataset(
        tasks=tasks,
        blocks=blocks,
        trains=trains,
        report=combined_report,
        resources=resources,
    )

    return {
        "status": "success",
        "message": f"Successfully ingested {len(tasks)} tasks and refreshed block planning state.",
        "report": combined_report,
        "baseline_plan_id": state.baseline_plan.plan_id if state.baseline_plan else None,
        "optimized_plan_id": state.optimized_plan.plan_id if state.optimized_plan else None,
    }


@router.post(
    "/ingest/upload-files",
    summary="Ingest CSV Files via Multipart Upload",
    description=(
        "Upload raw .csv files for tasks, block windows, and train timetables. "
        "Each file may be at most 2 MB and 5,000 data rows; larger files get 413."
    ),
    dependencies=[Depends(require_writable_workspace)],
)
def ingest_csv_files(
    tasks_file: UploadFile = File(...),
    blocks_file: Optional[UploadFile] = File(None),
    trains_file: Optional[UploadFile] = File(None),
    crew_pools_file: Optional[UploadFile] = File(None),
    machines_file: Optional[UploadFile] = File(None),
):
    payload = IngestCsvPayload(
        tasks_csv=_read_upload("Tasks", tasks_file) or "",
        blocks_csv=_read_upload("Blocks", blocks_file),
        trains_csv=_read_upload("Trains", trains_file),
        crew_pools_csv=_read_upload("Crew pools", crew_pools_file),
        machines_csv=_read_upload("Machines", machines_file),
    )
    return ingest_csv_payload(payload)


@router.get(
    "/ingest/templates/{entity_type}",
    summary="Download Official CSV Template",
    description="Provides downloadable sample CSV templates with correct headers and representative Indian Railways data.",
)
def download_csv_template(entity_type: str):
    entity = entity_type.lower().strip()
    if entity not in ("tasks", "blocks", "trains", "crew_pools", "machines"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid entity type. Choose 'tasks', 'blocks', 'trains', 'crew_pools' or 'machines'."
        )
    csv_text = ingestion_service.get_sample_csv_template(entity)
    filename = f"ibps_{entity}_template.csv"

    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/ingest/cleaning-report",
    summary="Get Latest Data Cleaning & Audit Report",
    description="Returns detailed audit logs of format corrections, warnings, and rejected rows for the active dataset.",
)
def get_cleaning_report():
    state = get_state()
    if not state.latest_cleaning_report:
        return {
            "status": "ready",
            "message": "No custom CSV uploaded yet. Active dataset is default demo fixture.",
            "report": None,
        }
    return {
        "status": "ready",
        "report": state.latest_cleaning_report,
    }


@router.post(
    "/ingest/reset-demo",
    summary="Reset to Deterministic Demo Fixture",
    description="Restores the one-week, 29-task Central Railway demo fixture. Planners and guests (public demo mode, own workspace).",
    dependencies=[Depends(require_guest_writable_workspace)],
)
def reset_to_demo():
    state = get_state()
    state.load_dataset("demo_fixture")  # also clears the cleaning report, under the state lock
    return {
        "status": "success",
        "message": "Reset active state to standard demo fixture (29 tasks, Central Railway CSTM-KYN-PUN).",
        "baseline_plan_id": state.baseline_plan.plan_id if state.baseline_plan else None,
        "optimized_plan_id": state.optimized_plan.plan_id if state.optimized_plan else None,
    }
