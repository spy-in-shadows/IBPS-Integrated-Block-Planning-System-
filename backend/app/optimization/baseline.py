"""
Greedy baseline schedulers (the comparison points for the CP-SAT optimiser).

Three strategies share one first-fit engine and differ only in the order tasks are
considered:

- ``siloed`` (default): departments plan one after another and independently,
  Engineering -> S&T -> TRD, each by priority. This is the fragmented practice IBPS
  replaces.
- ``priority_first``: one global queue over all departments, highest priority first.
- ``round_robin``: departments take turns (Engineering, S&T, TRD, Engineering, ...),
  each turn placing that department's next-highest-priority task.

Every task in turn goes into the earliest block (first-fit) where it fits. All three
follow the same hard rules as the optimiser: candidate checks (corridor, section,
department, time, safety, trains), task slots per block, the crew limit over time inside
a block (a task starts at the earliest minute its crew fits), incompatible tasks never
share a block (in either direction of the ``incompatible_tasks`` lists), two overlapping
blocks never close the same section and line (``track_clashes``), and precedence
(a successor goes in a block that starts no earlier than its predecessor's block ends),
and, given resource pools (P28), department crew pools and named machines across all
blocks and corridors (a task starts at the earliest minute where its block's crew limit,
its depot's gangs and its machines, with their travel/turnaround buffers, all allow).
A task whose predecessor has not been considered yet waits until it has been, so no
strategy loses a task merely because of the order it walks the queue in; a task whose
predecessor could not be scheduled stays unscheduled.

By default tasks of different departments share a block whenever they land in the same one.
``share_between_departments=False`` keeps each block for the department that took it first.

Trimmed possessions (P27): a greedy baseline possesses every used block for its whole
window. ``trim_possessions`` gives any baseline plan a variant that, like flexible IBPS,
ends a possession when its work is done: each used block is possessed from its first task
start to its last task end, snapped out to the slot grid, lengthened to the minimum
possession, and kept inside one traffic gap (``app.optimization.traffic_gaps``). Which
tasks go where, and when, does not change. Flexible IBPS is compared with these trimmed
baselines, so a possession saving is not just the saving from ending a block early.
"""

from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set
import uuid

from app.core.clock import now_ist
from app.domain.models import (
    MaintenanceTask,
    BlockWindow,
    TrainMovement,
    GoodsForecast,
    ScheduledTask,
    BlockPlan,
    PlanMetrics,
    ChosenBlockWindow,
    ResourcePools,
    is_critical,
)
from app.config import BLOCK_TIMING_TRIMMED, BlockTimingSettings
from app.domain.enums import Department, TaskStatus, SolverStatus, PlanHorizon
from app.optimization.block_timing import Placed
from app.optimization.candidate_model import CandidateModel
from app.optimization.resources import ResourceIndex, ResourceTimeline, abs_minute, earliest_feasible_start
from app.domain.lines import full_closures, is_single_line, line_share, track_clashes
from app.optimization.traffic_gaps import (
    Interval,
    build_block_slot_grid,
    ceil_to_grid,
    corridor_traffic_gaps,
    floor_to_grid,
)
from app.scoring.priority_engine import PriorityEngine

BASELINE_SILOED = "siloed"
BASELINE_PRIORITY_FIRST = "priority_first"
BASELINE_ROUND_ROBIN = "round_robin"

# Order matters: it is the tie-break when two baselines are equally strong on a KPI.
BASELINE_STRATEGIES = (BASELINE_SILOED, BASELINE_PRIORITY_FIRST, BASELINE_ROUND_ROBIN)

BASELINE_LABELS: Dict[str, str] = {
    BASELINE_SILOED: "Siloed departments (Engineering -> S&T -> TRD)",
    BASELINE_PRIORITY_FIRST: "Global priority-first greedy",
    BASELINE_ROUND_ROBIN: "Department round-robin greedy",
}

_PLAN_ID_PREFIX: Dict[str, str] = {
    BASELINE_SILOED: "PLAN-BASELINE",
    BASELINE_PRIORITY_FIRST: "PLAN-BASELINE-PRIORITY",
    BASELINE_ROUND_ROBIN: "PLAN-BASELINE-RR",
}

_WARNINGS: Dict[str, str] = {
    BASELINE_SILOED: "Generated using siloed greedy baseline scheduler without cross-department optimization.",
    BASELINE_PRIORITY_FIRST: "Generated using global priority-first greedy baseline (first-fit, all departments in one queue).",
    BASELINE_ROUND_ROBIN: "Generated using department round-robin greedy baseline (first-fit, departments take turns).",
}

DEPARTMENT_ORDER = (Department.ENGINEERING, Department.S_AND_T, Department.TRD)


def _priority_key(task: MaintenanceTask):
    # Ties keep input order (sorts are stable), as the original siloed baseline did.
    return (-(task.priority_score or 0), task.earliest_start)


def _department_rank(task: MaintenanceTask) -> int:
    try:
        return DEPARTMENT_ORDER.index(task.department)
    except ValueError:
        return len(DEPARTMENT_ORDER)


class BaselineScheduler:
    """Greedy first-fit baseline scheduler for benchmarking (see module docstring)."""

    def __init__(
        self,
        tasks: List[MaintenanceTask],
        blocks: List[BlockWindow],
        trains: List[TrainMovement],
        goods: List[GoodsForecast],
        strategy: str = BASELINE_SILOED,
        resources: Optional[ResourcePools] = None,
        share_between_departments: bool = True,
    ):
        if strategy not in BASELINE_STRATEGIES:
            raise ValueError(f"Unknown baseline strategy {strategy!r}; expected one of {BASELINE_STRATEGIES}")
        self.strategy = strategy
        self.share_between_departments = share_between_departments
        self.priority_engine = PriorityEngine()
        self.tasks = [t.model_copy(deep=True) for t in tasks]
        # Score tasks first so priority values are available
        self.priority_engine.score_all(self.tasks)

        self.blocks = sorted(blocks, key=lambda b: b.start_time)
        self.trains = trains
        self.goods = goods
        self.candidate_model = CandidateModel(self.tasks, self.blocks, self.trains, self.goods)
        # Crew pools and machines shared by all blocks (P28); the same rules as the optimiser.
        self.resources = resources
        self.resource_index = ResourceIndex(resources, self.tasks)

        # Symmetric incompatibility: A and B conflict if either lists the other.
        self.incompatible: Dict[str, Set[str]] = {t.task_id: set() for t in self.tasks}
        for t in self.tasks:
            for other in t.incompatible_tasks:
                if other == t.task_id:
                    continue
                self.incompatible[t.task_id].add(other)
                self.incompatible.setdefault(other, set()).add(t.task_id)

    # ------------------------------------------------------------------
    # Task order per strategy
    # ------------------------------------------------------------------

    def task_order(self) -> List[MaintenanceTask]:
        """The order in which the strategy considers tasks (before precedence waits)."""
        if self.strategy == BASELINE_PRIORITY_FIRST:
            return sorted(self.tasks, key=_priority_key)
        if self.strategy == BASELINE_ROUND_ROBIN:
            queues: Dict[int, List[MaintenanceTask]] = {}
            for t in sorted(self.tasks, key=_priority_key):
                queues.setdefault(_department_rank(t), []).append(t)
            ranks = sorted(queues)
            order: List[MaintenanceTask] = []
            turn = 0
            while any(queues[r] for r in ranks):
                q = queues[ranks[turn % len(ranks)]]
                if q:
                    order.append(q.pop(0))
                turn += 1
            return order
        # Siloed: department by department, priority inside each department.
        return sorted(self.tasks, key=lambda t: (_department_rank(t), _priority_key(t)))

    # ------------------------------------------------------------------
    # Greedy engine
    # ------------------------------------------------------------------

    def solve(self, horizon: PlanHorizon = PlanHorizon.WEEKLY) -> BlockPlan:
        """Place every task, in strategy order, into the earliest block where it fits."""
        scheduled_tasks: List[ScheduledTask] = []
        unscheduled_tasks: List[str] = []

        block_slots_used: Dict[str, int] = {b.block_id: 0 for b in self.blocks}
        # (start_min, end_min, crew) of the tasks already placed in each block
        block_timeline: Dict[str, List[Placed]] = {b.block_id: [] for b in self.blocks}
        block_tasks: Dict[str, Set[str]] = {b.block_id: set() for b in self.blocks}
        block_department: Dict[str, Department] = {}
        block_map = {b.block_id: b for b in self.blocks}
        task_ids = {t.task_id for t in self.tasks}
        track_taken_by = track_clashes(self.blocks)
        for_both_lines_work = full_closures(self.blocks, track_taken_by)

        # task_id -> end time of the block it was placed in (for precedence)
        completed_task_end_time: Dict[str, datetime] = {}
        processed: Set[str] = set()
        timeline = ResourceTimeline(self.resource_index) if self.resource_index.enabled else None
        explanation = f"Assigned by baseline greedy ({BASELINE_LABELS[self.strategy]}, first-fit) to {{block}}"

        def place(task: MaintenanceTask) -> None:
            processed.add(task.task_id)
            min_start_time = task.earliest_start
            for pred_id in task.precedence:
                if pred_id not in completed_task_end_time:
                    unscheduled_tasks.append(task.task_id)
                    return
                min_start_time = max(min_start_time, completed_task_end_time[pred_id])

            conflicts = self.incompatible.get(task.task_id, set())
            for block in self.blocks:
                if not self.candidate_model.evaluate_pair(task, block).feasible:
                    continue
                if block.start_time < min_start_time:
                    continue
                if block_slots_used[block.block_id] + 1 > block.available_capacity:
                    continue
                if conflicts & block_tasks[block.block_id]:
                    continue
                if (
                    not self.share_between_departments
                    and block_department.get(block.block_id, task.department) != task.department
                ):
                    continue
                # Both lines are closed only for a job that needs it; others may then share the block.
                if (
                    block.block_id in for_both_lines_work
                    and is_single_line(task.line)
                    and not block_tasks[block.block_id]
                ):
                    continue
                # The same section and line is already closed by another used block.
                if any(block_slots_used[other] for other in track_taken_by.get(block.block_id, ())):
                    continue
                placed = block_timeline[block.block_id]
                block_abs_start = abs_minute(block.start_time)
                # Earliest minute where the crew fits in the block and, across all
                # blocks, the task's crew pool has the gangs and its machines are free.
                start_min = earliest_feasible_start(
                    placed,
                    task.estimated_duration_min,
                    task.crew_required,
                    block.resource_capacity,
                    block.duration_minutes,
                    block_abs_start,
                    timeline,
                    task.task_id,
                )
                if start_min is None:
                    continue
                block_slots_used[block.block_id] += 1
                block_tasks[block.block_id].add(task.task_id)
                block_department.setdefault(block.block_id, task.department)
                end_min = start_min + task.estimated_duration_min
                placed.append((start_min, end_min, task.crew_required))
                if timeline is not None:
                    timeline.add(task.task_id, block.block_id, block_abs_start + start_min, task.estimated_duration_min)
                scheduled_tasks.append(ScheduledTask(
                    task_id=task.task_id,
                    block_id=block.block_id,
                    scheduled_start=block.start_time + timedelta(minutes=start_min),
                    scheduled_end=block.start_time + timedelta(minutes=end_min),
                    status=TaskStatus.SCHEDULED,
                    explanation=explanation.format(block=block.block_id),
                ))
                completed_task_end_time[task.task_id] = block.end_time
                return
            unscheduled_tasks.append(task.task_id)

        def ready(task: MaintenanceTask) -> bool:
            # Predecessors outside the task set can never be met; place() rejects them.
            return all(p in processed or p not in task_ids for p in task.precedence)

        waiting: List[MaintenanceTask] = []
        for task in self.task_order():
            if not ready(task):
                waiting.append(task)
                continue
            place(task)
            # Release waiting successors whose predecessors have now all been considered.
            released = True
            while released:
                released = False
                for w in list(waiting):
                    if ready(w):
                        waiting.remove(w)
                        place(w)
                        released = True
        # Anything still waiting is in a precedence cycle.
        unscheduled_tasks.extend(w.task_id for w in waiting)

        blocks_used = [b_id for b_id, count in block_slots_used.items() if count > 0]

        # Minimal temporary PlanMetrics (will be enriched via evaluator)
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
                block_map[b_id].duration_hours * line_share(block_map[b_id].line) for b_id in blocks_used
            ),
            train_conflicts_count=0,
            total_train_disruption_penalty=0.0,
            average_block_utilization_pct=0.0,
            multi_department_clubbed_blocks_count=0,
        )

        return BlockPlan(
            plan_id=f"{_PLAN_ID_PREFIX[self.strategy]}-{uuid.uuid4().hex[:6].upper()}",
            horizon=horizon,
            generated_at=now_ist(),
            scheduled_tasks=scheduled_tasks,
            unscheduled_tasks=unscheduled_tasks,
            blocks_used=blocks_used,
            metrics=dummy_metrics,
            warnings=[_WARNINGS[self.strategy]],
            solver_status=SolverStatus.FEASIBLE,
        )


def solve_all_baselines(
    tasks: List[MaintenanceTask],
    blocks: List[BlockWindow],
    trains: List[TrainMovement],
    goods: List[GoodsForecast],
    horizon: PlanHorizon = PlanHorizon.WEEKLY,
    strategies: Optional[List[str]] = None,
    resources: Optional[ResourcePools] = None,
) -> Dict[str, BlockPlan]:
    """One plan per baseline strategy, keyed by strategy name, in BASELINE_STRATEGIES order."""
    return {
        s: BaselineScheduler(tasks, blocks, trains, goods, strategy=s, resources=resources).solve(horizon=horizon)
        for s in (strategies or BASELINE_STRATEGIES)
    }


def trimmed_interval(
    task_span: Interval, gaps: List[Interval], min_block_minutes: int, slot_minutes: int
) -> Optional[Interval]:
    """Possession that covers `task_span` (first task start, last task end): the span snapped
    out to the slot grid, lengthened to `min_block_minutes` inside the same traffic gap, or
    None when no gap in `gaps` (usable gaps of the block, on the grid) holds the snapped span.
    """
    start = floor_to_grid(task_span[0], slot_minutes)
    end = ceil_to_grid(task_span[1], slot_minutes)
    min_len = timedelta(minutes=slot_minutes * max(1, -(-min_block_minutes // slot_minutes)))
    for gap_start, gap_end in gaps:
        if gap_start <= start and end <= gap_end:
            if end - start < min_len:
                end = min(gap_end, start + min_len)
                start = max(gap_start, end - min_len)
            return start, end
    return None


def trim_possessions(
    plan: BlockPlan,
    blocks: List[BlockWindow],
    trains: List[TrainMovement],
    timing: Optional[BlockTimingSettings] = None,
) -> BlockPlan:
    """Copy of a baseline plan in which each used block is possessed only around its tasks.

    The tasks, their blocks and their times are unchanged. For each used block the
    possession runs from its first task start to its last task end, snapped out to the
    `timing.slot_minutes` grid, lengthened to at least `timing.min_block_minutes` and
    inside one traffic gap of at least that length (the gaps flexible IBPS may use). A
    block whose snapped task span fits in no gap (a window off the grid, or shorter than
    the minimum possession) keeps its whole window; `trimmed_fallback_blocks` in
    `objective_breakdown` counts them. Metrics are not recomputed: run the evaluator.
    """
    timing = timing or BlockTimingSettings()
    block_map = {b.block_id: b for b in blocks}
    corridor_gaps = corridor_traffic_gaps(blocks, trains)
    spans: Dict[str, Interval] = {}
    for st in plan.scheduled_tasks:
        lo, hi = spans.get(st.block_id, (st.scheduled_start, st.scheduled_end))
        spans[st.block_id] = (min(lo, st.scheduled_start), max(hi, st.scheduled_end))

    windows: Dict[str, ChosenBlockWindow] = {}
    fallback = 0
    for block_id in sorted(spans):
        block = block_map[block_id]
        grid = build_block_slot_grid(
            block, trains, [], corridor_gaps,
            slot_minutes=timing.slot_minutes, min_block_minutes=timing.min_block_minutes,
        )
        chosen = trimmed_interval(spans[block_id], grid.gap_windows(), timing.min_block_minutes, timing.slot_minutes)
        if chosen is None:
            fallback += 1
            chosen = (block.start_time, block.end_time)
        windows[block_id] = ChosenBlockWindow(block_id=block_id, start_time=chosen[0], end_time=chosen[1])

    trimmed = plan.model_copy(deep=True)
    trimmed.plan_id = f"{plan.plan_id}-TRIM"
    trimmed.block_timing = BLOCK_TIMING_TRIMMED
    trimmed.block_windows = windows
    trimmed.objective_breakdown = {**(plan.objective_breakdown or {}), "trimmed_fallback_blocks": float(fallback)}
    trimmed.warnings = [
        *plan.warnings,
        f"Possessions trimmed to the tasks (first start to last end, {timing.slot_minutes}-minute grid, at least "
        f"{timing.min_block_minutes} min, inside a traffic gap); task placement unchanged.",
    ]
    return trimmed
