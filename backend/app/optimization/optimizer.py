"""
IBPS CP-SAT Constraint Optimization Engine.
Uses Google OR-Tools CP-SAT solver to compute globally optimal, conflict-free,
cross-department maintenance block schedules.
Includes solver audit/diagnostic reporting and what-if replanning diff generation.
"""

from collections import defaultdict
import math
import time
from datetime import datetime, timedelta
from typing import List, Dict, Tuple, Optional, Any, Set
import uuid

from ortools.sat.python import cp_model

from app.core.clock import now_ist
from app.domain.models import (
    MaintenanceTask,
    BlockWindow,
    CandidateEvaluation,
    ChosenBlockWindow,
    TrainMovement,
    GoodsForecast,
    ScheduledTask,
    BlockPlan,
    PlanMetrics,
    ReplanTaskChange,
    ReplanDiff,
    ResourcePools,
    SolverDiagnosticReport,
    is_critical,
)
from app.domain.enums import (
    Department,
    Line,
    TaskStatus,
    SolverStatus,
    PlanHorizon,
    TrafficDensity,
)
from app.config import (
    BLOCK_TIMING_FIXED,
    BLOCK_TIMING_FLEXIBLE,
    WORK_FLOOR_BEST_BASELINE,
    WORK_FLOOR_CHOICES,
    WORK_FLOOR_NONE,
    AppConfig,
    OptimizationObjectiveWeights,
    PossessionPassSettings,
    SolverSettings,
    settings,
    solve_time_cap_seconds,
)
from app.domain.lines import full_closures, is_single_line, line_groups, line_share, track_clashes, train_hits_block
from app.domain.location import clubbing_key
from app.optimization.baseline import solve_all_baselines
from app.optimization.candidate_model import CandidateModel
from app.optimization.resources import (
    ResourceIndex,
    ResourceTimeline,
    TimedTask,
    abs_minute,
    earliest_feasible_start,
    explain_resource_blocking,
    resource_clashes,
)
from app.optimization.traffic_gaps import BlockSlotGrid, build_block_slot_grid, corridor_traffic_gaps
from app.optimization.work_floor import WorkFloor, best_baseline_work_floor, priority_points
from app.scoring.priority_engine import PriorityEngine


class BlockPlanOptimizer:
    """CP-SAT Constraint Optimization Engine for Railway Maintenance Block Planning."""

    def __init__(
        self,
        tasks: List[MaintenanceTask],
        blocks: List[BlockWindow],
        trains: List[TrainMovement],
        goods: List[GoodsForecast],
        config: Optional[AppConfig] = None,
        resources: Optional[ResourcePools] = None,
        resource_bookings: Optional[List[Tuple[MaintenanceTask, ScheduledTask]]] = None,
    ):
        """`resources`: department crew pools and named machines shared by all blocks
        (P28). None = no such limits (only each block's own crew capacity). A task naming
        a machine that is not in `resources` raises UnknownMachineError.
        `resource_bookings`: work outside this solve that already holds gangs and machines
        at fixed times (the frozen tasks of a rolling re-plan); the solve works around it."""
        self.config = config or settings
        self.priority_engine = PriorityEngine(
            weights=self.config.priority_weights,
            thresholds=self.config.priority_thresholds,
        )
        self.tasks = [t.model_copy(deep=True) for t in tasks]
        self.priority_engine.score_all(self.tasks)
        
        self.blocks = blocks
        self.trains = trains
        self.goods = goods
        
        self.task_map = {t.task_id: t for t in self.tasks}
        self.block_map = {b.block_id: b for b in self.blocks}
        self.candidate_model = CandidateModel(self.tasks, self.blocks, self.trains, self.goods)
        self.resources = resources
        self.resource_bookings = list(resource_bookings or []) if resources is not None else []
        self.resource_index = ResourceIndex(resources, self.tasks)
        for booked_task, _ in self.resource_bookings:
            self.resource_index.register(booked_task)
        self.last_diagnostic_report: Optional[SolverDiagnosticReport] = None
        # Flexible block timing: slot grids per block (built on first use) and, after a
        # flexible solve, the optional interval variable of each block (for inspection).
        self._slot_grids: Optional[Dict[str, BlockSlotGrid]] = None
        self._gap_candidate_model: Optional[CandidateModel] = None
        self.block_intervals: Dict[str, cp_model.IntervalVar] = {}
        # Same-work mode: the floors of the last solve with work_floor="best_baseline".
        self.last_work_floor: Optional[WorkFloor] = None

    def best_baseline_floor(self, horizon: PlanHorizon = PlanHorizon.WEEKLY) -> WorkFloor:
        """Run the three greedy baselines on this optimiser's tasks and blocks and return the
        work floor of the best of them (see app.optimization.work_floor)."""
        plans = solve_all_baselines(
            self.tasks, self.blocks, self.trains, self.goods, horizon=horizon, resources=self.resources
        )
        return best_baseline_work_floor(
            self.task_map, self.block_map, plans, self.config.objective_weights.priority_completion_multiplier
        )

    # -----------------------------------------------------------------
    # Flexible block timing helpers
    # -----------------------------------------------------------------
    def slot_grids(self) -> Dict[str, BlockSlotGrid]:
        """Per-block slot grid with usable traffic gaps and per-slot costs (flexible mode)."""
        if self._slot_grids is None:
            timing = self.config.block_timing
            gaps = corridor_traffic_gaps(self.blocks, self.trains)
            self._slot_grids = {
                b_id: build_block_slot_grid(
                    b, self.trains, self.goods, gaps,
                    slot_minutes=timing.slot_minutes, min_block_minutes=timing.min_block_minutes,
                )
                for b_id, b in self.block_map.items()
            }
        return self._slot_grids

    def evaluate_flexible_pair(self, task: MaintenanceTask, block: BlockWindow) -> CandidateEvaluation:
        """Candidate check for flexible timing.

        Same checks as the fixed-window candidate model, except that premium trains do
        not reject the whole window: the possession only has to fit in a traffic gap.
        The task must fit in the longest gap, and the time-window checks use the span
        from the first gap start to the last gap end.
        """
        grid = self.slot_grids()[block.block_id]
        timing = self.config.block_timing
        if not grid.gaps:
            _, premium = self.candidate_model.has_hard_train_conflict(block)
            return CandidateEvaluation(
                task_id=task.task_id,
                block_id=block.block_id,
                feasible=False,
                reasons=[
                    f"TRAIN_CONFLICT: No gap of at least {timing.min_block_minutes} min without a "
                    f"priority-1 train inside block '{block.block_id}'"
                ] + premium,
            )
        if self._gap_candidate_model is None:
            # Premium trains are handled by the gaps, so the train check is left out here.
            self._gap_candidate_model = CandidateModel(self.tasks, self.blocks, [], self.goods)
        hull_start, hull_end = grid.hull
        span = block.model_copy(update={"start_time": hull_start, "end_time": hull_end})
        evaluation = self._gap_candidate_model.evaluate_pair(task, span)
        reasons = [
            r for r in evaluation.reasons
            if not r.startswith("FEASIBLE_CANDIDATE") and not r.startswith("DURATION_EXCEEDED")
        ]
        longest = grid.max_gap_slots * grid.slot_minutes
        if task.estimated_duration_min > longest:
            reasons.append(
                f"DURATION_EXCEEDED: Task requires {task.estimated_duration_min} min, longest traffic gap "
                f"in block is {longest} min"
            )
        feasible = not reasons
        if feasible:
            reasons.append("FEASIBLE_CANDIDATE: All physical, temporal, safety and operational checks passed.")
        return CandidateEvaluation(task_id=task.task_id, block_id=block.block_id, feasible=feasible, reasons=reasons)

    def _compute_block_train_disruption(self, block: BlockWindow) -> float:
        """Calculates total disruption penalty if block is activated."""
        penalty = 0.0
        for trn in self.trains:
            if train_hits_block(trn, block):
                if max(block.start_time, trn.start_time) < min(block.end_time, trn.end_time):
                    penalty += trn.disruption_penalty
        return penalty

    def _compute_block_goods_traffic_cost(self, block: BlockWindow) -> int:
        """Calculates freight impact rating based on goods forecast."""
        cost = 0
        for gf in self.goods:
            if gf.corridor_id == block.corridor_id:
                if max(block.start_time, gf.start_time) < min(block.end_time, gf.end_time):
                    if gf.traffic_density == TrafficDensity.HIGH:
                        cost += 30
                    elif gf.traffic_density == TrafficDensity.MEDIUM:
                        cost += 15
                    else:
                        cost += 5
        return cost

    @staticmethod
    def _slot_goods_cost(grid: BlockSlotGrid, slot: int, obj_weights: OptimizationObjectiveWeights) -> int:
        """Scaled goods-traffic penalty of possessing one slot."""
        return int(round(grid.goods_cost[slot] * obj_weights.goods_traffic_penalty_multiplier))

    def _slot_signatures(self, grid: BlockSlotGrid, obj_weights: OptimizationObjectiveWeights) -> List[Tuple[int, frozenset]]:
        """Per slot: (goods cost, trains running in it). Slots with equal signatures cost the same."""
        trains_by_slot: Dict[int, Set[int]] = defaultdict(set)
        for trn_idx, trn_slots in grid.train_slots.items():
            for k in trn_slots:
                trains_by_slot[k].add(trn_idx)
        return [
            (self._slot_goods_cost(grid, k, obj_weights), frozenset(trains_by_slot.get(k, ())))
            for k in range(grid.n_slots)
        ]

    def _window_cost(self, grid: BlockSlotGrid, start: int, end: int, obj_weights: OptimizationObjectiveWeights) -> int:
        """Scaled train + goods penalty of possessing slots [start, end) (as in the objective)."""
        goods = sum(self._slot_goods_cost(grid, k, obj_weights) for k in range(start, end))
        trains = sum(
            int(round(self.trains[idx].disruption_penalty * obj_weights.train_disruption_penalty_multiplier / 10.0))
            for idx, trn_slots in grid.train_slots.items()
            if any(start <= k < end for k in trn_slots)
        )
        return goods + trains

    def _shift_left_at_equal_cost(
        self, grid: BlockSlotGrid, start: int, end: int, obj_weights: OptimizationObjectiveWeights
    ) -> int:
        """Earliest start slot reachable by one-slot left shifts inside the gap, each keeping
        the possession's cost unchanged."""
        cost = self._window_cost(grid, start, end, obj_weights)
        while start > 0 and grid.allowed[start - 1]:
            if self._window_cost(grid, start - 1, end - 1, obj_weights) != cost:
                break
            start, end = start - 1, end - 1
        return start

    def _add_shared_resource_constraints(
        self,
        model: cp_model.CpModel,
        x: Dict[Tuple[str, str], cp_model.IntVar],
        x_by_task: Dict[str, List[Tuple[str, cp_model.IntVar]]],
        start_vars: Dict[Tuple[str, str], cp_model.IntVar],
    ) -> None:
        """Crew-pool cumulatives and machine no-overlaps over all blocks (see Constraint 2b)."""
        index = self.resource_index
        if not index.enabled or not self.blocks:
            return
        epoch = min(b.start_time for b in self.blocks)

        def minutes(dt: datetime) -> int:
            return int((dt - epoch).total_seconds() // 60)

        pool_intervals: Dict[str, List[Tuple[cp_model.IntervalVar, int]]] = defaultdict(list)
        pool_tasks: Dict[str, Set[str]] = defaultdict(set)
        machine_intervals: Dict[str, List[cp_model.IntervalVar]] = defaultdict(list)
        machine_tasks: Dict[str, Set[str]] = defaultdict(set)
        for t_id in self.task_map:
            task = self.task_map[t_id]
            pool = index.pool(t_id)
            gangs = index.gangs(t_id)
            machines = index.task_machines(t_id)
            for b_id, var in x_by_task[t_id]:
                if pool is not None and gangs > pool.gangs:
                    # More gangs than the depot has: the task cannot be done anywhere.
                    model.Add(var == 0)
                    continue
                abs_start = start_vars[(t_id, b_id)] + minutes(self.block_map[b_id].start_time)
                if pool is not None:
                    pool_intervals[pool.pool_id].append((
                        model.NewOptionalFixedSizeIntervalVar(
                            abs_start, task.estimated_duration_min, var, f"pool_{pool.pool_id}_{t_id}_{b_id}"
                        ),
                        gangs,
                    ))
                    pool_tasks[pool.pool_id].add(t_id)
                for machine in machines:
                    machine_intervals[machine.machine_id].append(
                        model.NewOptionalFixedSizeIntervalVar(
                            abs_start, task.estimated_duration_min + machine.buffer_minutes, var,
                            f"machine_{machine.machine_id}_{t_id}_{b_id}",
                        )
                    )
                    machine_tasks[machine.machine_id].add(t_id)
        # Fixed uses by work outside this solve (frozen blocks of a rolling re-plan).
        for booked, st in self.resource_bookings:
            duration = int((st.scheduled_end - st.scheduled_start).total_seconds() // 60)
            pool = index.pool(booked.task_id)
            if pool is not None and index.gangs(booked.task_id) <= pool.gangs:
                pool_intervals[pool.pool_id].append((
                    model.NewFixedSizeIntervalVar(minutes(st.scheduled_start), duration, f"booked_{booked.task_id}"),
                    index.gangs(booked.task_id),
                ))
                pool_tasks[pool.pool_id].add(booked.task_id)
            for machine in index.task_machines(booked.task_id):
                machine_intervals[machine.machine_id].append(model.NewFixedSizeIntervalVar(
                    minutes(st.scheduled_start), duration + machine.buffer_minutes,
                    f"booked_{machine.machine_id}_{booked.task_id}",
                ))
                machine_tasks[machine.machine_id].add(booked.task_id)
        pools = {p.pool_id: p for p in index.resources.crew_pools}
        for pool_id, items in pool_intervals.items():
            # A pool whose tasks together need no more gangs than it has can never bind.
            if sum(index.gangs(t) for t in pool_tasks[pool_id]) <= pools[pool_id].gangs:
                continue
            model.AddCumulative([iv for iv, _ in items], [g for _, g in items], pools[pool_id].gangs)
        for machine_id, intervals in machine_intervals.items():
            if len(machine_tasks[machine_id]) > 1:
                model.AddNoOverlap(intervals)

    def _task_times(
        self,
        assigned: Dict[str, List[Tuple[str, int]]],
        possessions: Dict[str, List[Tuple[datetime, int]]],
    ) -> Tuple[Dict[str, int], Dict[str, int]]:
        """Reported task starts and the possession choice per used block.

        `assigned`: block -> (task, solver start in minutes from the solver's possession
        start). `possessions`: block -> candidate possessions (start, length minutes), the
        preferred one (shifted left at equal cost) first and the solver's own last.

        Tasks move with their block's possession. A shifted possession is kept unless it
        makes tasks clash on a crew pool or machine with another block; then the blocks
        involved go back to the solver's possession, which satisfies every constraint.
        Then every task moves as early as its block's crew limit, its crew pool and its
        machines allow (in order of start time, so no task moves later and the result
        stays feasible). Returns (task -> minutes from its possession start, block ->
        index of the chosen possession).
        """
        index = self.resource_index
        choice = {b_id: 0 for b_id in assigned}

        booked = [
            TimedTask(
                t.task_id, st.block_id, abs_minute(st.scheduled_start),
                int((st.scheduled_end - st.scheduled_start).total_seconds() // 60), t.crew_required,
            )
            for t, st in self.resource_bookings
        ]

        def items() -> List[TimedTask]:
            out = list(booked)
            for b_id, tasks in assigned.items():
                start = abs_minute(possessions[b_id][choice[b_id]][0])
                for t_id, rel in tasks:
                    task = self.task_map[t_id]
                    out.append(TimedTask(t_id, b_id, start + rel, task.estimated_duration_min, task.crew_required))
            return out

        if index.enabled:
            block_of = {t_id: b_id for b_id, tasks in assigned.items() for t_id, _ in tasks}
            while True:
                revert = {
                    block_of[t]
                    for a, b, _ in resource_clashes(items(), index)
                    for t in (a, b)
                    if t in block_of and choice[block_of[t]] != len(possessions[block_of[t]]) - 1
                }
                if not revert:
                    break
                for b_id in revert:
                    choice[b_id] = len(possessions[b_id]) - 1

        timeline = ResourceTimeline(index) if index.enabled else None
        if timeline is not None:
            for b in booked:
                timeline.add(b.task_id, b.block_id, b.start, b.duration)
        placed: Dict[str, List[Tuple[int, int, int]]] = defaultdict(list)
        rel_start: Dict[str, int] = {}
        own = [it for it in items() if it.task_id not in {b.task_id for b in booked}]
        for item in sorted(own, key=lambda it: (it.start, it.task_id)):
            block = self.block_map[item.block_id]
            poss_start, length = possessions[item.block_id][choice[item.block_id]]
            poss_abs = abs_minute(poss_start)
            current = item.start - poss_abs
            new = earliest_feasible_start(
                placed[item.block_id], item.duration, item.crew, block.resource_capacity, length, poss_abs,
                timeline, item.task_id,
            )
            if new is None or new > current:
                new = current  # cannot happen for a feasible input; keep the given time
            placed[item.block_id].append((new, new + item.duration, item.crew))
            if timeline is not None:
                timeline.add(item.task_id, item.block_id, poss_abs + new, item.duration)
            rel_start[item.task_id] = new
        return rel_start, choice

    @staticmethod
    def _value(solver: cp_model.CpSolver, expr: Any) -> int:
        """Solver value of a linear expression; None counts as 0 and plain ints pass through."""
        if expr is None:
            return 0
        if isinstance(expr, int):
            return expr
        return int(solver.Value(expr))

    @staticmethod
    def _gap_pct(objective: float, bound: float) -> float:
        """Relative gap between the best objective and CP-SAT's best bound, in percent."""
        return round(abs(bound - objective) / max(1.0, abs(objective)) * 100.0, 4)

    def solve(
        self,
        horizon: PlanHorizon = PlanHorizon.WEEKLY,
        enable_objective: bool = True,
        pinned_assignments: Optional[Dict[str, str]] = None,
        minimize_possession: Optional[bool] = None,
        hard_pins: Optional[Dict[str, str]] = None,
        solution_hint: Optional[Dict[str, str]] = None,
        block_timing: Optional[str] = None,
        objective_retention_ratio: Optional[float] = None,
        work_floor: Optional[str] = None,
    ) -> BlockPlan:
        """
        Builds and solves the CP-SAT model.
        - enable_objective: If False, solves purely as a Constraint Satisfaction Problem (CSP).
        - pinned_assignments: Optional task_id -> block_id map for what-if soft pinning.
        - hard_pins: Optional task_id -> block_id map the planner pinned. Each one is a hard
          constraint x[task, block] == 1 in every pass. A pin on a pair that fails the
          candidate checks makes the model infeasible (callers validate pins first).
        - solution_hint: Optional task_id -> block_id map of a known assignment (for example
          the plan being re-optimised); given to CP-SAT as a starting hint.
        - minimize_possession: Run the lexicographic second pass that minimises block-hours
          while keeping the pass-1 objective within the configured retention ratio.
          None uses `config.possession_pass.enabled`. Ignored when enable_objective is False.
        - block_timing: "flexible" (the solver chooses each used block's start and length
          inside a traffic gap of its window) or "fixed" (a used block is possessed for its
          whole window). None uses `config.block_timing.mode`.
        - objective_retention_ratio: pass-2 floor on the pass-1 objective, in (0, 1]
          (1 - work slack). None uses `config.possession_pass.objective_retention_ratio`.
        - work_floor: "none" (default) or "best_baseline" (same-work mode). With
          "best_baseline" the three greedy baselines run first, and both passes get hard
          floors: critical tasks done, integer-scaled priority fulfilled and the critical
          tasks all three baselines schedule (app.optimization.work_floor). Pass 2 then
          minimises block-hours under those floors with no floor on the pass-1 objective
          (objective_retention_ratio is ignored). Needs enable_objective; forces the
          possession pass on. The floors are kept in `self.last_work_floor`.
        """
        solve_started = time.perf_counter()
        model = cp_model.CpModel()
        obj_weights: OptimizationObjectiveWeights = self.config.objective_weights
        solver_settings: SolverSettings = self.config.solver_settings
        possession_settings: PossessionPassSettings = self.config.possession_pass
        if minimize_possession is None:
            minimize_possession = possession_settings.enabled
        work_floor = work_floor or WORK_FLOOR_NONE
        if work_floor not in WORK_FLOOR_CHOICES:
            raise ValueError(f"work_floor must be one of {WORK_FLOOR_CHOICES}, got {work_floor!r}")
        floor: Optional[WorkFloor] = None
        self.last_work_floor = None
        if work_floor == WORK_FLOOR_BEST_BASELINE:
            if not enable_objective:
                raise ValueError("work_floor='best_baseline' needs the objective (enable_objective=True)")
            minimize_possession = True
            floor = self.best_baseline_floor(horizon)
            self.last_work_floor = floor
        timing_mode = block_timing or self.config.block_timing.mode
        if timing_mode not in (BLOCK_TIMING_FIXED, BLOCK_TIMING_FLEXIBLE):
            raise ValueError(f"block_timing must be 'fixed' or 'flexible', got {timing_mode!r}")
        flexible = timing_mode == BLOCK_TIMING_FLEXIBLE
        grids = self.slot_grids() if flexible else {}
        slot_min = self.config.block_timing.slot_minutes
        min_slots = max(1, -(-self.config.block_timing.min_block_minutes // slot_min))
        self.block_intervals = {}

        # -------------------------------------------------------------
        # 1. CANDIDATE FEASIBILITY & DECISION VARIABLES x[i, j]
        # -------------------------------------------------------------
        x: Dict[Tuple[str, str], cp_model.IntVar] = {}
        feasible_pairs: Set[Tuple[str, str]] = set()
        rejected_reasons_tally: Dict[str, int] = defaultdict(int)
        # Per-task and per-block indexes over the feasible pairs, built once so the
        # constraint loops below do not rescan every feasible pair for every task/block.
        # Lists follow task_map / block_map order, so constraints are added in a fixed
        # order (the old code iterated the feasible_pairs set, whose order depends on
        # string hashing and could change between processes).
        x_by_task: Dict[str, List[Tuple[str, cp_model.IntVar]]] = {t_id: [] for t_id in self.task_map}
        x_by_block: Dict[str, List[Tuple[str, cp_model.IntVar]]] = {b_id: [] for b_id in self.block_map}

        total_pairs = len(self.task_map) * len(self.block_map)
        for t_id, task in self.task_map.items():
            for b_id, block in self.block_map.items():
                eval_res = (
                    self.evaluate_flexible_pair(task, block) if flexible
                    else self.candidate_model.evaluate_pair(task, block)
                )
                if eval_res.feasible:
                    var = model.NewBoolVar(f"x_{t_id}_{b_id}")
                    x[(t_id, b_id)] = var
                    feasible_pairs.add((t_id, b_id))
                    x_by_task[t_id].append((b_id, var))
                    x_by_block[b_id].append((t_id, var))
                else:
                    for reason in eval_res.reasons:
                        category = reason.split(":")[0] if ":" in reason else reason
                        rejected_reasons_tally[category] += 1

        # Auxiliary: is_scheduled[i] for each task
        is_scheduled: Dict[str, cp_model.IntVar] = {}
        for t_id in self.task_map:
            assigned_blocks = [var for _, var in x_by_task[t_id]]
            if assigned_blocks:
                is_sch_var = model.NewBoolVar(f"is_scheduled_{t_id}")
                model.Add(is_sch_var == sum(assigned_blocks))
                is_scheduled[t_id] = is_sch_var
            else:
                is_sch_var = model.NewBoolVar(f"is_scheduled_{t_id}")
                model.Add(is_sch_var == 0)
                is_scheduled[t_id] = is_sch_var

        # Auxiliary: block_used[j] for each block
        block_used: Dict[str, cp_model.IntVar] = {}
        for b_id, block in self.block_map.items():
            tasks_in_block = [var for _, var in x_by_block[b_id]]
            b_used_var = model.NewBoolVar(f"block_used_{b_id}")
            if tasks_in_block:
                for t_var in tasks_in_block:
                    model.Add(b_used_var >= t_var)
                model.Add(b_used_var <= sum(tasks_in_block))
            else:
                model.Add(b_used_var == 0)
            block_used[b_id] = b_used_var

        # Flexible block timing: each block is an optional interval on its slot grid.
        # blk_start / blk_end are slot indexes, blk_len the number of slots possessed
        # (min_slots .. longest gap when used, 0 when not). active[b][k] is 1 exactly
        # for the slots in [blk_start, blk_end): every active slot lies in that range and
        # there are blk_len of them. Slots outside the traffic gaps have no variable (they
        # are never active), so a chosen possession always lies inside one gap.
        blk_start: Dict[str, cp_model.IntVar] = {}
        blk_end: Dict[str, cp_model.IntVar] = {}
        blk_len: Dict[str, cp_model.IntVar] = {}
        active: Dict[str, Dict[int, cp_model.IntVar]] = {}
        timing_vars: List[cp_model.IntVar] = []
        clashes = track_clashes(self.block_map.values())
        if flexible:
            for b_id in self.block_map:
                grid = grids[b_id]
                used = block_used[b_id]
                n = grid.n_slots
                max_len = grid.max_gap_slots
                start_v = model.NewIntVar(0, n, f"blk_start_{b_id}")
                end_v = model.NewIntVar(0, n, f"blk_end_{b_id}")
                len_v = model.NewIntVar(0, max_len, f"blk_len_{b_id}")
                model.Add(end_v == start_v + len_v)
                if max_len < min_slots:
                    model.Add(used == 0)
                else:
                    model.Add(len_v >= min_slots).OnlyEnforceIf(used)
                model.Add(len_v == 0).OnlyEnforceIf(used.Not())
                model.Add(start_v == 0).OnlyEnforceIf(used.Not())
                self.block_intervals[b_id] = model.NewOptionalIntervalVar(
                    start_v, len_v, end_v, used, f"blk_iv_{b_id}"
                )
                slots: Dict[int, cp_model.IntVar] = {}
                for k in range(n):
                    if not grid.allowed[k]:
                        continue
                    a = model.NewBoolVar(f"active_{b_id}_{k}")
                    model.Add(start_v <= k).OnlyEnforceIf(a)
                    model.Add(end_v >= k + 1).OnlyEnforceIf(a)
                    model.AddImplication(a, used)
                    slots[k] = a
                if slots:
                    model.Add(sum(slots.values()) == len_v)
                else:
                    model.Add(len_v == 0)
                blk_start[b_id], blk_end[b_id], blk_len[b_id], active[b_id] = start_v, end_v, len_v, slots
                timing_vars += [start_v, end_v, len_v, *slots.values()]

                # Symmetry breaking (dominance). Split each gap into segments of slots with
                # the same cost (same goods cost, same trains). If both ends of a possession
                # sit inside a segment, shifting it one slot left or right keeps every task
                # feasible (tasks move with it; time-window and precedence checks use the
                # whole window) and one of the two shifts does not raise the cost. So some
                # optimal plan starts on a segment start or ends on a segment end.
                sigs = self._slot_signatures(grid, obj_weights)
                seg_starts, seg_ends = [], []
                for g_start, g_end in grid.gaps:
                    for k in range(g_start, g_end):
                        if k == g_start or sigs[k] != sigs[k - 1]:
                            seg_starts.append(k)
                        if k + 1 == g_end or sigs[k + 1] != sigs[k]:
                            seg_ends.append(k + 1)
                # Not for a block that shares track with an overlapping one: shifting it could
                # run into the other possession.
                if seg_starts and b_id not in clashes:
                    at_start = model.NewBoolVar(f"blk_seg_start_{b_id}")
                    at_end = model.NewBoolVar(f"blk_seg_end_{b_id}")
                    model.AddLinearExpressionInDomain(start_v, cp_model.Domain.FromValues(seg_starts)).OnlyEnforceIf(at_start)
                    model.AddLinearExpressionInDomain(end_v, cp_model.Domain.FromValues(seg_ends)).OnlyEnforceIf(at_end)
                    model.AddBoolOr([at_start, at_end, used.Not()])
                    timing_vars += [at_start, at_end]

        # Blocks that would close the same section and line at the same time (track_clashes):
        # their possessions may not overlap. Whole-window possessions always would, so with
        # fixed timing at most one of the two blocks is used.
        # Both lines are closed only for a job that needs it (full_closures), unless the planner
        # pinned work there.
        pinned_blocks = set((hard_pins or {}).values())
        for b_id in sorted(full_closures(self.block_map.values(), clashes) - pinned_blocks):
            model.Add(block_used[b_id] <= sum(
                var for t_id, var in x_by_block[b_id] if not is_single_line(self.task_map[t_id].line)
            ))
        clash_pairs = sorted((a, b) for a, others in clashes.items() for b in others if a < b)
        if flexible:
            origin = min((b.start_time for b in self.block_map.values()), default=None)
            on_track: Dict[str, cp_model.IntervalVar] = {}
            for b_id in sorted({b for pair in clash_pairs for b in pair}):
                shift = int((grids[b_id].grid_start - origin).total_seconds() // 60)
                on_track[b_id] = model.NewOptionalIntervalVar(
                    blk_start[b_id] * slot_min + shift, blk_len[b_id] * slot_min, blk_end[b_id] * slot_min + shift,
                    block_used[b_id], f"track_iv_{b_id}",
                )
            for a, b in clash_pairs:
                model.AddNoOverlap([on_track[a], on_track[b]])
        else:
            for a, b in clash_pairs:
                model.Add(block_used[a] + block_used[b] <= 1)

        # -------------------------------------------------------------
        # 2. HARD CONSTRAINTS
        # -------------------------------------------------------------

        # Constraint 1: Each task assigned to AT MOST ONE block
        for t_id in self.task_map:
            assigned_vars = [var for _, var in x_by_task[t_id]]
            if assigned_vars:
                model.Add(sum(assigned_vars) <= 1)

        # Constraint 2: Crew capacity over time inside each block (cumulative).
        # Each candidate (task, block) is an optional interval of the task's duration,
        # present only if the task is assigned there, starting between the block start
        # and block end - duration (minutes from block start). At any moment the crew of
        # the tasks working may not exceed resource_capacity, so tasks whose crews add up
        # to more than the capacity run one after another instead of side by side.
        start_vars: Dict[Tuple[str, str], cp_model.IntVar] = {}
        for b_id, block in self.block_map.items():
            intervals = []
            demands = []
            block_minutes = block.duration_minutes
            for t_id, var in x_by_block[b_id]:
                task = self.task_map[t_id]
                duration = task.estimated_duration_min
                start = model.NewIntVar(0, block_minutes - duration, f"start_{t_id}_{b_id}")
                intervals.append(
                    model.NewOptionalFixedSizeIntervalVar(start, duration, var, f"iv_{t_id}_{b_id}")
                )
                demands.append(task.crew_required)
                start_vars[(t_id, b_id)] = start
                if flexible:
                    # The task works inside the chosen possession, not just the window.
                    offset = grids[b_id].offset_minutes
                    model.Add(start >= offset + slot_min * blk_start[b_id]).OnlyEnforceIf(var)
                    model.Add(start + duration <= offset + slot_min * blk_end[b_id]).OnlyEnforceIf(var)
                    # Same fact as a plain linear cut (strong in the LP relaxation).
                    model.Add(slot_min * blk_len[b_id] >= duration * var)
            if not intervals:
                continue
            energy = sum(
                var * self.task_map[t_id].crew_required * self.task_map[t_id].estimated_duration_min
                for t_id, var in x_by_block[b_id]
            )
            if flexible:
                # Crew-minutes used fit in capacity x chosen length (redundant, helps the LP
                # tie the possession length to the work in it).
                model.Add(energy <= block.resource_capacity * slot_min * blk_len[b_id])
            # The cumulative can only bind if the largest crews that fit in the block's
            # task slots add up to more than the capacity; otherwise skip it (and the
            # search over start times it would add).
            largest = sorted(demands, reverse=True)[: block.available_capacity]
            if sum(largest) <= block.resource_capacity:
                continue
            model.AddCumulative(intervals, demands, block.resource_capacity)
            # Redundant energy cut (crew-minutes used <= capacity x block minutes); it
            # implies nothing new but gives the LP relaxation the time limit directly.
            model.Add(energy <= block.resource_capacity * block_minutes)

        # Constraint 2b (P28): department crew pools and named machines, across all
        # blocks and corridors. Each candidate (task, block) gets a second optional
        # interval on one absolute time axis (minutes from the earliest block start):
        # its start is the task's start inside the block plus the block's offset. A crew
        # pool is a cumulative of whole gangs (ceil(crew / gang size) per task) with the
        # depot's gang count as capacity; a machine is a no-overlap over the uses that
        # need it, each lasting the task's duration plus the machine's travel/turnaround
        # buffer. The per-block crew limit above still applies.
        self._add_shared_resource_constraints(model, x, x_by_task, start_vars)

        # Constraint 3: Available task slots capacity per block
        for b_id, block in self.block_map.items():
            slot_terms = [var for _, var in x_by_block[b_id]]
            if slot_terms:
                model.Add(sum(slot_terms) <= block.available_capacity)
                if flexible and b_id in blk_len:
                    # Redundant cuts for flexible timing (tighten the LP bound on possession
                    # length): the slots exist only if the block is used, and at most
                    # available_capacity tasks, each no longer than the possession, fit in it.
                    model.Add(sum(slot_terms) <= block.available_capacity * block_used[b_id])
                    model.Add(
                        sum(var * self.task_map[t_id].estimated_duration_min for t_id, var in x_by_block[b_id])
                        <= block.available_capacity * slot_min * blk_len[b_id]
                    )
                    # Order encoding of the length: ge[L] <=> possession >= L slots. A task
                    # needing L slots only fits if ge[L], and at most available_capacity
                    # tasks needing >= L slots fit in the block.
                    max_len = grids[b_id].max_gap_slots
                    ge = [model.NewBoolVar(f"blk_ge_{b_id}_{lvl}") for lvl in range(1, max_len + 1)]
                    for lvl in range(1, len(ge)):
                        model.AddImplication(ge[lvl], ge[lvl - 1])
                    model.Add(blk_len[b_id] == sum(ge))
                    timing_vars.extend(ge)
                    need = {
                        t_id: max(min_slots, -(-self.task_map[t_id].estimated_duration_min // slot_min))
                        for t_id, _ in x_by_block[b_id]
                    }
                    for t_id, var in x_by_block[b_id]:
                        model.AddImplication(var, ge[need[t_id] - 1])
                    for lvl in sorted(set(need.values())):
                        long_tasks = [var for t_id, var in x_by_block[b_id] if need[t_id] >= lvl]
                        if len(long_tasks) > 1:
                            model.Add(sum(long_tasks) <= block.available_capacity * ge[lvl - 1])

        # Constraint 4: Precedence Dependencies
        for t_id, task in self.task_map.items():
            for pred_id in task.precedence:
                if pred_id in self.task_map:
                    # a) Predecessor must be scheduled if task is scheduled
                    model.Add(is_scheduled[t_id] <= is_scheduled[pred_id])

                    # b) Temporal ordering
                    for b_B_id, var_B in x_by_task[t_id]:
                        block_B = self.block_map[b_B_id]
                        for b_A_id, var_A in x_by_task[pred_id]:
                            block_A = self.block_map[b_A_id]
                            # If block B starts before block A ends, they cannot be chosen together
                            if block_B.start_time < block_A.end_time:
                                model.Add(var_B + var_A <= 1)

        # Constraint 5: Safety Incompatibility & Equipment Mutual Exclusions
        for t_id, task in self.task_map.items():
            for incomp_id in task.incompatible_tasks:
                if incomp_id in self.task_map:
                    for b_id in self.block_map:
                        if (t_id, b_id) in x and (incomp_id, b_id) in x:
                            model.Add(x[(t_id, b_id)] + x[(incomp_id, b_id)] <= 1)

        # Constraint 6: Planner hard pins (review workflow). The pinned task must sit in
        # the pinned block. A pin on a pair with no decision variable cannot be met.
        if hard_pins:
            for t_id, b_id in hard_pins.items():
                pin_var = x.get((t_id, b_id))
                if pin_var is None:
                    model.AddBoolOr([])  # always false: the pinned pair is not a feasible candidate
                else:
                    model.Add(pin_var == 1)

        # Constraint 7: Same-work floors (work_floor="best_baseline"). At least the best
        # baseline's critical tasks and priority points, and every critical task that all
        # three baselines schedule. A floor nothing can meet makes the model infeasible.
        if floor is not None:
            pmult = obj_weights.priority_completion_multiplier
            critical_all = [t for t in self.task_map if is_critical(self.task_map[t])]
            model.Add(sum(is_scheduled[t] for t in critical_all) >= floor.min_critical)
            model.Add(
                sum(is_scheduled[t] * priority_points(self.task_map[t], pmult) for t in self.task_map)
                >= floor.min_priority_points
            )
            for t_id in floor.keep_scheduled:
                model.Add(is_scheduled[t_id] == 1)

        if solution_hint:
            for (t_id, b_id), var in x.items():
                model.AddHint(var, 1 if solution_hint.get(t_id) == b_id else 0)

        # -------------------------------------------------------------
        # 3. CLUBBING AUXILIARY VARIABLES (per block and track section)
        # -------------------------------------------------------------
        # Clubbing only counts departments working at the same place: within one block,
        # tasks are grouped by section_id, and each group earns one bonus per department
        # beyond the first (extra = departments present - 1 if any are present, else 0).
        # Two tasks in one block but different sections earn nothing. Since P29 the work
        # must also be on compatible lines (app.domain.lines.line_groups): if a section has
        # UP-line and DN-line work, each line forms its own group (with any BOTH-line work)
        # and the section earns the larger of the groups' bonuses. Without line data there
        # is one group per section, as before.
        extra_depts_list = []
        for b_id, block in self.block_map.items():
            sections: Dict[str, List[Tuple[str, Any]]] = {}
            for t_id, var in x_by_block[b_id]:
                task = self.task_map[t_id]
                sections.setdefault(clubbing_key(task.section_id), []).append(((t_id, var), task.line))

            group_idx = 0
            for section_key, items in sorted(sections.items(), key=lambda kv: kv[0]):
                section_extras = []
                for group in line_groups(items):
                    by_dept: Dict[Department, List[cp_model.IntVar]] = {}
                    for t_id, var in group:
                        by_dept.setdefault(self.task_map[t_id].department, []).append(var)
                    if len(by_dept) < 2:
                        continue
                    dept_vars = []
                    for dept in [Department.ENGINEERING, Department.S_AND_T, Department.TRD]:
                        dept_tasks = by_dept.get(dept)
                        if not dept_tasks:
                            continue
                        d_act = model.NewBoolVar(f"dept_{dept.value}_{b_id}_s{group_idx}")
                        for dt in dept_tasks:
                            model.Add(d_act >= dt)
                        model.Add(d_act <= sum(dept_tasks))
                        dept_vars.append(d_act)
                    any_dept = model.NewBoolVar(f"section_active_{b_id}_s{group_idx}")
                    for d_act in dept_vars:
                        model.Add(any_dept >= d_act)
                    model.Add(any_dept <= sum(dept_vars))
                    extra_dept_var = model.NewIntVar(0, len(dept_vars) - 1, f"extra_depts_{b_id}_s{group_idx}")
                    model.Add(extra_dept_var == sum(dept_vars) - any_dept)
                    section_extras.append(extra_dept_var)
                    group_idx += 1
                if len(section_extras) == 1:
                    extra_depts_list.append((b_id, section_extras[0]))
                elif section_extras:
                    best = model.NewIntVar(0, 2, f"extra_depts_{b_id}_best_s{group_idx}")
                    model.AddMaxEquality(best, section_extras)
                    extra_depts_list.append((b_id, best))

        # -------------------------------------------------------------
        # 3b. INTERVAL-DEPENDENT COSTS (block hours, train disruption, goods traffic)
        # -------------------------------------------------------------
        # Fixed windows: a used block costs its whole window. Flexible timing: the costs
        # follow the chosen interval. Block hours = possessed slots; each lower-priority
        # train is disrupted (once) if any slot it runs in is possessed; goods cost is
        # pro-rated per possessed slot (precomputed per 15-min slot in the slot grid).
        # Each term is one linear expression, reused by the objective, pass 2 and the
        # objective breakdown.
        block_hours_terms = []
        train_terms = []
        goods_terms = []
        block_minutes_terms = []
        # Largest total the three penalty terms can reach (all coefficients, each at its
        # maximum). Same-work pass 2 uses it to bound the objective's range.
        penalty_span = 0
        # Possession is weighted by the share of the corridor a block takes (P29,
        # app.domain.lines.line_share): one line = half the hourly cost of a BOTH block.
        # Pass 2 minimises possession minutes in integer line units (BOTH = 2, one
        # line = 1) when the model mixes BOTH and single-line blocks; otherwise every
        # block counts 1, exactly as before line data existed.
        mixed_lines = len({line_share(b.line) for b in self.blocks}) > 1

        def line_units(block: BlockWindow) -> int:
            return 2 if mixed_lines and block.line == Line.BOTH else 1

        if flexible:
            for b_id, block in self.block_map.items():
                grid = grids[b_id]
                if not active[b_id]:
                    continue
                per_slot_hour_cost = int(round(
                    obj_weights.block_usage_penalty_per_hour * slot_min / 60.0 * line_share(block.line)
                ))
                block_minutes_terms.append(blk_len[b_id] * (slot_min * line_units(block)))
                block_hours_terms.append(blk_len[b_id] * per_slot_hour_cost)
                penalty_span += grid.max_gap_slots * per_slot_hour_cost
                for trn_idx, trn_slots in grid.train_slots.items():
                    trn = self.trains[trn_idx]
                    cost = int(round(trn.disruption_penalty * obj_weights.train_disruption_penalty_multiplier / 10.0))
                    if cost <= 0:
                        continue
                    hit = model.NewBoolVar(f"train_hit_{b_id}_{trn.train_id}_{trn_idx}")
                    hit_slots = [active[b_id][k] for k in trn_slots if k in active[b_id]]
                    for a in hit_slots:
                        model.AddImplication(a, hit)
                    model.Add(hit <= sum(hit_slots))
                    timing_vars.append(hit)
                    train_terms.append(hit * cost)
                    penalty_span += cost
                for k, a in active[b_id].items():
                    cost = self._slot_goods_cost(grid, k, obj_weights)
                    if cost > 0:
                        goods_terms.append(a * cost)
                        penalty_span += cost
        else:
            for b_id, block in self.block_map.items():
                used = block_used[b_id]
                block_minutes_terms.append(used * (int(round(block.duration_minutes)) * line_units(block)))
                hour_cost = int(round(
                    block.duration_hours * obj_weights.block_usage_penalty_per_hour * line_share(block.line)
                ))
                block_hours_terms.append(used * hour_cost)
                penalty_span += abs(hour_cost)
                disruption = self._compute_block_train_disruption(block)
                if disruption > 0:
                    train_cost = int(round(disruption * obj_weights.train_disruption_penalty_multiplier / 10.0))
                    train_terms.append(used * train_cost)
                    penalty_span += abs(train_cost)
                goods_cost = self._compute_block_goods_traffic_cost(block)
                if goods_cost > 0:
                    goods_terms.append(used * (goods_cost * obj_weights.goods_traffic_penalty_multiplier))
                    penalty_span += abs(goods_cost * obj_weights.goods_traffic_penalty_multiplier)
        block_hours_expr = sum(block_hours_terms) if block_hours_terms else None
        train_expr = sum(train_terms) if train_terms else None
        goods_expr = sum(goods_terms) if goods_terms else None
        total_block_minutes_expr = sum(block_minutes_terms) if block_minutes_terms else 0

        # -------------------------------------------------------------
        # 4. SOFT OBJECTIVE FUNCTION
        # -------------------------------------------------------------
        objective_terms = []
        obj_breakdown: Dict[str, float] = {}
        objective_expr = None

        if enable_objective:
            # Term A: Priority-weighted task completion (scaled integer)
            priority_terms = []
            for (t_id, b_id), var in x.items():
                task = self.task_map[t_id]
                score_int = int(round((task.priority_score or 50.0) * obj_weights.priority_completion_multiplier))
                priority_terms.append(var * score_int)
            if priority_terms:
                objective_terms.append(sum(priority_terms))

            # Term B: Bonus for completing CRITICAL tasks
            critical_bonus_terms = []
            for t_id, is_sch_var in is_scheduled.items():
                task = self.task_map[t_id]
                if is_critical(task):
                    critical_bonus_terms.append(is_sch_var * obj_weights.critical_completion_bonus)
            if critical_bonus_terms:
                objective_terms.append(sum(critical_bonus_terms))

            # Term C: Penalty for leaving CRITICAL tasks unscheduled
            crit_penalty_terms = []
            for t_id, is_sch_var in is_scheduled.items():
                task = self.task_map[t_id]
                if is_critical(task):
                    crit_penalty_terms.append((1 - is_sch_var) * obj_weights.unscheduled_critical_penalty)
            if crit_penalty_terms:
                objective_terms.append(-sum(crit_penalty_terms))

            # Term D: Cross-department clubbing bonus
            clubbing_terms = []
            for b_id, extra_var in extra_depts_list:
                clubbing_terms.append(extra_var * obj_weights.clubbing_bonus_per_extra_dept)
            if clubbing_terms:
                objective_terms.append(sum(clubbing_terms))

            # Terms E, F, G: penalties for block hours, train disruption and goods traffic
            # (whole window when fixed, chosen interval when flexible; see 3b).
            for penalty_expr in (block_hours_expr, train_expr, goods_expr):
                if penalty_expr is not None:
                    objective_terms.append(-penalty_expr)

            # Term H: Soft pinning for what-if re-planning
            if pinned_assignments:
                pin_terms = []
                for t_id, b_id in pinned_assignments.items():
                    if (t_id, b_id) in x:
                        pin_terms.append(x[(t_id, b_id)] * 250)
                if pin_terms:
                    objective_terms.append(sum(pin_terms))

            if objective_terms:
                objective_expr = sum(objective_terms)
                model.Maximize(objective_expr)

            # Upper bound on (largest - smallest) objective value over all assignments:
            # the sum of every term's absolute coefficient at its largest value.
            n_critical = sum(1 for t in self.task_map.values() if is_critical(t))
            objective_span = (
                sum(
                    abs(int(round((self.task_map[t].priority_score or 50.0) * obj_weights.priority_completion_multiplier)))
                    for t in self.task_map if x_by_task[t]
                )
                + n_critical * (abs(obj_weights.critical_completion_bonus) + abs(obj_weights.unscheduled_critical_penalty))
                # extra departments per section group: at most 2 (three departments)
                + abs(obj_weights.clubbing_bonus_per_extra_dept) * 2 * len(extra_depts_list)
                + penalty_span
                + 250 * len(pinned_assignments or {})
            )

        # -------------------------------------------------------------
        # 5. SOLVE
        # -------------------------------------------------------------
        model_build_seconds = time.perf_counter() - solve_started

        def make_solver(time_limit: float) -> cp_model.CpSolver:
            s = cp_model.CpSolver()
            s.parameters.max_time_in_seconds = time_limit
            s.parameters.num_workers = solver_settings.num_search_workers
            s.parameters.log_search_progress = solver_settings.log_search_progress
            s.parameters.random_seed = solver_settings.random_seed
            if solver_settings.deterministic_search:
                s.parameters.interleave_search = True
            if solver_settings.deterministic_time_limit is not None:
                s.parameters.max_deterministic_time = solver_settings.deterministic_time_limit
            return s

        # A per-request cap (guest solves, see app/auth/guest.py) bounds both passes
        # together: pass 1 gets at most the cap, pass 2 what is left of it.
        time_cap = solve_time_cap_seconds()
        primary_time_limit = solver_settings.time_limit_seconds
        if time_cap is not None:
            primary_time_limit = min(primary_time_limit, time_cap)
        solver = make_solver(primary_time_limit)
        status_code = solver.Solve(model)
        primary_wall_time = float(solver.WallTime())
        total_wall_time = primary_wall_time
        # Deterministic time used per pass (reported, not a setting): a pass that is not OPTIMAL
        # and used its whole deterministic budget stopped at the budget; one that did not
        # stopped at the wall-clock limit.
        obj_breakdown["primary_pass_deterministic_time"] = float(solver.deterministic_time)

        # Optimality gap of the weighted planning objective (pass 1): how far the best
        # solution found is from CP-SAT's proven upper bound. 0.0 means proven optimal.
        # None when there is no objective (pure CSP) or no solution.
        optimality_gap_pct: Optional[float] = None
        if objective_expr is not None and status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            optimality_gap_pct = self._gap_pct(solver.ObjectiveValue(), solver.BestObjectiveBound())
            if status_code == cp_model.OPTIMAL:
                optimality_gap_pct = 0.0

        # -------------------------------------------------------------
        # 5b. LEXICOGRAPHIC SECOND PASS: minimise possession (block) hours
        # -------------------------------------------------------------
        # Keep the pass-1 objective within the retention ratio and keep at least as many
        # critical tasks scheduled, then minimise the total duration of the blocks used.
        # The pass-1 solution is passed as a hint, so pass 2 starts from a feasible point.
        # If pass 2 finds nothing, the pass-1 solution is kept.
        # Same-work mode (work_floor="best_baseline"): the work floors (already in the
        # model) are the only work constraint; there is no floor on the pass-1 objective
        # and no "at least pass 1's critical tasks" constraint.
        possession_pass_applied = False
        if (
            enable_objective
            and minimize_possession
            and objective_expr is not None
            and status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE)
        ):
            primary_best = int(round(solver.ObjectiveValue()))
            primary_bound = int(round(solver.BestObjectiveBound()))
            ratio = (
                objective_retention_ratio
                if objective_retention_ratio is not None
                else possession_settings.objective_retention_ratio
            )
            if not 0.0 < ratio <= 1.0:
                raise ValueError(f"objective_retention_ratio must be in (0, 1], got {ratio}")
            if floor is None:
                allowed_loss = int(math.floor(abs(primary_best) * (1.0 - ratio)))
                objective_floor = primary_best - allowed_loss
            else:
                # Not a constraint: a lower bound on the objective of any assignment, used
                # only to size the tie-break weight below.
                objective_floor = primary_bound - objective_span

            pass1_block_minutes = self._value(solver, total_block_minutes_expr)
            critical_ids = [
                t for t in is_scheduled
                if is_critical(self.task_map[t])
            ]
            pass1_critical = sum(solver.Value(is_scheduled[t]) for t in critical_ids)

            model.ClearHints()
            for var in x.values():
                model.AddHint(var, solver.Value(var))
            for var in is_scheduled.values():
                model.AddHint(var, solver.Value(var))
            for var in block_used.values():
                model.AddHint(var, solver.Value(var))
            for var in start_vars.values():
                model.AddHint(var, solver.Value(var))
            for var in timing_vars:
                model.AddHint(var, solver.Value(var))

            if floor is None:
                model.Add(objective_expr >= objective_floor)
                if critical_ids:
                    model.Add(sum(is_scheduled[t] for t in critical_ids) >= pass1_critical)

            # What-if stability: every pinned assignment that pass 1 kept stays in place.
            # Pass 1 decides which commitments an emergency must break; pass 2 may not
            # move or drop further pinned work just to save possession hours.
            if pinned_assignments:
                kept_pins = 0
                for t_id, b_id in pinned_assignments.items():
                    pin_var = x.get((t_id, b_id))
                    if pin_var is not None and solver.Value(pin_var) == 1:
                        model.Add(pin_var == 1)
                        kept_pins += 1
                obj_breakdown["primary_pass_pinned_kept"] = float(kept_pins)

            # Strictly lexicographic within pass 2: block-minutes first, then the original
            # objective as a tie-breaker. The objective can only range over
            # [objective_floor, primary_bound], so a weight larger than that span makes one
            # block-minute always worth more than any objective gain.
            tie_break_weight = max(1, primary_bound - objective_floor + 1)
            model.Minimize(total_block_minutes_expr * tie_break_weight - objective_expr)

            possession_time_limit = possession_settings.time_limit_seconds
            if time_cap is not None:
                possession_time_limit = min(possession_time_limit, max(time_cap - primary_wall_time, 0.01))
            solver2 = make_solver(possession_time_limit)
            status2 = solver2.Solve(model)
            total_wall_time += float(solver2.WallTime())
            obj_breakdown["possession_pass_wall_time_seconds"] = float(solver2.WallTime())
            obj_breakdown["possession_pass_deterministic_time"] = float(solver2.deterministic_time)
            if status2 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                obj_breakdown["possession_pass_gap_pct"] = (
                    0.0 if status2 == cp_model.OPTIMAL
                    else self._gap_pct(solver2.ObjectiveValue(), solver2.BestObjectiveBound())
                )

            obj_breakdown["primary_pass_objective_value"] = float(primary_best)
            if floor is None:
                obj_breakdown["primary_pass_objective_floor"] = float(objective_floor)
            # Line units: with mixed lines a BOTH block counts 2 per minute and a
            # single-line block 1, i.e. twice the line-weighted block-hours.
            obj_breakdown["primary_pass_block_hours"] = pass1_block_minutes / 60.0 / (2 if mixed_lines else 1)
            obj_breakdown["primary_pass_wall_time_seconds"] = primary_wall_time
            obj_breakdown["primary_pass_gap_pct"] = optimality_gap_pct if optimality_gap_pct is not None else 0.0

            if status2 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                possession_pass_applied = True
                solver = solver2
                # Report OPTIMAL only when both passes were proven optimal.
                if status2 != cp_model.OPTIMAL:
                    status_code = cp_model.FEASIBLE
            obj_breakdown["possession_pass_applied"] = 1.0 if possession_pass_applied else 0.0

        # Map CP-SAT solver status
        solver_status = SolverStatus.UNKNOWN
        if status_code == cp_model.OPTIMAL:
            solver_status = SolverStatus.OPTIMAL
        elif status_code == cp_model.FEASIBLE:
            solver_status = SolverStatus.FEASIBLE
        elif status_code == cp_model.INFEASIBLE:
            solver_status = SolverStatus.INFEASIBLE
        elif status_code == cp_model.MODEL_INVALID:
            solver_status = SolverStatus.MODEL_INVALID
        elif status_code == cp_model.UNKNOWN:
            solver_status = SolverStatus.TIMEOUT if solver.WallTime() >= primary_time_limit * 0.95 else SolverStatus.UNKNOWN

        # -------------------------------------------------------------
        # 6. EXTRACT SOLUTION
        # -------------------------------------------------------------
        scheduled_tasks: List[ScheduledTask] = []
        unscheduled_tasks: List[str] = []
        blocks_used_set: Set[str] = set()
        chosen_windows: Dict[str, ChosenBlockWindow] = {}

        if status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            # Possession of each used block: the chosen interval (flexible) or the whole
            # window (fixed). Candidates per block as (start datetime, length minutes): a
            # flexible possession is reported at the earliest placement of the same cost
            # (it and its tasks move left while that leaves its cost unchanged), with the
            # solver's own placement as the fallback; see _task_times.
            possessions: Dict[str, List[Tuple[datetime, int]]] = {}
            solver_offset: Dict[str, int] = {}  # solver's possession start, minutes from block start
            for b_id, block in self.block_map.items():
                if solver.Value(block_used[b_id]) != 1:
                    continue
                if flexible:
                    grid = grids[b_id]
                    s_slot, e_slot = solver.Value(blk_start[b_id]), solver.Value(blk_end[b_id])
                    # A possession next to another one on the same track stays where the solver put it.
                    if any(solver.Value(block_used[other]) for other in clashes.get(b_id, ())):
                        shifted = s_slot
                    else:
                        shifted = self._shift_left_at_equal_cost(grid, s_slot, e_slot, obj_weights)
                    length = slot_min * (e_slot - s_slot)
                    possessions[b_id] = [(grid.slot_time(shifted), length)]
                    if shifted != s_slot:
                        possessions[b_id].append((grid.slot_time(s_slot), length))
                    solver_offset[b_id] = grid.offset_minutes + slot_min * s_slot
                else:
                    possessions[b_id] = [(block.start_time, block.duration_minutes)]
                    solver_offset[b_id] = 0

            # Task start times inside each possession. CP-SAT returns some feasible start
            # for every assigned task; shift each task as early as its block's crew limit,
            # its crew pool and its machines allow, so the reported times are compact and
            # do not depend on which start the solver picked.
            assigned: Dict[str, List[Tuple[str, int]]] = {}
            for b_id in possessions:
                rows = [
                    (t_id, solver.Value(start_vars[(t_id, b_id)]) - solver_offset[b_id])
                    for t_id, var in x_by_block[b_id]
                    if solver.Value(var) == 1
                ]
                if rows:
                    assigned[b_id] = rows
            task_start_min, poss_choice = self._task_times(assigned, possessions)
            possession: Dict[str, datetime] = {}
            for b_id, options in possessions.items():
                win_start, length = options[poss_choice.get(b_id, 0)]
                possession[b_id] = win_start
                if flexible:
                    chosen_windows[b_id] = ChosenBlockWindow(
                        block_id=b_id, start_time=win_start, end_time=win_start + timedelta(minutes=length)
                    )

            for (t_id, b_id), var in x.items():
                if solver.Value(var) == 1:
                    block = self.block_map[b_id]
                    task = self.task_map[t_id]
                    blocks_used_set.add(b_id)
                    win_start = possession[b_id]
                    task_start = win_start + timedelta(minutes=task_start_min[t_id])
                    task_end = task_start + timedelta(minutes=task.estimated_duration_min)
                    pin_note = (
                        " Pinned by planner (hard constraint)."
                        if hard_pins and hard_pins.get(t_id) == b_id else ""
                    )
                    window_note = ""
                    if b_id in chosen_windows:
                        cw = chosen_windows[b_id]
                        window_note = (
                            f", possession {cw.start_time.strftime('%H:%M')}-{cw.end_time.strftime('%H:%M')} "
                            f"chosen inside window {block.start_time.strftime('%H:%M')}-{block.end_time.strftime('%H:%M')}"
                        )

                    scheduled_tasks.append(
                        ScheduledTask(
                            task_id=t_id,
                            block_id=b_id,
                            scheduled_start=task_start,
                            scheduled_end=task_end,
                            status=TaskStatus.SCHEDULED,
                            explanation=(
                                f"Assigned to {b_id} on corridor {block.corridor_id} ({block.traffic_density.value} traffic)"
                                f"{window_note}, "
                                f"working {task_start.strftime('%H:%M')}-{task_end.strftime('%H:%M')}"
                                f"{' in section ' + task.section_id if task.section_id else ''}. "
                                f"Task Priority: {task.priority_score:.1f} ({task.priority_band.value if task.priority_band else 'ROUTINE'}). "
                                f"Duration: {task.estimated_duration_min} min, Crew: {task.crew_required}."
                                f"{pin_note}"
                            ),
                        )
                    )

            if enable_objective:
                obj_breakdown["total_objective_value"] = float(solver.Value(objective_expr)) if objective_expr is not None else 0.0
                obj_breakdown["solver_wall_time_seconds"] = total_wall_time
                
                # Compute individual term contributions
                val_prio = sum(solver.Value(x[(t, b)]) * int(round((self.task_map[t].priority_score or 50.0) * obj_weights.priority_completion_multiplier)) for (t, b) in x)
                val_crit_bonus = sum(
                    solver.Value(is_scheduled[t]) * obj_weights.critical_completion_bonus
                    for t in is_scheduled
                    if is_critical(self.task_map[t])
                )
                val_crit_pen = sum(
                    (1 - solver.Value(is_scheduled[t])) * obj_weights.unscheduled_critical_penalty
                    for t in is_scheduled
                    if is_critical(self.task_map[t])
                )
                val_club = sum(solver.Value(extra_var) * obj_weights.clubbing_bonus_per_extra_dept for b, extra_var in extra_depts_list)
                val_b_hour = self._value(solver, block_hours_expr)
                val_train = self._value(solver, train_expr)
                val_goods = self._value(solver, goods_expr)

                obj_breakdown["priority_completion_term"] = float(val_prio)
                obj_breakdown["critical_bonus_term"] = float(val_crit_bonus)
                obj_breakdown["unscheduled_critical_penalty_term"] = float(-val_crit_pen)
                obj_breakdown["clubbing_bonus_term"] = float(val_club)
                obj_breakdown["block_hours_penalty_term"] = float(-val_b_hour)
                obj_breakdown["train_disruption_penalty_term"] = float(-val_train)
                obj_breakdown["goods_traffic_penalty_term"] = float(-val_goods)

        # Ensure unscheduled_tasks is populated for any solver status
        scheduled_ids = {st.task_id for st in scheduled_tasks}
        for t_id in self.task_map:
            if t_id not in scheduled_ids:
                unscheduled_tasks.append(t_id)

        blocks_used = sorted(list(blocks_used_set))

        # Diagnostic Report Generation
        unscheduled_reasons = {}
        for u_id in unscheduled_tasks:
            feasible_blks = [b_id for b_id, _ in x_by_task[u_id]]
            if not feasible_blks:
                unscheduled_reasons[u_id] = ["NO_FEASIBLE_BLOCKS_MEETING_PHYSICAL_OR_TRAIN_CONSTRAINTS"]
            else:
                unscheduled_reasons[u_id] = [f"COMPETED_OUT_BY_HIGHER_PRIORITY_TASKS (Feasible blocks: {', '.join(feasible_blks)})"]
        # Tasks kept out by a crew pool or a machine: name the resource and who holds it.
        resource_reasons = explain_resource_blocking(
            scheduled_tasks + [st for _, st in self.resource_bookings], chosen_windows,
            self.tasks + [t for t, _ in self.resource_bookings], self.blocks, self.resources,
            {u_id: [b_id for b_id, _ in x_by_task[u_id]] for u_id in unscheduled_tasks},
        )
        for u_id, reasons in resource_reasons.items():
            unscheduled_reasons[u_id] = reasons + unscheduled_reasons.get(u_id, [])

        dept_combos = {}
        for b_id in blocks_used:
            b_tasks = [st for st in scheduled_tasks if st.block_id == b_id]
            depts = sorted(list({self.task_map[st.task_id].department.value for st in b_tasks}))
            dept_combos[b_id] = depts

        # End-to-end optimizer time: model build + both CP-SAT passes + solution extraction.
        wall_time_seconds = time.perf_counter() - solve_started

        self.last_diagnostic_report = SolverDiagnosticReport(
            total_candidate_pairs=total_pairs,
            feasible_pairs_count=len(feasible_pairs),
            rejected_pairs_count=total_pairs - len(feasible_pairs),
            rejected_reasons_tally=dict(rejected_reasons_tally),
            scheduled_tasks_count=len(scheduled_tasks),
            unscheduled_tasks_count=len(unscheduled_tasks),
            unscheduled_tasks_details=unscheduled_reasons,
            blocks_used=blocks_used,
            department_combinations_by_block=dept_combos,
            objective_contributions=obj_breakdown,
            solver_wall_time_seconds=total_wall_time,
            solver_status=solver_status,
            optimality_gap_pct=optimality_gap_pct,
            model_build_seconds=model_build_seconds,
            wall_time_seconds=wall_time_seconds,
            num_search_workers=solver_settings.num_search_workers,
            time_limit_seconds=primary_time_limit,
        )

        dummy_metrics = PlanMetrics(
            total_tasks=len(self.tasks),
            scheduled_tasks_count=len(scheduled_tasks),
            unscheduled_tasks_count=len(unscheduled_tasks),
            total_critical_tasks=sum(1 for t in self.tasks if is_critical(t)),
            critical_tasks_completed=0,
            total_priority_score=sum(t.priority_score or 0.0 for t in self.tasks),
            completed_priority_score=0.0,
            priority_score_completion_pct=0.0,
            blocks_used_count=len(blocks_used),
            total_block_hours=sum(
                (chosen_windows[b_id].duration_hours if b_id in chosen_windows else self.block_map[b_id].duration_hours)
                * line_share(self.block_map[b_id].line)
                for b_id in blocks_used
            ),
            train_conflicts_count=0,
            total_train_disruption_penalty=0.0,
            average_block_utilization_pct=0.0,
            multi_department_clubbed_blocks_count=0,
        )

        warnings: List[str] = []
        if solver_status == SolverStatus.INFEASIBLE:
            warnings.append("No schedule satisfies all hard corridor, safety, resource, precedence, and train constraints; all tasks were retained as unscheduled with diagnostics.")
        elif solver_status == SolverStatus.MODEL_INVALID:
            warnings.append("CP-SAT rejected the generated model; no assignments were trusted and all tasks were retained as unscheduled.")
        elif solver_status in (SolverStatus.UNKNOWN, SolverStatus.TIMEOUT):
            warnings.append("CP-SAT did not finish with a proven solution; the returned assignments are provisional and should be reviewed.")
        if self.tasks and not feasible_pairs:
            warnings.append("No task-block candidate pairs passed feasibility checks for this corridor dataset.")
        if floor is not None:
            obj_breakdown.update(floor.as_breakdown())
            if solver_status == SolverStatus.INFEASIBLE:
                warnings.append(
                    "Same-work mode: no plan does at least the best greedy baseline's work "
                    f"({floor.min_critical} critical tasks, {floor.min_priority_points} priority points, "
                    f"{len(floor.keep_scheduled)} critical tasks every baseline schedules) under the hard rules."
                )

        return BlockPlan(
            plan_id=f"PLAN-OPT-{uuid.uuid4().hex[:6].upper()}",
            horizon=horizon,
            generated_at=now_ist(),
            scheduled_tasks=scheduled_tasks,
            unscheduled_tasks=unscheduled_tasks,
            blocks_used=blocks_used,
            metrics=dummy_metrics,
            block_timing=timing_mode,
            work_floor=work_floor,
            block_windows=chosen_windows,
            warnings=warnings,
            solver_status=solver_status,
            objective_breakdown=obj_breakdown,
            wall_time_seconds=wall_time_seconds,
            model_build_seconds=model_build_seconds,
            optimality_gap_pct=optimality_gap_pct,
        )

    def compute_replan_diff(
        self,
        previous_plan: BlockPlan,
        new_plan: BlockPlan,
        emergency_task_id: str,
    ) -> ReplanDiff:
        """
        Computes structured diff showing exact task movements, additions, and displacements.
        """
        prev_assignments: Dict[str, str] = {st.task_id: st.block_id for st in previous_plan.scheduled_tasks}
        new_assignments: Dict[str, str] = {st.task_id: st.block_id for st in new_plan.scheduled_tasks}

        tasks_added: List[ReplanTaskChange] = []
        tasks_moved: List[ReplanTaskChange] = []
        tasks_displaced: List[ReplanTaskChange] = []
        tasks_unchanged: List[str] = []

        all_task_ids = set(prev_assignments.keys()) | set(new_assignments.keys()) | {emergency_task_id}

        for t_id in all_task_ids:
            in_prev = t_id in prev_assignments
            in_new = t_id in new_assignments

            if in_new and not in_prev:
                # Newly added / scheduled
                task = self.task_map.get(t_id)
                reason = "Emergency high-priority defect injected and accommodated into schedule." if t_id == emergency_task_id else "Accommodated in re-planned optimization cycle."
                tasks_added.append(ReplanTaskChange(
                    task_id=t_id,
                    action="ADDED",
                    previous_block_id=None,
                    new_block_id=new_assignments[t_id],
                    reason=reason,
                ))
            elif in_prev and not in_new:
                # Displaced / unscheduled
                task = self.task_map.get(t_id)
                prio = task.priority_score if task else 0.0
                tasks_displaced.append(ReplanTaskChange(
                    task_id=t_id,
                    action="DISPLACED",
                    previous_block_id=prev_assignments[t_id],
                    new_block_id=None,
                    reason=f"Displaced from block {prev_assignments[t_id]} to yield capacity for higher-priority work (Priority: {prio:.1f}).",
                ))
            elif in_prev and in_new:
                if prev_assignments[t_id] == new_assignments[t_id]:
                    tasks_unchanged.append(t_id)
                else:
                    tasks_moved.append(ReplanTaskChange(
                        task_id=t_id,
                        action="MOVED",
                        previous_block_id=prev_assignments[t_id],
                        new_block_id=new_assignments[t_id],
                        reason=f"Shifted from block {prev_assignments[t_id]} to {new_assignments[t_id]} to resolve capacity bottleneck while preserving completion.",
                    ))

        return ReplanDiff(
            previous_plan_id=previous_plan.plan_id,
            new_plan_id=new_plan.plan_id,
            emergency_task_id=emergency_task_id,
            tasks_added=tasks_added,
            tasks_moved=tasks_moved,
            tasks_displaced=tasks_displaced,
            tasks_unchanged=tasks_unchanged,
            metric_deltas=[],
        )
