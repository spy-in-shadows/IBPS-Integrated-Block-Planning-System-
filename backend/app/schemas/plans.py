"""
Pydantic Schemas - Plan Generation, Optimization Runs, and Comparisons.
"""

from typing import List, Dict, Literal, Optional, Any
from pydantic import BaseModel, Field

from app.core.clock import ISTDatetime

from app.config import MAX_WORK_SLACK_PCT
from app.domain.enums import Line, PlanHorizon, PlanStatus, SolverStatus
from app.domain.models import ChosenBlockWindow, ScheduledTask, PlanMetrics, PlanAuditEntry
from app.schemas.common import MetricDetail


class PlanGenerateRequest(BaseModel):
    """Payload to trigger an optimization or baseline planning run."""
    horizon: PlanHorizon = Field(default=PlanHorizon.WEEKLY, description="Planning time horizon")
    objective_profile: str = Field(
        default="balanced",
        description=(
            "Objective weighting profile: 'balanced', 'high_safety', 'high_traffic_penalty', 'fixed_windows', "
            "'pure_csp'. 'balanced', 'high_safety' and 'high_traffic_penalty' use flexible block timing: the "
            "solver chooses when each used block starts and how long it is (15-min grid, at least 1 h, inside a "
            "gap with no priority-1 train). 'fixed_windows' (balanced weights) and 'pure_csp' possess every used "
            "block for its whole window. All profiles except 'pure_csp' run a second CP-SAT pass that minimises "
            "possession (block) hours while keeping the first-pass objective within work_slack_pct of its value."
        ),
    )
    plan_start: Optional[ISTDatetime] = Field(
        default=None,
        description=(
            "Start of the planning horizon. Default: midnight of the day the earliest block starts. The plan only "
            "uses blocks that lie wholly inside [plan_start, plan_start + 7 days) for WEEKLY or + 30 days for "
            "MONTHLY, and only tasks whose earliest_start is before the horizon end. Not allowed with rolling=true "
            "(a rolling re-plan keeps the approved plan's start)."
        ),
    )
    rolling: bool = Field(
        default=False,
        description=(
            "Rolling re-plan of an APPROVED plan: blocks starting in the first `freeze_days` days of its horizon "
            "are frozen (same tasks, task times and possession as the approved plan; unused ones stay unused) and "
            "the rest of the horizon is re-optimised. Stored as a new DRAFT version '<plan>-ROLL-NN'."
        ),
    )
    freeze_days: int = Field(
        default=2, ge=0, le=30,
        description="Rolling re-plans: number of days from the plan start that are frozen (must not exceed the horizon)",
    )
    source_plan_id: Optional[str] = Field(
        default=None,
        description="Rolling re-plans: approved plan to roll. Default: the most recently approved plan",
    )
    work_slack_pct: float = Field(
        default=0.0, ge=0.0, le=MAX_WORK_SLACK_PCT,
        description=(
            "Work the planner may give up to save track time, in percent (0 to 10, default 0): the possession-hour "
            "pass may lower the first-pass objective by at most this share to free whole blocks "
            "(objective_retention_ratio = 1 - work_slack_pct / 100). Recorded on the plan and in its audit log. "
            "Ignored by 'pure_csp', which has no objective, and by work_floor='best_baseline'."
        ),
    )
    work_floor: Literal["none", "best_baseline"] = Field(
        default="none",
        description=(
            "'none' (default) or 'best_baseline' (same-work mode, \"Match greedy's work, use least track\"): the "
            "three greedy baselines run first and the plan must do at least the best baseline's work: as many "
            "critical tasks, at least as much priority-weighted work (the objective's integer priority units) and "
            "every critical task all three baselines schedule. The possession pass then minimises block-hours under "
            "those floors with no floor on the first-pass objective, so work_slack_pct is ignored (recorded as 0). "
            "Not allowed with 'pure_csp'. Guests may use it (same solve limits). Re-optimising the plan keeps it."
        ),
    )


class PlanResponse(BaseModel):
    """Plan generation output payload."""
    plan_id: str
    plan_type: str = Field(..., description="'baseline' or 'optimized'")
    horizon: PlanHorizon
    generated_at: ISTDatetime
    solver_status: SolverStatus
    objective_value: Optional[float] = None
    blocks_used: List[str]
    scheduled_tasks_count: int
    unscheduled_tasks_count: int
    scheduled_tasks: List[ScheduledTask]
    unscheduled_tasks: List[str]
    metrics: PlanMetrics
    block_timing: str = Field(
        default="fixed",
        description="'flexible' = the optimiser chose each used block's start and length (see block_windows); "
        "'fixed' = every used block is possessed for its whole window",
    )
    block_windows: Dict[str, ChosenBlockWindow] = Field(
        default_factory=dict,
        description="block_id -> chosen possession (start_time, end_time) for flexible plans",
    )
    work_slack_pct: float = Field(
        default=0.0, description="Work slack (%) the plan was optimised with; 0 = gave up no work to save track time",
    )
    work_floor: str = Field(
        default="none",
        description="'best_baseline' = same-work plan (at least the best greedy baseline's work, fewest block-hours); "
        "the floors and the best baseline's block-hours are in objective_breakdown (work_floor_*, "
        "best_baseline_block_hours)",
    )
    objective_breakdown: Optional[Dict[str, float]] = None
    warnings: List[str] = Field(default_factory=list)
    wall_time_seconds: Optional[float] = Field(
        default=None,
        description=(
            "End-to-end optimizer time in seconds (model build + all CP-SAT passes + solution extraction). "
            "None for the baseline plan."
        ),
    )
    model_build_seconds: Optional[float] = Field(
        default=None, description="Time spent building the CP-SAT model before the first solve, in seconds",
    )
    optimality_gap_pct: Optional[float] = Field(
        default=None,
        description=(
            "Relative gap between the best weighted objective (first pass) and CP-SAT's proven bound, in percent. "
            "0 means proven optimal. None for the baseline plan, the 'pure_csp' profile, or when no solution was found."
        ),
    )
    status: PlanStatus = Field(default=PlanStatus.DRAFT, description="Review status: DRAFT, REVIEWED, APPROVED or REJECTED")
    approved_by: Optional[str] = None
    approved_at: Optional[ISTDatetime] = None
    status_note: Optional[str] = Field(default=None, description="Note given with the latest status change")
    pinned_assignments: Dict[str, str] = Field(default_factory=dict, description="task_id -> pinned block_id")
    audit_log: List[PlanAuditEntry] = Field(default_factory=list, description="Planner actions, oldest first")
    plan_start: Optional[ISTDatetime] = Field(default=None, description="Start of the planning horizon")
    horizon_end: Optional[ISTDatetime] = Field(default=None, description="End of the planning horizon (exclusive)")
    rolled_from_plan_id: Optional[str] = Field(default=None, description="Approved plan a rolling re-plan was made from")
    frozen_until: Optional[ISTDatetime] = Field(
        default=None, description="Rolling re-plans: blocks starting before this time are frozen",
    )
    frozen_block_ids: List[str] = Field(default_factory=list, description="Rolling re-plans: frozen blocks")


class PlanRegistryItem(BaseModel):
    """Compact plan-version entry used by the operator registry view."""
    plan_id: str
    generated_at: ISTDatetime
    solver_status: SolverStatus
    scheduled_tasks_count: int
    unscheduled_tasks_count: int
    is_active: bool = False
    status: PlanStatus = PlanStatus.DRAFT
    approved_by: Optional[str] = None


_ACTOR_FIELD = Field(
    default="planner",
    min_length=1,
    max_length=80,
    deprecated=True,
    description=(
        "Ignored: the logged-in planner's name is recorded in the audit log and as approved_by. "
        "Kept so older clients that still send it are not rejected."
    ),
)
_NOTE_FIELD = Field(default=None, max_length=1000, description="Optional note recorded in the audit log")


class PlanPinRequest(BaseModel):
    """Pin a task to a block. Without block_id the task is pinned to its current block."""
    task_id: str
    block_id: Optional[str] = Field(default=None, description="Block to pin to; defaults to the task's current block")
    actor: str = _ACTOR_FIELD
    note: Optional[str] = _NOTE_FIELD


class PlanUnpinRequest(BaseModel):
    task_id: str
    actor: str = _ACTOR_FIELD
    note: Optional[str] = _NOTE_FIELD


class PlanMoveRequest(BaseModel):
    """Move a task to another block; rejected with reasons if the block fails any check."""
    task_id: str
    new_block_id: str
    actor: str = _ACTOR_FIELD
    note: Optional[str] = _NOTE_FIELD


class PlanStatusRequest(BaseModel):
    status: PlanStatus
    actor: str = _ACTOR_FIELD
    note: Optional[str] = _NOTE_FIELD


class PlanReoptimizeRequest(BaseModel):
    actor: str = _ACTOR_FIELD
    note: Optional[str] = _NOTE_FIELD


class FeasibleBlockOption(BaseModel):
    """One block and whether the task could be moved there in this plan."""
    block_id: str
    corridor_id: str
    line: Line = Line.BOTH
    start_time: ISTDatetime
    end_time: ISTDatetime
    feasible: bool
    is_current: bool = False
    reasons: List[str] = Field(default_factory=list, description="Why the move would be rejected (empty when feasible)")


class BaselineSummary(BaseModel):
    """Headline numbers of one greedy baseline strategy run on the same horizon."""
    strategy: str = Field(..., description="'siloed', 'priority_first' or 'round_robin'")
    label: str
    scheduled_tasks_count: int
    blocks_used_count: int
    total_block_hours: float
    metrics: PlanMetrics


class PlanComparisonResponse(BaseModel):
    """IBPS optimized plan compared, per KPI, with the strongest of the greedy baselines."""
    baseline_plan_id: str = Field(..., description="The stored (siloed) baseline plan")
    optimized_plan_id: str
    baseline_metrics: PlanMetrics = Field(
        ...,
        description="Metrics of the stored (siloed) baseline plan, with trimmed possessions when baseline_possessions is 'trimmed'",
    )
    baseline_possessions: Literal["whole_window", "trimmed"] = Field(
        default="whole_window",
        description="'whole_window': every baseline block is possessed for its whole window (fixed-window plans); "
        "'trimmed': the optimized plan has flexible block timing, so each baseline block is possessed only from its "
        "first task start to its last task end (15-minute grid, at least 1 h, inside a traffic gap)",
    )
    optimized_metrics: PlanMetrics
    comparisons: List[MetricDetail] = Field(
        ...,
        description="One row per KPI; baseline_value is the strongest baseline on that KPI (named in baseline_name)",
    )
    baselines: List[BaselineSummary] = Field(
        default_factory=list, description="Every baseline strategy compared, in tie-break order"
    )
    possession_hours_saved: float = Field(
        ...,
        description="Fewest block hours of any baseline (trimmed when baseline_possessions is 'trimmed') minus "
        "optimized total block hours (positive = IBPS uses fewer possession hours)",
    )
    human_in_the_loop_positioning: str = (
        "IBPS provides AI-assisted decision support for maintenance block planning. "
        "Final approval and override remain with authorized railway personnel."
    )
