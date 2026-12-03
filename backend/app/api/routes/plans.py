"""
API Router - Plan Generation, CP-SAT Optimization, and Baseline Comparisons.
"""

from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.schemas.plans import (
    PlanGenerateRequest,
    PlanResponse,
    PlanComparisonResponse,
    PlanRegistryItem,
    PlanPinRequest,
    PlanUnpinRequest,
    PlanMoveRequest,
    PlanStatusRequest,
    PlanReoptimizeRequest,
    FeasibleBlockOption,
)
from app.domain.enums import PlanHorizon
from app.domain.models import PlanAuditEntry
from app.services.plan_service import PlanService, PlanServiceError
from app.services.plan_review_service import PlanReviewService
from app.api.workspace import (
    WorkspaceChange,
    require_guest_writable_workspace,
    require_solve_workspace,
    require_writable_workspace,
)
from app.auth.guest import GUEST_OBJECTIVE_PROFILE
from app.auth.dependencies import require_planner
from app.auth.users import User

router = APIRouter(tags=["Block Planning & Optimization"])


@router.post(
    "/plans/baseline",
    response_model=PlanResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate Fragmented Baseline Schedule",
    description=(
        "Executes the uncoordinated departmental first-fit greedy scheduler simulating current manual railway "
        "practice, over the blocks inside the planning horizon (WEEKLY = 7 days, MONTHLY = 30 days from plan_start). "
        "Planners and guests (public demo mode, own workspace)."
    ),
    dependencies=[Depends(require_guest_writable_workspace)],
)
def generate_baseline_plan(
    horizon: PlanHorizon = Query(PlanHorizon.WEEKLY, description="Planning time horizon"),
    plan_start: Optional[datetime] = Query(
        None, description="Start of the horizon; default midnight of the day the earliest block starts",
    ),
):
    return PlanService.generate_baseline_plan(horizon=horizon, plan_start=plan_start)


@router.post(
    "/plans/optimize",
    response_model=PlanResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate Optimized Integrated Plan (CP-SAT)",
    description=(
        "Solves the cross-department block planning problem using Google OR-Tools CP-SAT constraint optimizer, "
        "using only the blocks inside the planning horizon (WEEKLY = 7 days, MONTHLY = 30 days from plan_start). "
        "With `rolling=true` it rolls an APPROVED plan forward: blocks starting in its first `freeze_days` days "
        "(default 2) are kept exactly as approved and the rest of the horizon is re-optimised; the result is a "
        "new DRAFT version `<plan>-ROLL-NN` that becomes the active plan. "
        "Guests (public demo mode, own workspace) may optimise too: always with the `fixed_windows` profile, "
        "a capped solve time and a per-IP / per-workspace rate limit (429 past it)."
    ),
    responses={
        404: {"description": "Rolling: source_plan_id not found"},
        409: {"description": "Rolling: the source plan is not APPROVED, or no plan is approved yet"},
        422: {"description": "Rolling: freeze_days longer than the horizon, or plan_start differs from the approved plan"},
        429: {"description": "Guest solve limit reached; see the Retry-After header"},
    },
)
def generate_optimized_plan(
    request: PlanGenerateRequest,
    change: WorkspaceChange = Depends(require_solve_workspace),
):
    if change.actor.guest:
        request = request.model_copy(update={"objective_profile": GUEST_OBJECTIVE_PROFILE})
    return _review_call(PlanService.generate_optimized_plan, request, actor=change.actor.name)


@router.get(
    "/plans/comparison",
    response_model=PlanComparisonResponse,
    summary="Compare Baseline vs IBPS Optimized Plan",
    description="Returns live side-by-side KPI metrics and calculated improvements (priority fulfillment, possession hours, clubbed blocks, track availability, time utilisation), each with its formula.",
)
def get_plan_comparison():
    return PlanService.get_plan_comparison()


@router.get(
    "/plans/latest",
    response_model=PlanResponse,
    summary="Get Latest Active Plan",
    description="Retrieves the most recently computed baseline or optimized plan.",
)
def get_latest_plan(
    plan_type: str = Query("optimized", description="'optimized' or 'baseline'"),
):
    return PlanService.get_latest_plan(plan_type=plan_type)


@router.get(
    "/plans/registry",
    response_model=list[PlanRegistryItem],
    summary="List Stored Plan Versions",
    description="Lists baseline, optimized, and contingency plan versions retained for the active corridor/division dataset.",
)
def list_plan_versions():
    from app.services.state_service import get_state

    state = get_state()
    active_id = state.optimized_plan.plan_id if state.optimized_plan else None
    return [
        PlanRegistryItem(
            plan_id=plan.plan_id,
            generated_at=plan.generated_at,
            solver_status=plan.solver_status,
            scheduled_tasks_count=len(plan.scheduled_tasks),
            unscheduled_tasks_count=len(plan.unscheduled_tasks),
            is_active=plan.plan_id == active_id,
            status=plan.status,
            approved_by=plan.approved_by,
        )
        for plan in state.list_registered_plans()
    ]


@router.get(
    "/plans/export/csv",
    summary="Export Latest Schedule as CSV",
    description="Generates and downloads an official railway block dispatch schedule in CSV format.",
)
def export_latest_schedule_csv(
    plan_type: str = Query("optimized", description="'optimized' or 'baseline'"),
):
    from fastapi import Response
    from app.services.export_service import ExportService
    from app.services.state_service import get_state

    state = get_state()
    plan = state.optimized_plan if plan_type == "optimized" else state.baseline_plan
    if not plan:
        raise HTTPException(status_code=404, detail="No plan has been generated yet.")

    csv_data = ExportService.export_schedule_csv(plan, state.get_tasks_for_plan(plan.plan_id), state.blocks)
    filename = f"ibps_schedule_{plan.plan_id.lower()}.csv"
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/plans/{plan_id}/export/csv",
    summary="Export Specific Plan by ID as CSV",
    description="Downloads official schedule CSV for a specific plan ID.",
)
def export_plan_by_id_csv(plan_id: str):
    from fastapi import Response, HTTPException
    from app.services.export_service import ExportService
    from app.services.state_service import get_state

    state = get_state()
    plan = state.get_plan_by_id(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found.")

    csv_data = ExportService.export_schedule_csv(plan, state.get_tasks_for_plan(plan_id), state.blocks)
    filename = f"ibps_schedule_{plan_id.lower()}.csv"
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _rolling_block_programme(plan_id: str, fmt: str):
    from fastapi import Response
    from app.services.export_service import ExportService
    from app.services.state_service import get_state

    state = get_state()
    plan = state.get_plan_by_id(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found.")
    tasks = state.get_tasks_for_plan(plan_id)
    filename = f"ibps_rolling_block_programme_{plan_id.lower()}.{fmt}"
    if fmt == "pdf":
        content = ExportService.export_rolling_block_programme_pdf(plan, tasks, state.blocks)
        media_type = "application/pdf"
    else:
        content = ExportService.export_rolling_block_programme_csv(plan, tasks, state.blocks)
        media_type = "text/csv"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


_RBP_DESCRIPTION = (
    "Rolling Block Programme for one plan: one row per used block and track section with section, date, "
    "block time (possession taken, IST), duration, corridor, block ID, departments, tasks and approver "
    "('Not approved (<status>)' until the plan is APPROVED)."
)


@router.get(
    "/plans/{plan_id}/export/rbp/csv",
    summary="Export Rolling Block Programme (CSV)",
    description=_RBP_DESCRIPTION,
    responses={404: {"description": "Plan not found"}},
)
def export_rolling_block_programme_csv(plan_id: str):
    return _rolling_block_programme(plan_id, "csv")


@router.get(
    "/plans/{plan_id}/export/rbp/pdf",
    summary="Export Rolling Block Programme (PDF)",
    description=_RBP_DESCRIPTION + " Landscape A4.",
    responses={404: {"description": "Plan not found"}},
)
def export_rolling_block_programme_pdf(plan_id: str):
    return _rolling_block_programme(plan_id, "pdf")


@router.get(
    "/plans/export/json",
    summary="Export Latest Plan as JSON",
)
def export_latest_plan_json(
    plan_type: str = Query("optimized", description="'optimized' or 'baseline'"),
):
    from fastapi import Response
    from app.services.export_service import ExportService
    from app.services.state_service import get_state

    state = get_state()
    plan = state.optimized_plan if plan_type == "optimized" else state.baseline_plan
    if not plan:
        raise HTTPException(status_code=404, detail="No plan has been generated yet.")
    json_data = ExportService.export_plan_json(plan, state.get_tasks_for_plan(plan.plan_id), state.blocks)
    return Response(
        content=json_data,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="ibps_plan_{plan.plan_id.lower()}.json"'},
    )


@router.get(
    "/plans/{plan_id}/export/json",
    summary="Export Specific Plan by ID as JSON",
)
def export_plan_by_id_json(plan_id: str):
    from fastapi import Response
    from app.services.export_service import ExportService
    from app.services.state_service import get_state

    state = get_state()
    plan = state.get_plan_by_id(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found.")
    json_data = ExportService.export_plan_json(plan, state.get_tasks_for_plan(plan_id), state.blocks)
    return Response(
        content=json_data,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="ibps_plan_{plan_id.lower()}.json"'},
    )


# ---------------------------------------------------------------------------
# Planner review & approval workflow (DRAFT -> REVIEWED -> APPROVED / REJECTED)
# ---------------------------------------------------------------------------

def _review_call(fn, *args, **kwargs):
    """Run a plan action and turn PlanServiceError (incl. PlanReviewError) into an HTTP error with reasons."""
    try:
        return fn(*args, **kwargs)
    except PlanServiceError as exc:
        detail = {"message": exc.message, "reasons": exc.reasons} if exc.reasons else exc.message
        raise HTTPException(status_code=exc.status_code, detail=detail)


_REVIEW_ERRORS = {
    404: {"description": "Plan, task or block not found"},
    409: {"description": "Plan status does not allow this action (only DRAFT plans can be edited; APPROVED is final)"},
    422: {"description": "Rejected; `error.reasons` lists every failed check"},
}


@router.get(
    "/plans/{plan_id}/review",
    response_model=PlanResponse,
    summary="Get Plan with Review Status",
    description="Returns one stored plan version with its review status, approver, pins and audit log.",
    responses={404: _REVIEW_ERRORS[404]},
)
def get_plan_review(plan_id: str):
    return _review_call(PlanReviewService.get_plan, plan_id)


@router.get(
    "/plans/{plan_id}/audit",
    response_model=list[PlanAuditEntry],
    summary="Plan Audit Log",
    description="Planner actions on the plan, oldest first: who, what, when, before and after.",
    responses={404: _REVIEW_ERRORS[404]},
)
def get_plan_audit_log(plan_id: str):
    return _review_call(PlanReviewService.audit_log, plan_id)


@router.get(
    "/plans/{plan_id}/tasks/{task_id}/feasible-blocks",
    response_model=list[FeasibleBlockOption],
    summary="Blocks a Task Could Move To",
    description=(
        "Every block with `feasible` and the reasons a move of the task there would be rejected "
        "(candidate-model checks plus slot/crew capacity, incompatibility and precedence in this plan)."
    ),
    responses={404: _REVIEW_ERRORS[404]},
)
def get_feasible_blocks(plan_id: str, task_id: str):
    return _review_call(PlanReviewService.feasible_blocks, plan_id, task_id)


@router.post(
    "/plans/{plan_id}/pin",
    response_model=PlanResponse,
    summary="Pin a Task to a Block",
    description=(
        "Pins the task to `block_id` (default: its current block). Pinning to a different block moves "
        "the task there and runs the same checks as /move. Pins are hard constraints on /reoptimize. DRAFT plans only."
    ),
    responses=_REVIEW_ERRORS,
    dependencies=[Depends(require_writable_workspace)],
)
def pin_task(plan_id: str, request: PlanPinRequest, user: User = Depends(require_planner)):
    return _review_call(
        PlanReviewService.pin, plan_id, request.task_id, request.block_id, user.name, request.note
    )


@router.post(
    "/plans/{plan_id}/unpin",
    response_model=PlanResponse,
    summary="Unpin a Task",
    description="Removes the task's pin; the task stays in its block. DRAFT plans only.",
    responses=_REVIEW_ERRORS,
    dependencies=[Depends(require_writable_workspace)],
)
def unpin_task(plan_id: str, request: PlanUnpinRequest, user: User = Depends(require_planner)):
    return _review_call(PlanReviewService.unpin, plan_id, request.task_id, user.name, request.note)


@router.post(
    "/plans/{plan_id}/move",
    response_model=PlanResponse,
    summary="Move a Task to Another Block",
    description=(
        "Moves the task to `new_block_id` if the block passes the candidate-model feasibility checks and the "
        "plan's slot/crew capacity, incompatibility and precedence checks; otherwise 422 with the reasons. "
        "Metrics are recomputed. Pinned tasks must be unpinned first. DRAFT plans only."
    ),
    responses=_REVIEW_ERRORS,
    dependencies=[Depends(require_writable_workspace)],
)
def move_task(plan_id: str, request: PlanMoveRequest, user: User = Depends(require_planner)):
    return _review_call(
        PlanReviewService.move, plan_id, request.task_id, request.new_block_id, user.name, request.note
    )


@router.post(
    "/plans/{plan_id}/status",
    response_model=PlanResponse,
    summary="Change Plan Review Status",
    description=(
        "Allowed: DRAFT -> REVIEWED | REJECTED; REVIEWED -> APPROVED | REJECTED | DRAFT; REJECTED -> DRAFT. "
        "APPROVED is final and read-only. Approving records `approved_by` (the logged-in planner) and `approved_at`."
    ),
    responses={404: _REVIEW_ERRORS[404], 409: _REVIEW_ERRORS[409]},
    dependencies=[Depends(require_writable_workspace)],
)
def change_plan_status(plan_id: str, request: PlanStatusRequest, user: User = Depends(require_planner)):
    return _review_call(PlanReviewService.set_status, plan_id, request.status, user.name, request.note)


@router.post(
    "/plans/{plan_id}/reoptimize",
    response_model=PlanResponse,
    summary="Re-optimise with Pins as Hard Constraints",
    description=(
        "Solves the plan's task set again with CP-SAT, with every pinned task fixed to its pinned block "
        "(hard constraint, not the soft what-if bonus). The result is stored as a new DRAFT plan version "
        "`<plan>-REOPT-NN` that keeps the pins and becomes the active plan. Not allowed on APPROVED plans."
    ),
    responses=_REVIEW_ERRORS,
    dependencies=[Depends(require_writable_workspace)],
)
def reoptimize_plan(
    plan_id: str, request: PlanReoptimizeRequest | None = None, user: User = Depends(require_planner)
):
    request = request or PlanReoptimizeRequest()
    return _review_call(PlanReviewService.reoptimize, plan_id, user.name, request.note)
