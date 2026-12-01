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

from app.domain.models import (
    MaintenanceTask,
    BlockWindow,
    TrainMovement,
    GoodsForecast,
    ScheduledTask,
    BlockPlan,
    PlanMetrics,
    ReplanTaskChange,
    ReplanDiff,
    SolverDiagnosticReport,
)
from app.domain.enums import (
    Department,
    PriorityBand,
    Severity,
    TaskStatus,
    SolverStatus,
    PlanHorizon,
    TrafficDensity,
)
from app.config import (
    AppConfig,
    OptimizationObjectiveWeights,
    PossessionPassSettings,
    SolverSettings,
    settings,
)
from app.domain.location import clubbing_key
from app.optimization.block_timing import left_shift
from app.optimization.candidate_model import CandidateModel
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
    ):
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
        self.last_diagnostic_report: Optional[SolverDiagnosticReport] = None

    def _compute_block_train_disruption(self, block: BlockWindow) -> float:
        """Calculates total disruption penalty if block is activated."""
        penalty = 0.0
        for trn in self.trains:
            if trn.corridor_id == block.corridor_id:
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
        """
        solve_started = time.perf_counter()
        model = cp_model.CpModel()
        obj_weights: OptimizationObjectiveWeights = self.config.objective_weights
        solver_settings: SolverSettings = self.config.solver_settings
        possession_settings: PossessionPassSettings = self.config.possession_pass
        if minimize_possession is None:
            minimize_possession = possession_settings.enabled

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
                eval_res = self.candidate_model.evaluate_pair(task, block)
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
            if not intervals:
                continue
            # The cumulative can only bind if the largest crews that fit in the block's
            # task slots add up to more than the capacity; otherwise skip it (and the
            # search over start times it would add).
            largest = sorted(demands, reverse=True)[: block.available_capacity]
            if sum(largest) <= block.resource_capacity:
                continue
            model.AddCumulative(intervals, demands, block.resource_capacity)
            # Redundant energy cut (crew-minutes used <= capacity x block minutes); it
            # implies nothing new but gives the LP relaxation the time limit directly.
            model.Add(
                sum(
                    var * self.task_map[t_id].crew_required * self.task_map[t_id].estimated_duration_min
                    for t_id, var in x_by_block[b_id]
                )
                <= block.resource_capacity * block_minutes
            )

        # Constraint 3: Available task slots capacity per block
        for b_id, block in self.block_map.items():
            slot_terms = [var for _, var in x_by_block[b_id]]
            if slot_terms:
                model.Add(sum(slot_terms) <= block.available_capacity)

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

        if solution_hint:
            for (t_id, b_id), var in x.items():
                model.AddHint(var, 1 if solution_hint.get(t_id) == b_id else 0)

        # -------------------------------------------------------------
        # 3. CLUBBING AUXILIARY VARIABLES (per block and track section)
        # -------------------------------------------------------------
        # Clubbing only counts departments working at the same place: within one block,
        # tasks are grouped by section_id, and each group earns one bonus per department
        # beyond the first (extra = departments present - 1 if any are present, else 0).
        # Two tasks in one block but different sections earn nothing.
        extra_depts_list = []
        for b_id, block in self.block_map.items():
            groups: Dict[str, Dict[Department, List[cp_model.IntVar]]] = {}
            for t_id, var in x_by_block[b_id]:
                task = self.task_map[t_id]
                groups.setdefault(clubbing_key(task.section_id), {}).setdefault(task.department, []).append(var)

            for group_idx, (section_key, by_dept) in enumerate(sorted(groups.items())):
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
                extra_depts_list.append((b_id, extra_dept_var))

        # Per-block train-disruption and goods-traffic costs, computed once and reused by
        # the objective and the breakdown (each scans every train / forecast).
        block_train_disruption = {b_id: self._compute_block_train_disruption(b) for b_id, b in self.block_map.items()}
        block_goods_cost = {b_id: self._compute_block_goods_traffic_cost(b) for b_id, b in self.block_map.items()}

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
                if task.priority_band == PriorityBand.CRITICAL or task.severity == Severity.CRITICAL:
                    critical_bonus_terms.append(is_sch_var * obj_weights.critical_completion_bonus)
            if critical_bonus_terms:
                objective_terms.append(sum(critical_bonus_terms))

            # Term C: Penalty for leaving CRITICAL tasks unscheduled
            crit_penalty_terms = []
            for t_id, is_sch_var in is_scheduled.items():
                task = self.task_map[t_id]
                if task.priority_band == PriorityBand.CRITICAL or task.severity == Severity.CRITICAL:
                    crit_penalty_terms.append((1 - is_sch_var) * obj_weights.unscheduled_critical_penalty)
            if crit_penalty_terms:
                objective_terms.append(-sum(crit_penalty_terms))

            # Term D: Cross-department clubbing bonus
            clubbing_terms = []
            for b_id, extra_var in extra_depts_list:
                clubbing_terms.append(extra_var * obj_weights.clubbing_bonus_per_extra_dept)
            if clubbing_terms:
                objective_terms.append(sum(clubbing_terms))

            # Term E: Penalty for total block hours used
            block_hour_penalty_terms = []
            for b_id, b_used_var in block_used.items():
                block = self.block_map[b_id]
                dur_hours_scaled = int(round(block.duration_hours * obj_weights.block_usage_penalty_per_hour))
                block_hour_penalty_terms.append(b_used_var * dur_hours_scaled)
            if block_hour_penalty_terms:
                objective_terms.append(-sum(block_hour_penalty_terms))

            # Term F: Penalty for train operational disruption
            train_penalty_terms = []
            for b_id, b_used_var in block_used.items():
                block = self.block_map[b_id]
                disruption = block_train_disruption[b_id]
                if disruption > 0:
                    scaled_disp = int(round(disruption * obj_weights.train_disruption_penalty_multiplier / 10.0))
                    train_penalty_terms.append(b_used_var * scaled_disp)
            if train_penalty_terms:
                objective_terms.append(-sum(train_penalty_terms))

            # Term G: Penalty for goods traffic density
            goods_penalty_terms = []
            for b_id, b_used_var in block_used.items():
                block = self.block_map[b_id]
                cost = block_goods_cost[b_id]
                if cost > 0:
                    scaled_goods = cost * obj_weights.goods_traffic_penalty_multiplier
                    goods_penalty_terms.append(b_used_var * scaled_goods)
            if goods_penalty_terms:
                objective_terms.append(-sum(goods_penalty_terms))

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
            return s

        solver = make_solver(solver_settings.time_limit_seconds)
        status_code = solver.Solve(model)
        primary_wall_time = float(solver.WallTime())
        total_wall_time = primary_wall_time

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
        possession_pass_applied = False
        if (
            enable_objective
            and minimize_possession
            and objective_expr is not None
            and status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE)
        ):
            primary_best = int(round(solver.ObjectiveValue()))
            primary_bound = int(round(solver.BestObjectiveBound()))
            ratio = possession_settings.objective_retention_ratio
            allowed_loss = int(math.floor(abs(primary_best) * (1.0 - ratio)))
            objective_floor = primary_best - allowed_loss

            block_minutes = {
                b_id: int(round((blk.end_time - blk.start_time).total_seconds() / 60.0))
                for b_id, blk in self.block_map.items()
            }
            pass1_block_minutes = sum(solver.Value(block_used[b]) * block_minutes[b] for b in block_used)
            critical_ids = [
                t for t in is_scheduled
                if self.task_map[t].priority_band == PriorityBand.CRITICAL or self.task_map[t].severity == Severity.CRITICAL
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
            total_block_minutes = sum(block_used[b] * block_minutes[b] for b in block_used)
            model.Minimize(total_block_minutes * tie_break_weight - objective_expr)

            solver2 = make_solver(possession_settings.time_limit_seconds)
            status2 = solver2.Solve(model)
            total_wall_time += float(solver2.WallTime())
            if status2 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                obj_breakdown["possession_pass_gap_pct"] = (
                    0.0 if status2 == cp_model.OPTIMAL
                    else self._gap_pct(solver2.ObjectiveValue(), solver2.BestObjectiveBound())
                )

            obj_breakdown["primary_pass_objective_value"] = float(primary_best)
            obj_breakdown["primary_pass_objective_floor"] = float(objective_floor)
            obj_breakdown["primary_pass_block_hours"] = pass1_block_minutes / 60.0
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
            solver_status = SolverStatus.TIMEOUT if solver.WallTime() >= solver_settings.time_limit_seconds * 0.95 else SolverStatus.UNKNOWN

        # -------------------------------------------------------------
        # 6. EXTRACT SOLUTION
        # -------------------------------------------------------------
        scheduled_tasks: List[ScheduledTask] = []
        unscheduled_tasks: List[str] = []
        blocks_used_set: Set[str] = set()

        if status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            # Task start times inside each block. CP-SAT returns some feasible start for
            # every assigned task; shift each task as early as the crew limit allows so the
            # reported times are compact and do not depend on which start the solver picked.
            task_start_min: Dict[str, int] = {}
            for b_id, block in self.block_map.items():
                items = [
                    (t_id, solver.Value(start_vars[(t_id, b_id)]),
                     self.task_map[t_id].estimated_duration_min, self.task_map[t_id].crew_required)
                    for t_id, var in x_by_block[b_id]
                    if solver.Value(var) == 1
                ]
                if items:
                    task_start_min.update(left_shift(items, block.resource_capacity, block.duration_minutes))

            for (t_id, b_id), var in x.items():
                if solver.Value(var) == 1:
                    block = self.block_map[b_id]
                    task = self.task_map[t_id]
                    blocks_used_set.add(b_id)
                    task_start = block.start_time + timedelta(minutes=task_start_min[t_id])
                    task_end = task_start + timedelta(minutes=task.estimated_duration_min)
                    pin_note = (
                        " Pinned by planner (hard constraint)."
                        if hard_pins and hard_pins.get(t_id) == b_id else ""
                    )

                    scheduled_tasks.append(
                        ScheduledTask(
                            task_id=t_id,
                            block_id=b_id,
                            scheduled_start=task_start,
                            scheduled_end=task_end,
                            status=TaskStatus.SCHEDULED,
                            explanation=(
                                f"Assigned to {b_id} on corridor {block.corridor_id} ({block.traffic_density.value} traffic), "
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
                    if self.task_map[t].priority_band == PriorityBand.CRITICAL or self.task_map[t].severity == Severity.CRITICAL
                )
                val_crit_pen = sum(
                    (1 - solver.Value(is_scheduled[t])) * obj_weights.unscheduled_critical_penalty
                    for t in is_scheduled
                    if self.task_map[t].priority_band == PriorityBand.CRITICAL or self.task_map[t].severity == Severity.CRITICAL
                )
                val_club = sum(solver.Value(extra_var) * obj_weights.clubbing_bonus_per_extra_dept for b, extra_var in extra_depts_list)
                val_b_hour = sum(solver.Value(block_used[b]) * int(round(self.block_map[b].duration_hours * obj_weights.block_usage_penalty_per_hour)) for b in block_used)
                val_train = sum(solver.Value(block_used[b]) * int(round(block_train_disruption[b] * obj_weights.train_disruption_penalty_multiplier / 10.0)) for b in block_used)
                val_goods = sum(solver.Value(block_used[b]) * (block_goods_cost[b] * obj_weights.goods_traffic_penalty_multiplier) for b in block_used)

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
            time_limit_seconds=solver_settings.time_limit_seconds,
        )

        dummy_metrics = PlanMetrics(
            total_tasks=len(self.tasks),
            scheduled_tasks_count=len(scheduled_tasks),
            unscheduled_tasks_count=len(unscheduled_tasks),
            total_critical_tasks=sum(1 for t in self.tasks if t.priority_band == PriorityBand.CRITICAL or t.severity == Severity.CRITICAL),
            critical_tasks_completed=0,
            total_priority_score=sum(t.priority_score or 0.0 for t in self.tasks),
            completed_priority_score=0.0,
            priority_score_completion_pct=0.0,
            blocks_used_count=len(blocks_used),
            total_block_hours=sum(self.block_map[b_id].duration_hours for b_id in blocks_used),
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

        return BlockPlan(
            plan_id=f"PLAN-OPT-{uuid.uuid4().hex[:6].upper()}",
            horizon=horizon,
            generated_at=datetime.now(),
            scheduled_tasks=scheduled_tasks,
            unscheduled_tasks=unscheduled_tasks,
            blocks_used=blocks_used,
            metrics=dummy_metrics,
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
