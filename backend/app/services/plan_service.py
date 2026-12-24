"""
Plan Service - Generates baseline and CP-SAT optimized plans and comparative metrics.

Every plan covers one planning horizon (see app.optimization.horizon): only blocks
wholly inside [plan_start, plan_start + 7 days) (WEEKLY) or + 30 days (MONTHLY) are
used, and only tasks that can start before the horizon ends are planned.

A rolling re-plan (Rolling Block Programme) takes an APPROVED plan, freezes the
blocks that start in its first N days (their tasks, task times and possession are
copied unchanged; unused ones stay unused) and re-optimises the rest of the horizon.
"""

from typing import Dict, Iterable, List, Optional, Set, Tuple
from datetime import datetime, timedelta

from app.core.clock import now_ist, to_ist_optional
from app.domain.models import (
    BlockPlan,
    BlockWindow,
    GoodsForecast,
    MaintenanceTask,
    PlanAuditEntry,
    ResourcePools,
    TrainMovement,
)
from app.domain.enums import PlanHorizon, PlanStatus
from app.domain.lines import track_clashes
from app.config import (
    BLOCK_TIMING_FIXED,
    BLOCK_TIMING_FLEXIBLE,
    WORK_FLOOR_BEST_BASELINE,
    WORK_FLOOR_NONE,
    AppConfig,
    BlockTimingSettings,
    OptimizationObjectiveWeights,
    retention_ratio_for_slack,
)
from app.schemas.plans import (
    PlanGenerateRequest,
    PlanResponse,
    PlanComparisonResponse,
    BaselineSummary,
)
from app.schemas.common import MetricDetail
from app.metrics.evaluator import MetricsEvaluator
from app.optimization.baseline import (
    BASELINE_LABELS,
    BASELINE_PRIORITY_FIRST,
    BASELINE_ROUND_ROBIN,
    BASELINE_SILOED,
    BaselineScheduler,
    trim_possessions,
)
from app.optimization.horizon import HorizonScope, default_plan_start, horizon_days, scope_for_horizon
from app.optimization.optimizer import BlockPlanOptimizer
from app.services.state_service import StateService, get_state


class PlanServiceError(Exception):
    """A plan request that cannot be carried out. Routes turn it into an HTTP error."""

    def __init__(self, status_code: int, message: str, reasons: Optional[List[str]] = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.reasons = reasons or []




def _profile_settings(objective_profile: str) -> Tuple[AppConfig, bool, str]:
    """(config, enable_objective, block_timing) for an objective profile."""
    cfg = AppConfig()
    if objective_profile == "high_safety":
        cfg.objective_weights = OptimizationObjectiveWeights(
            critical_completion_bonus=1000,
            unscheduled_critical_penalty=1500,
        )
    elif objective_profile == "high_traffic_penalty":
        cfg.objective_weights = OptimizationObjectiveWeights(
            train_disruption_penalty_multiplier=35,
            goods_traffic_penalty_multiplier=25,
        )
    # "pure_csp" is a feasibility-only solve: no objective, so no possession-minimising
    # second pass. Every weighted profile ("balanced", "high_safety",
    # "high_traffic_penalty", "fixed_windows") runs the lexicographic second pass.
    enable_obj = objective_profile != "pure_csp"
    # Block timing: the weighted profiles let the solver choose each block's start and
    # length inside the traffic gaps (flexible). "fixed_windows" keeps the old model
    # (balanced weights, each used block possessed for its whole window); "pure_csp"
    # has no objective to size blocks by, so it also uses whole windows.
    if objective_profile in ("fixed_windows", "pure_csp"):
        block_timing = BLOCK_TIMING_FIXED
    else:
        block_timing = BLOCK_TIMING_FLEXIBLE
    return cfg, enable_obj, block_timing


def _stamp_horizon(plan: BlockPlan, scope: HorizonScope) -> None:
    plan.plan_start = scope.start
    plan.horizon_end = scope.end


def _plan_root(plan_id: str) -> str:
    return plan_id.split("-ROLL-")[0].split("-REOPT-")[0]


def plan_blocks(state: StateService, plan: BlockPlan) -> List[BlockWindow]:
    """Blocks inside the plan's horizon (all blocks for plans made before horizons were stored)."""
    if plan.plan_start is None or plan.horizon_end is None:
        return list(state.blocks)
    return [b for b in state.blocks if plan.plan_start <= b.start_time and b.end_time <= plan.horizon_end]


class PlanService:
    @staticmethod
    def _to_plan_response(plan: BlockPlan, plan_type: str) -> PlanResponse:
        obj_val = plan.objective_breakdown.get("total_objective_value") if plan.objective_breakdown else None
        return PlanResponse(
            plan_id=plan.plan_id,
            plan_type=plan_type,
            horizon=plan.horizon,
            generated_at=plan.generated_at,
            solver_status=plan.solver_status,
            objective_value=obj_val,
            blocks_used=plan.blocks_used,
            scheduled_tasks_count=len(plan.scheduled_tasks),
            unscheduled_tasks_count=len(plan.unscheduled_tasks),
            scheduled_tasks=plan.scheduled_tasks,
            unscheduled_tasks=plan.unscheduled_tasks,
            metrics=plan.metrics,
            block_timing=plan.block_timing,
            block_windows=dict(plan.block_windows),
            work_slack_pct=plan.work_slack_pct,
            work_floor=plan.work_floor,
            objective_breakdown=plan.objective_breakdown,
            warnings=plan.warnings,
            wall_time_seconds=plan.wall_time_seconds,
            model_build_seconds=plan.model_build_seconds,
            optimality_gap_pct=plan.optimality_gap_pct,
            status=plan.status,
            approved_by=plan.approved_by,
            approved_at=plan.approved_at,
            status_note=plan.status_note,
            pinned_assignments=dict(plan.pinned_assignments),
            audit_log=list(plan.audit_log),
            plan_start=plan.plan_start,
            horizon_end=plan.horizon_end,
            rolled_from_plan_id=plan.rolled_from_plan_id,
            frozen_until=plan.frozen_until,
            frozen_block_ids=list(plan.frozen_block_ids),
        )

    @staticmethod
    def generate_baseline_plan(
        horizon: PlanHorizon = PlanHorizon.WEEKLY, plan_start: Optional[datetime] = None
    ) -> PlanResponse:
        state = get_state()
        scope = scope_for_horizon(state.tasks, state.blocks, horizon, to_ist_optional(plan_start))
        scheduler = BaselineScheduler(scope.tasks, scope.blocks, state.trains, state.goods, resources=state.resources)
        plan = scheduler.solve(horizon=horizon)
        _stamp_horizon(plan, scope)
        MetricsEvaluator(scope.tasks, scope.blocks, state.trains, state.goods).evaluate_plan(plan)
        state.register_plan(plan, tasks=scope.tasks, make_baseline=True)
        return PlanService._to_plan_response(plan, "baseline")

    @staticmethod
    def _check_work_floor(request: PlanGenerateRequest) -> None:
        if request.work_floor == WORK_FLOOR_BEST_BASELINE and request.objective_profile == "pure_csp":
            raise PlanServiceError(
                422,
                "Same-work mode needs an objective; choose another profile than 'pure_csp'.",
                ["WORK_FLOOR_NEEDS_OBJECTIVE: work_floor='best_baseline' is not allowed with 'pure_csp'"],
            )

    @staticmethod
    def generate_optimized_plan(request: PlanGenerateRequest, actor: str = "planner") -> PlanResponse:
        PlanService._check_work_floor(request)
        if request.rolling:
            return PlanService.rolling_replan(request, actor=actor)
        state = get_state()
        scope = scope_for_horizon(state.tasks, state.blocks, request.horizon, to_ist_optional(request.plan_start))
        cfg, enable_obj, block_timing = _profile_settings(request.objective_profile)
        same_work = request.work_floor == WORK_FLOOR_BEST_BASELINE
        slack = 0.0 if same_work else request.work_slack_pct
        optimizer = BlockPlanOptimizer(
            scope.tasks, scope.blocks, state.trains, state.goods, config=cfg, resources=state.resources
        )
        plan = optimizer.solve(
            horizon=request.horizon,
            enable_objective=enable_obj,
            minimize_possession=enable_obj,
            block_timing=block_timing,
            objective_retention_ratio=retention_ratio_for_slack(slack),
            work_floor=request.work_floor,
        )
        _stamp_horizon(plan, scope)
        plan.work_slack_pct = slack
        MetricsEvaluator(scope.tasks, scope.blocks, state.trains, state.goods).evaluate_plan(plan)
        plan.audit_log.append(PlanAuditEntry(
            timestamp=now_ist(), actor=actor, action="CREATED",
            after={
                "plan_id": plan.plan_id,
                "objective_profile": request.objective_profile,
                "horizon": request.horizon.value,
                "work_slack_pct": slack,
                "work_floor": request.work_floor,
                "scheduled_tasks_count": len(plan.scheduled_tasks),
                "total_block_hours": round(plan.metrics.total_block_hours, 2),
            },
        ))
        state.register_plan(plan, tasks=scope.tasks, make_active=True)
        return PlanService._to_plan_response(plan, "optimized")

    # ------------------------------------------------------------------
    # Rolling horizon
    # ------------------------------------------------------------------

    @staticmethod
    def solve_with_frozen(
        tasks: List[MaintenanceTask],
        blocks: List[BlockWindow],
        trains: List[TrainMovement],
        goods: List[GoodsForecast],
        frozen_block_ids: Iterable[str],
        frozen_source: Optional[BlockPlan],
        *,
        horizon: PlanHorizon,
        block_timing: str,
        config: Optional[AppConfig] = None,
        enable_objective: bool = True,
        minimize_possession: Optional[bool] = None,
        hard_pins: Optional[Dict[str, str]] = None,
        solution_hint: Optional[Dict[str, str]] = None,
        work_slack_pct: float = 0.0,
        work_floor: str = WORK_FLOOR_NONE,
        resources: Optional[ResourcePools] = None,
    ) -> BlockPlan:
        """Solve `tasks` over `blocks` with the frozen blocks taken as they are in `frozen_source`.

        With `resources` (crew pools and machines, P28) the frozen tasks keep holding their
        gangs and machines at their copied times, and the solve works around them.

        Frozen blocks are left out of the CP-SAT model; the tasks `frozen_source` placed
        in them are copied unchanged (same block, same task times) together with the
        block's chosen possession. A frozen block the source did not use stays unused.
        Everything else is optimised; with work_floor='best_baseline' the floors come from
        the baselines run on the same unfrozen tasks and blocks. A task whose predecessor is frozen may only start
        after the end of the block holding that predecessor (the optimizer's own
        precedence rule), so its earliest_start is moved there for the solve.
        """
        frozen: Set[str] = set(frozen_block_ids)
        frozen_scheduled = [
            st.model_copy(deep=True)
            for st in (frozen_source.scheduled_tasks if frozen_source else [])
            if st.block_id in frozen
        ]
        frozen_windows = {
            b_id: w.model_copy(deep=True)
            for b_id, w in (frozen_source.block_windows.items() if frozen_source else [])
            if b_id in frozen
        }
        block_map = {b.block_id: b for b in blocks}
        frozen_end: Dict[str, datetime] = {}
        for st in frozen_scheduled:
            blk = block_map.get(st.block_id)
            frozen_end[st.task_id] = blk.end_time if blk is not None else st.scheduled_end

        rest_tasks: List[MaintenanceTask] = []
        for task in tasks:
            if task.task_id in frozen_end:
                continue
            pred_ends = [frozen_end[p] for p in task.precedence if p in frozen_end]
            if pred_ends and max(pred_ends) > task.earliest_start:
                task = task.model_copy(update={"earliest_start": max(pred_ends)})
            rest_tasks.append(task)
        # Track a frozen block already closes cannot be closed again by a later block.
        clashes = track_clashes(blocks)
        frozen_used = {st.block_id for st in frozen_scheduled}
        rest_blocks = [
            b for b in blocks
            if b.block_id not in frozen and not clashes.get(b.block_id, set()) & frozen_used
        ]
        rest_ids = {t.task_id for t in rest_tasks}
        rest_block_ids = {b.block_id for b in rest_blocks}

        task_by_id = {t.task_id: t for t in tasks}
        optimizer = BlockPlanOptimizer(
            rest_tasks, rest_blocks, trains, goods, config=config, resources=resources,
            resource_bookings=[(task_by_id[st.task_id], st) for st in frozen_scheduled if st.task_id in task_by_id],
        )
        plan = optimizer.solve(
            horizon=horizon,
            enable_objective=enable_objective,
            minimize_possession=minimize_possession,
            hard_pins={t: b for t, b in (hard_pins or {}).items() if t in rest_ids} or None,
            solution_hint={
                t: b for t, b in (solution_hint or {}).items() if t in rest_ids and b in rest_block_ids
            } or None,
            block_timing=block_timing,
            objective_retention_ratio=retention_ratio_for_slack(work_slack_pct),
            work_floor=work_floor,
        )
        plan.work_slack_pct = work_slack_pct
        plan.scheduled_tasks = frozen_scheduled + plan.scheduled_tasks
        plan.block_windows = {**frozen_windows, **plan.block_windows}
        plan.frozen_block_ids = sorted(frozen)
        if plan.objective_breakdown is not None:
            plan.objective_breakdown["frozen_tasks"] = float(len(frozen_scheduled))
            plan.objective_breakdown["frozen_blocks"] = float(len(frozen))
        return plan

    @staticmethod
    def _rolling_source(state: StateService, source_plan_id: Optional[str]) -> BlockPlan:
        if source_plan_id:
            source = state.get_plan_by_id(source_plan_id)
            if source is None:
                raise PlanServiceError(404, f"Plan '{source_plan_id}' not found.")
            if source.status != PlanStatus.APPROVED:
                raise PlanServiceError(
                    409,
                    f"Plan '{source_plan_id}' is {source.status.value}; a rolling re-plan needs an APPROVED plan.",
                )
            return source
        approved = [p for p in state.list_registered_plans() if p.status == PlanStatus.APPROVED]
        if not approved:
            raise PlanServiceError(
                409, "No APPROVED plan to roll forward. Approve a plan first, or generate a full plan instead.",
            )
        return max(approved, key=lambda p: (p.approved_at or p.generated_at))

    @staticmethod
    def rolling_replan(request: PlanGenerateRequest, actor: str = "planner") -> PlanResponse:
        """Freeze the first `freeze_days` days of an approved plan and re-optimise the rest.

        ``actor`` (the logged-in planner) is recorded in both plans' audit logs.
        """
        state = get_state()
        with state._lock:
            source = PlanService._rolling_source(state, request.source_plan_id)
            plan_start = source.plan_start or default_plan_start(state.blocks)
            requested_start = to_ist_optional(request.plan_start)
            if requested_start is not None and requested_start != plan_start:
                raise PlanServiceError(
                    422,
                    "A rolling re-plan keeps the approved plan's start; leave plan_start empty.",
                    [f"PLAN_START_MISMATCH: approved plan '{source.plan_id}' starts {plan_start.isoformat()}"],
                )
            days = horizon_days(request.horizon)
            if request.freeze_days > days:
                raise PlanServiceError(
                    422,
                    f"freeze_days ({request.freeze_days}) is longer than the {request.horizon.value} horizon ({days} days).",
                    [f"FREEZE_TOO_LONG: freeze_days must be at most {days}"],
                )
            # Current tasks, plus any the approved plan had that are not in the current
            # list (for example an emergency task added by a contingency re-plan).
            current_ids = {t.task_id for t in state.tasks}
            universe = list(state.tasks) + [
                t for t in state.get_tasks_for_plan(source.plan_id) if t.task_id not in current_ids
            ]
            scope = scope_for_horizon(universe, state.blocks, request.horizon, plan_start)
            frozen_until = plan_start + timedelta(days=request.freeze_days)
            frozen_ids = [b.block_id for b in scope.blocks if b.start_time < frozen_until]
            hint = {st.task_id: st.block_id for st in source.scheduled_tasks}
            trains, goods = list(state.trains), list(state.goods)
            resources = state.resources
            source_snapshot = source.model_copy(deep=True)

        cfg, enable_obj, block_timing = _profile_settings(request.objective_profile)
        # Solve outside the workspace lock: it can take seconds on large datasets.
        plan = PlanService.solve_with_frozen(
            scope.tasks, scope.blocks, trains, goods, frozen_ids, source_snapshot,
            horizon=request.horizon,
            block_timing=block_timing,
            config=cfg,
            enable_objective=enable_obj,
            minimize_possession=enable_obj,
            solution_hint=hint,
            work_slack_pct=0.0 if request.work_floor == WORK_FLOOR_BEST_BASELINE else request.work_slack_pct,
            work_floor=request.work_floor,
            resources=resources,
        )
        _stamp_horizon(plan, scope)
        plan.rolled_from_plan_id = source_snapshot.plan_id
        plan.frozen_until = frozen_until
        MetricsEvaluator(scope.tasks, scope.blocks, trains, goods).evaluate_plan(plan)

        with state._lock:
            plan.plan_id = f"{_plan_root(source_snapshot.plan_id)}-ROLL-{state.next_plan_sequence():02d}"
            plan.status = PlanStatus.DRAFT
            placed = {st.task_id: st.block_id for st in plan.scheduled_tasks}
            frozen_set = set(frozen_ids)
            summary_before = {
                "plan_id": source_snapshot.plan_id,
                "scheduled_tasks_count": len(source_snapshot.scheduled_tasks),
                "total_block_hours": round(source_snapshot.metrics.total_block_hours, 2),
            }
            summary_after = {
                "plan_id": plan.plan_id,
                "horizon": request.horizon.value,
                "plan_start": plan_start.isoformat(),
                "frozen_until": frozen_until.isoformat(),
                "frozen_blocks": len(frozen_ids),
                "frozen_tasks": sum(1 for b in placed.values() if b in frozen_set),
                "work_slack_pct": plan.work_slack_pct,
                "work_floor": request.work_floor,
                "scheduled_tasks_count": len(plan.scheduled_tasks),
                "total_block_hours": round(plan.metrics.total_block_hours, 2),
                "tasks_changed": sorted(t for t, b in placed.items() if hint.get(t) != b),
            }
            now = now_ist()
            plan.audit_log.append(PlanAuditEntry(
                timestamp=now, actor=actor, action="CREATED_BY_ROLLING_REPLAN",
                before=summary_before, after=summary_after,
            ))
            live_source = state.get_plan_by_id(source_snapshot.plan_id)
            if live_source is not None:
                live_source.audit_log.append(PlanAuditEntry(
                    timestamp=now, actor=actor, action="ROLLING_REPLAN",
                    before=summary_before, after=summary_after,
                ))
            state.register_plan(plan, tasks=scope.tasks, make_active=True)
            if live_source is not None:
                state.save_plan(live_source)
            return PlanService._to_plan_response(plan, "optimized")

    @staticmethod
    def get_latest_plan(plan_type: str = "optimized") -> Optional[PlanResponse]:
        state = get_state()
        if plan_type == "baseline":
            if not state.baseline_plan:
                PlanService.generate_baseline_plan()
            return PlanService._to_plan_response(state.baseline_plan, "baseline")
        else:
            if not state.optimized_plan:
                PlanService.generate_optimized_plan(PlanGenerateRequest())
            return PlanService._to_plan_response(state.optimized_plan, "optimized")

    @staticmethod
    def baseline_possessions(optimized: BlockPlan) -> str:
        """How the baselines are possessed in a comparison with `optimized`: "trimmed" for a
        flexible plan, else "whole_window"."""
        return "trimmed" if optimized.block_timing == BLOCK_TIMING_FLEXIBLE else "whole_window"

    @staticmethod
    def departments_never_share_plan(state: StateService) -> BlockPlan:
        """The siloed baseline, trimmed, when no two departments ever use the same block."""
        baseline = state.baseline_plan
        scope = scope_for_horizon(state.tasks, state.blocks, baseline.horizon, baseline.plan_start)
        plan = BaselineScheduler(
            scope.tasks, scope.blocks, state.trains, state.goods, strategy=BASELINE_SILOED,
            resources=state.resources, share_between_departments=False,
        ).solve(horizon=baseline.horizon)
        plan = trim_possessions(plan, scope.blocks, state.trains, BlockTimingSettings())
        MetricsEvaluator(scope.tasks, scope.blocks, state.trains, state.goods).evaluate_plan(plan)
        return plan

    @staticmethod
    def strongest_baseline_comparison(state: StateService) -> Tuple[List[MetricDetail], Dict[str, BlockPlan]]:
        """Compare the active optimised plan with the strongest of the three baselines per KPI.

        The rule of results/benchmark.md: for each KPI the reference is the best value of the
        three greedy baselines (highest, or lowest when lower is better), and `baseline_name`
        says which baseline supplied it. The stored baseline is the siloed one; the other
        strategies are re-run on the same horizon. The Dashboard and the Comparison page both
        use this, so they always show the same numbers. Needs both plans to exist.

        When the optimised plan has flexible block timing, every baseline (the stored one
        included) is compared with trimmed possessions (`trim_possessions`: each used block
        possessed only from its first task start to its last task end, on the 15-minute
        grid, at least 1 h, inside a traffic gap), so a possession saving is never just the
        saving from ending a block when its work is done. Fixed-window plans are compared
        with whole-window baselines, as in the benchmark's main tables.
        """
        baseline = state.baseline_plan
        optimized = state.optimized_plan
        scope = scope_for_horizon(state.tasks, state.blocks, baseline.horizon, baseline.plan_start)
        evaluator = MetricsEvaluator(scope.tasks, scope.blocks, state.trains, state.goods)
        baselines: Dict[str, BlockPlan] = {BASELINE_SILOED: baseline}
        for strategy in (BASELINE_PRIORITY_FIRST, BASELINE_ROUND_ROBIN):
            plan = BaselineScheduler(
                scope.tasks, scope.blocks, state.trains, state.goods, strategy=strategy, resources=state.resources
            ).solve(
                horizon=baseline.horizon
            )
            _stamp_horizon(plan, scope)
            evaluator.evaluate_plan(plan)
            baselines[strategy] = plan
        if PlanService.baseline_possessions(optimized) == "trimmed":
            timing = BlockTimingSettings()
            for strategy, plan in list(baselines.items()):
                trimmed = trim_possessions(plan, scope.blocks, state.trains, timing)
                evaluator.evaluate_plan(trimmed)
                baselines[strategy] = trimmed
        comparisons = evaluator.compare_with_strongest(baselines, optimized)

        metric_details = []
        for c in comparisons:
            label = "No change" if c.delta == 0.0 else f"{'+' if c.improvement_pct > 0 else ''}{c.improvement_pct:.1f}%"
            metric_details.append(MetricDetail(
                metric_name=c.metric_name,
                display_name=c.display_name,
                baseline_value=c.baseline_value,
                optimized_value=c.optimized_value,
                delta=c.delta,
                percentage_change=c.improvement_pct,
                unit=c.unit,
                higher_is_better=c.higher_is_better,
                label=label,
                formula=c.formula,
                baseline_name=c.baseline_name,
                baseline_values=c.baseline_values,
            ))
        return metric_details, baselines

    @staticmethod
    def get_plan_comparison() -> PlanComparisonResponse:
        state = get_state()
        if not state.baseline_plan:
            PlanService.generate_baseline_plan()
        if not state.optimized_plan:
            PlanService.generate_optimized_plan(PlanGenerateRequest())

        baseline = state.baseline_plan
        optimized = state.optimized_plan
        metric_details, baselines = PlanService.strongest_baseline_comparison(state)

        return PlanComparisonResponse(
            baseline_plan_id=baseline.plan_id,
            optimized_plan_id=optimized.plan_id,
            baseline_metrics=baselines[BASELINE_SILOED].metrics,
            optimized_metrics=optimized.metrics,
            baseline_possessions=PlanService.baseline_possessions(optimized),
            comparisons=metric_details,
            baselines=[
                BaselineSummary(
                    strategy=name,
                    label=BASELINE_LABELS[name],
                    scheduled_tasks_count=len(plan.scheduled_tasks),
                    blocks_used_count=len(plan.blocks_used),
                    total_block_hours=plan.metrics.total_block_hours,
                    metrics=plan.metrics,
                )
                for name, plan in baselines.items()
            ],
            possession_hours_saved=round(
                min(p.metrics.total_block_hours for p in baselines.values()) - optimized.metrics.total_block_hours, 2
            ),
        )
