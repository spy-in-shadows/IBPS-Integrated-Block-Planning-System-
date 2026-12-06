"""
IBPS Domain Models
Core Pydantic data structures for tasks, train movements, block windows, candidates, plans, metrics, and what-if replan diffs.
"""

from typing import Optional, Dict, List, Any, Set
from pydantic import BaseModel, Field, model_validator

from app.core.clock import ISTDatetime

from app.domain.enums import (
    Department,
    Severity,
    PriorityBand,
    TaskStatus,
    TrainType,
    Direction,
    Line,
    TrafficDensity,
    SolverStatus,
    PlanHorizon,
    PlanStatus,
)


class MaintenanceTask(BaseModel):
    """Represents a maintenance request raised by Engineering, S&T, or TRD."""
    task_id: str
    department: Department
    asset_id: str
    asset_type: str
    corridor_id: str
    location: str
    section_id: Optional[str] = Field(
        default=None,
        description="Track section of the corridor where the work is (e.g. 'KYN-PUN:KM100-110'). "
        "Only tasks in the same section of a block count as clubbed. None = unknown location",
    )
    line: Optional[Line] = Field(
        default=None,
        description="Line the work is on: UP, DN or BOTH (needs both lines blocked, e.g. a power block where the "
        "section's OHE is common). Only a block on this line or on BOTH can serve the task. None = not known "
        "(any block; corridor-level data)",
    )
    defect_type: str
    severity: Severity
    criticality: float = Field(..., ge=0.0, le=100.0, description="Asset criticality 0-100")
    safety_risk: float = Field(..., ge=0.0, le=100.0, description="Safety hazard rating 0-100")
    overdue_days: int = Field(default=0, ge=0)
    estimated_duration_min: int = Field(..., gt=0)
    crew_required: int = Field(default=1, ge=1)
    resource_requirements: List[str] = Field(
        default_factory=list,
        description="Ids of the named machines (ResourcePools.machines) the task needs for its whole working time",
    )
    precedence: List[str] = Field(default_factory=list, description="Task IDs that must complete before this task")
    incompatible_tasks: List[str] = Field(default_factory=list, description="Task IDs that cannot share the same block window due to physical/safety/equipment conflicts")
    earliest_start: ISTDatetime
    deadline: ISTDatetime
    status: TaskStatus = TaskStatus.PENDING
    traffic_criticality: float = Field(default=50.0, ge=0.0, le=100.0)
    
    # Priority Engine Computed Attributes
    priority_score: Optional[float] = None
    risk_score: Optional[float] = None
    priority_band: Optional[PriorityBand] = None
    score_breakdown: Optional[Dict[str, float]] = None


def is_critical(task: "MaintenanceTask") -> bool:
    """The one definition of a critical task: CRITICAL priority band or CRITICAL severity.

    Used by every count of critical tasks (KPIs, deferred risk, dashboard, optimiser).
    """
    return task.priority_band == PriorityBand.CRITICAL or task.severity == Severity.CRITICAL


class TrainMovement(BaseModel):
    """Scheduled train operating on a corridor."""
    train_id: str
    corridor_id: str
    train_type: TrainType
    direction: Direction
    start_time: ISTDatetime
    end_time: ISTDatetime
    operational_priority: int = Field(..., ge=1, le=5, description="1 is highest priority e.g. Vande Bharat")
    disruption_penalty: float = Field(..., ge=0.0)


class GoodsForecast(BaseModel):
    """Forecasted freight traffic on a corridor."""
    corridor_id: str
    time_window: str
    start_time: ISTDatetime
    end_time: ISTDatetime
    expected_goods_trains: int = Field(default=1, ge=0)
    probability: float = Field(default=1.0, ge=0.0, le=1.0)
    traffic_density: TrafficDensity = TrafficDensity.MEDIUM


class BlockWindow(BaseModel):
    """Available or proposed track possession/maintenance window."""
    block_id: str
    corridor_id: str
    start_time: ISTDatetime
    end_time: ISTDatetime
    available_capacity: int = Field(default=3, ge=1, description="Max concurrent task slots")
    resource_capacity: int = Field(
        default=10, ge=1, description="Max crew working at the same time inside the block (cumulative capacity)"
    )
    section_ids: List[str] = Field(
        default_factory=list,
        description="Track sections this possession covers; empty = the whole corridor. "
        "A task with a section_id outside this list cannot use the block",
    )
    line: Line = Field(
        default=Line.BOTH,
        description="Line the possession takes: UP, DN or BOTH (a full traffic block). A train conflicts with the "
        "block only if it runs on this line (or the block is BOTH). Default BOTH = corridor-level block",
    )
    safety_constraints: List[str] = Field(default_factory=list)
    permitted_departments: List[Department] = Field(
        default_factory=lambda: [Department.ENGINEERING, Department.S_AND_T, Department.TRD]
    )
    traffic_density: TrafficDensity = TrafficDensity.MEDIUM

    @property
    def duration_minutes(self) -> int:
        return int((self.end_time - self.start_time).total_seconds() / 60)

    @property
    def duration_hours(self) -> float:
        return (self.end_time - self.start_time).total_seconds() / 3600.0


class CrewPool(BaseModel):
    """Gangs of one department based at one depot (P28).

    A task of `department` on one of `corridor_ids` draws its crew from this pool: it
    needs ceil(crew_required / gang_size) whole gangs for its working time, and at no
    moment may the tasks of the pool, across all blocks and corridors, hold more than
    `gangs` gangs. A gang cannot be in two places at once.
    """
    pool_id: str
    department: Department
    depot: str = Field(..., description="Depot the gangs are based at (e.g. 'KALYAN')")
    corridor_ids: List[str] = Field(..., min_length=1, description="Corridors whose tasks of this department the depot serves")
    gangs: int = Field(..., ge=1, description="Number of gangs at the depot")
    gang_size: int = Field(..., ge=1, description="Staff per gang")

    def gangs_needed(self, crew_required: int) -> int:
        return -(-crew_required // self.gang_size)

    @property
    def staff(self) -> int:
        return self.gangs * self.gang_size


class Machine(BaseModel):
    """A named machine (tower wagon, tamping machine, UTV, ...) (P28).

    A task lists the machine ids it needs in `MaintenanceTask.resource_requirements`. The
    machine is busy for the task's working time plus `buffer_minutes` afterwards (travel
    to the next site and turnaround), so two uses of one machine, in any blocks and on any
    corridors, are at least `buffer_minutes` apart.
    """
    machine_id: str
    machine_type: str = Field(..., description="e.g. TOWER_WAGON, TAMPING_MACHINE, UTV")
    department: Optional[Department] = None
    home_corridor_id: str = Field(..., description="Corridor where the machine is stabled")
    buffer_minutes: int = Field(default=0, ge=0, description="Travel/turnaround time after each use")


class ResourcePools(BaseModel):
    """Department crew pools and named machines shared by all blocks and corridors (P28)."""
    crew_pools: List[CrewPool] = Field(default_factory=list)
    machines: List[Machine] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_and_unambiguous(self) -> "ResourcePools":
        pool_ids = [p.pool_id for p in self.crew_pools]
        if len(set(pool_ids)) != len(pool_ids):
            raise ValueError("crew pool ids must be unique")
        machine_ids = [m.machine_id for m in self.machines]
        if len(set(machine_ids)) != len(machine_ids):
            raise ValueError("machine ids must be unique")
        served: Dict[Any, str] = {}
        for pool in self.crew_pools:
            for corridor in pool.corridor_ids:
                key = (pool.department, corridor)
                if key in served:
                    raise ValueError(
                        f"{pool.department.value} on corridor {corridor} is served by two crew pools "
                        f"({served[key]} and {pool.pool_id}); each department and corridor needs one depot"
                    )
                served[key] = pool.pool_id
        return self

    def pool_for(self, task: "MaintenanceTask") -> Optional[CrewPool]:
        for pool in self.crew_pools:
            if pool.department == task.department and task.corridor_id in pool.corridor_ids:
                return pool
        return None

    def machine_map(self) -> Dict[str, Machine]:
        return {m.machine_id: m for m in self.machines}

    def unknown_machines(self, task: "MaintenanceTask") -> List[str]:
        known = self.machine_map()
        return [name for name in task.resource_requirements if name not in known]


class CandidateEvaluation(BaseModel):
    """Feasibility outcome for a (task, block) candidate pair."""
    task_id: str
    block_id: str
    feasible: bool
    reasons: List[str] = Field(default_factory=list)


class ScheduledTask(BaseModel):
    """Task assigned to a concrete block window in a generated plan.

    scheduled_start / scheduled_end are the task's own working window inside the block
    (start + estimated duration), not the block's start and end.
    """
    task_id: str
    block_id: str
    scheduled_start: ISTDatetime = Field(..., description="When work on the task starts, inside the block window")
    scheduled_end: ISTDatetime = Field(..., description="scheduled_start + estimated duration; never after the block end")
    status: TaskStatus = TaskStatus.SCHEDULED
    explanation: str = ""


class PlanMetrics(BaseModel):
    """Summary KPI metrics computed live for a block plan."""
    total_tasks: int
    scheduled_tasks_count: int
    unscheduled_tasks_count: int
    total_critical_tasks: int
    critical_tasks_completed: int
    total_priority_score: float
    completed_priority_score: float
    priority_score_completion_pct: float
    blocks_used_count: int
    total_block_hours: float
    train_conflicts_count: int
    total_train_disruption_penalty: float
    expected_goods_trains_affected: float = Field(
        default=0.0,
        description="Sum over goods forecasts overlapping a used block of expected_goods_trains x probability x overlap share of the forecast window",
    )
    average_block_utilization_pct: float = Field(
        ..., description="Mean over used blocks of min(100, tasks placed / available_capacity x 100) (slot-based)"
    )
    multi_department_clubbed_blocks_count: int = Field(
        ..., description="Used blocks in which two or more departments work in the same track section"
    )
    track_availability_pct: float = Field(
        default=0.0,
        description="(corridor-hours in horizon - possession hours of blocks used) / corridor-hours x 100, over all corridors",
    )
    track_availability_pct_by_corridor: Dict[str, float] = Field(
        default_factory=dict,
        description="Track availability per corridor; horizon = earliest block start to latest block end on that corridor",
    )
    corridor_horizon_hours: float = Field(default=0.0, description="Sum over corridors of the planning-horizon length in hours")
    possession_hours_used: float = Field(default=0.0, description="Union of used block windows, summed over corridors, in hours")
    time_utilization_pct_by_block: Dict[str, float] = Field(
        default_factory=dict,
        description="Per used block: min(100, sum of task durations / (block duration x available_capacity) x 100)",
    )
    average_time_utilization_pct: float = Field(default=0.0, description="Mean of time_utilization_pct_by_block")
    deferred_risk: float = Field(
        default=0.0,
        description="Sum over unscheduled tasks of priority_score x days_at_risk; days_at_risk = max(1, days from "
        "max(earliest_start, horizon start) to horizon end) + overdue_days; horizon = earliest block start to "
        "latest block end over all candidate blocks. Lower is better",
    )
    deferred_risk_pct: float = Field(
        default=0.0, description="deferred_risk / (same sum over all tasks) x 100. Lower is better"
    )
    deferred_critical_tasks: int = Field(
        default=0, description="Unscheduled tasks whose priority_band or severity is CRITICAL. Lower is better"
    )


class MetricComparison(BaseModel):
    """Side-by-side metric comparison between Baseline and IBPS Optimized plan."""
    metric_name: str
    display_name: str
    baseline_value: float
    optimized_value: float
    delta: float
    improvement_pct: float
    unit: str
    higher_is_better: bool
    formula: Optional[str] = None
    # Set when the comparison is against several baselines: the strategy whose value is
    # baseline_value (the strongest on this metric) and every baseline's value.
    baseline_name: Optional[str] = None
    baseline_values: Dict[str, float] = Field(default_factory=dict)


class PlanAuditEntry(BaseModel):
    """One planner action on a plan: who did what, when, and the state before/after."""
    timestamp: ISTDatetime
    actor: str
    action: str = Field(..., description="CREATED, PIN, UNPIN, MOVE, STATUS_CHANGE, REOPTIMIZE, CREATED_BY_REOPTIMIZE, ROLLING_REPLAN or CREATED_BY_ROLLING_REPLAN")
    task_id: Optional[str] = None
    before: Dict[str, Any] = Field(default_factory=dict)
    after: Dict[str, Any] = Field(default_factory=dict)
    note: Optional[str] = None


class ChosenBlockWindow(BaseModel):
    """Possession the optimiser chose inside a block window (flexible block timing)."""
    block_id: str
    start_time: ISTDatetime
    end_time: ISTDatetime

    @property
    def duration_hours(self) -> float:
        return (self.end_time - self.start_time).total_seconds() / 3600.0


class BlockPlan(BaseModel):
    """Result of an optimization or baseline planning run."""
    plan_id: str
    horizon: PlanHorizon
    generated_at: ISTDatetime
    scheduled_tasks: List[ScheduledTask]
    unscheduled_tasks: List[str]
    blocks_used: List[str]
    metrics: PlanMetrics
    block_timing: str = Field(
        default="fixed",
        description="'fixed' = every used block is possessed for its whole window; "
        "'flexible' = the optimiser chose each used block's start and length (see block_windows); "
        "'trimmed' = a greedy baseline whose used blocks are possessed only around their tasks (see block_windows)",
    )
    block_windows: Dict[str, ChosenBlockWindow] = Field(
        default_factory=dict,
        description="block_id -> possession chosen inside that block window (flexible and trimmed plans only). "
        "A used block without an entry is possessed for its whole window",
    )
    work_slack_pct: float = Field(
        default=0.0,
        description="Work slack the plan was optimised with: the share of the first-pass objective (in %) the "
        "possession-hour pass could give up to free whole blocks. 0 = give up nothing",
    )
    work_floor: str = Field(
        default="none",
        description="'none', or 'best_baseline' (same-work mode): the plan does at least the best greedy "
        "baseline's work (critical tasks, priority fulfilled, critical tasks every baseline schedules) with the "
        "fewest block-hours",
    )
    warnings: List[str] = Field(default_factory=list)
    solver_status: SolverStatus
    objective_breakdown: Optional[Dict[str, float]] = None
    wall_time_seconds: Optional[float] = Field(
        default=None,
        description="End-to-end optimizer time in seconds: model build + all CP-SAT passes + solution extraction",
    )
    model_build_seconds: Optional[float] = Field(
        default=None, description="Time spent building the CP-SAT model before the first solve, in seconds",
    )
    optimality_gap_pct: Optional[float] = Field(
        default=None,
        description="Gap between the best weighted objective and CP-SAT's proven bound, in percent (0 = proven optimal)",
    )

    # Planner review & approval workflow
    status: PlanStatus = Field(default=PlanStatus.DRAFT, description="DRAFT -> REVIEWED -> APPROVED (or REJECTED)")
    approved_by: Optional[str] = Field(default=None, description="Planner who approved the plan")
    approved_at: Optional[ISTDatetime] = Field(default=None, description="When the plan was approved")
    status_note: Optional[str] = Field(default=None, description="Note given with the latest status change")
    pinned_assignments: Dict[str, str] = Field(
        default_factory=dict,
        description="task_id -> block_id the planner pinned; hard constraints when the plan is re-optimised",
    )
    audit_log: List[PlanAuditEntry] = Field(default_factory=list, description="Planner actions, oldest first")

    # Planning horizon and rolling re-plans
    plan_start: Optional[ISTDatetime] = Field(
        default=None, description="Start of the planning horizon; only blocks inside [plan_start, horizon_end) are used",
    )
    horizon_end: Optional[ISTDatetime] = Field(
        default=None, description="End of the planning horizon (plan_start + 7 days WEEKLY, + 30 days MONTHLY)",
    )
    rolled_from_plan_id: Optional[str] = Field(
        default=None, description="Approved plan this rolling re-plan was made from",
    )
    frozen_until: Optional[ISTDatetime] = Field(
        default=None,
        description="Rolling re-plans: blocks starting before this time were copied unchanged from the approved plan",
    )
    frozen_block_ids: List[str] = Field(
        default_factory=list,
        description="Rolling re-plans: blocks in the frozen period (used or not); their tasks and possession are fixed",
    )


class ReplanTaskChange(BaseModel):
    """Details of a task affected during what-if re-planning."""
    task_id: str
    action: str  # "ADDED", "MOVED", "DISPLACED", "UNCHANGED"
    previous_block_id: Optional[str] = None
    new_block_id: Optional[str] = None
    reason: str


class ReplanDiff(BaseModel):
    """Comprehensive difference report between previous plan and re-planned schedule."""
    previous_plan_id: str
    new_plan_id: str
    emergency_task_id: str
    tasks_added: List[ReplanTaskChange] = Field(default_factory=list)
    tasks_moved: List[ReplanTaskChange] = Field(default_factory=list)
    tasks_displaced: List[ReplanTaskChange] = Field(default_factory=list)
    tasks_unchanged: List[str] = Field(default_factory=list)
    metric_deltas: List[MetricComparison] = Field(default_factory=list)


class SolverDiagnosticReport(BaseModel):
    """Diagnostic audit report for solver and candidate generation inspection."""
    total_candidate_pairs: int
    feasible_pairs_count: int
    rejected_pairs_count: int
    rejected_reasons_tally: Dict[str, int]
    scheduled_tasks_count: int
    unscheduled_tasks_count: int
    unscheduled_tasks_details: Dict[str, List[str]]
    blocks_used: List[str]
    department_combinations_by_block: Dict[str, List[str]]
    objective_contributions: Dict[str, float]
    solver_wall_time_seconds: float
    solver_status: Optional[SolverStatus] = None
    optimality_gap_pct: Optional[float] = None
    model_build_seconds: Optional[float] = None
    wall_time_seconds: Optional[float] = None
    num_search_workers: Optional[int] = None
    time_limit_seconds: Optional[float] = None
