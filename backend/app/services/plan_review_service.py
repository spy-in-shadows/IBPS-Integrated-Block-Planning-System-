"""
Plan Review Service - the planner's review, adjustment and approval step.

A plan moves DRAFT -> REVIEWED -> APPROVED (or REJECTED). While it is a DRAFT the
planner can pin a task to a block, unpin it, or move it to another block. A move is
only applied when the target block passes the same checks the optimizer enforces:
the candidate-model feasibility checks (corridor, department, duration, time window,
crew per task, safety, premium trains, track section) plus the plan-level checks (task
slots, crew working at the same time, incompatible tasks, precedence). A moved task is
placed at the earliest time inside the block where its crew fits next to the tasks
already there. Re-optimising a plan solves it again with
every pin as a hard constraint and stores the result as a new DRAFT plan version.

Plans with flexible block timing (`plan.block_timing == "flexible"`) are checked the
way the optimiser built them: a block window only has to hold a traffic gap without
priority-1 trains, and a moved task goes inside the block's chosen possession if it
fits there, else the possession is widened (on the slot grid, inside the same traffic
gap) to take it. Re-optimising keeps the source plan's block timing mode.

Every action is written to the plan's audit log (who, what, when, before/after),
and the changed plan is saved to the database (``StateService.save_plan``).
"""

from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple, Union

from app.core.clock import now_ist
from app.domain.enums import PlanStatus, SolverStatus, TaskStatus
from app.domain.lines import track_clashes
from app.config import BLOCK_TIMING_FIXED, BLOCK_TIMING_FLEXIBLE
from app.domain.models import (
    BlockPlan,
    BlockWindow,
    CandidateEvaluation,
    ChosenBlockWindow,
    MaintenanceTask,
    PlanAuditEntry,
    ScheduledTask,
)
from app.metrics.evaluator import MetricsEvaluator
from app.optimization.block_timing import Placed
from app.optimization.candidate_model import CandidateModel
from app.optimization.resources import ResourceIndex, ResourceTimeline, abs_minute, earliest_feasible_start
from app.optimization.optimizer import BlockPlanOptimizer
from app.schemas.plans import FeasibleBlockOption, PlanResponse
from app.services.plan_service import PlanService, PlanServiceError, plan_blocks
from app.services.state_service import StateService, get_state


# Allowed status transitions. APPROVED is final: an approved plan is read-only.
ALLOWED_TRANSITIONS: Dict[PlanStatus, List[PlanStatus]] = {
    PlanStatus.DRAFT: [PlanStatus.REVIEWED, PlanStatus.REJECTED],
    PlanStatus.REVIEWED: [PlanStatus.APPROVED, PlanStatus.REJECTED, PlanStatus.DRAFT],
    PlanStatus.REJECTED: [PlanStatus.DRAFT],
    PlanStatus.APPROVED: [],
}

MANUAL_EDIT_WARNING = (
    "Adjusted by the planner after the solve: solver status, objective value and objective "
    "breakdown describe the original solver output; metrics are recomputed for the edited plan."
)


class PlanReviewError(PlanServiceError):
    """A review action that cannot be applied. Routes turn it into an HTTP error."""


def _now() -> datetime:
    return now_ist()


def _plan_type(plan: BlockPlan) -> str:
    return "baseline" if plan.plan_id.startswith("PLAN-BASELINE") else "optimized"


def _get_plan(state: StateService, plan_id: str) -> BlockPlan:
    plan = state.get_plan_by_id(plan_id)
    if plan is None:
        raise PlanReviewError(404, f"Plan '{plan_id}' not found.")
    return plan


def _require_draft(plan: BlockPlan) -> None:
    if plan.status != PlanStatus.DRAFT:
        raise PlanReviewError(
            409,
            f"Plan '{plan.plan_id}' is {plan.status.value}; pins and moves are only allowed on a DRAFT plan.",
        )


def _task_map(state: StateService, plan: BlockPlan) -> Dict[str, MaintenanceTask]:
    return {t.task_id: t for t in state.get_tasks_for_plan(plan.plan_id)}


def _block_map(state: StateService) -> Dict[str, BlockWindow]:
    return {b.block_id: b for b in state.blocks}


def _require_task(tasks: Dict[str, MaintenanceTask], plan: BlockPlan, task_id: str) -> MaintenanceTask:
    task = tasks.get(task_id)
    if task is None:
        raise PlanReviewError(404, f"Task '{task_id}' is not part of plan '{plan.plan_id}'.")
    return task


def _require_block(blocks: Dict[str, BlockWindow], block_id: str) -> BlockWindow:
    block = blocks.get(block_id)
    if block is None:
        raise PlanReviewError(404, f"Block '{block_id}' not found.")
    return block


def _current_block(plan: BlockPlan, task_id: str) -> Optional[str]:
    for st in plan.scheduled_tasks:
        if st.task_id == task_id:
            return st.block_id
    return None


def _audit(
    plan: BlockPlan,
    actor: str,
    action: str,
    task_id: Optional[str] = None,
    before: Optional[dict] = None,
    after: Optional[dict] = None,
    note: Optional[str] = None,
) -> None:
    plan.audit_log.append(
        PlanAuditEntry(
            timestamp=_now(),
            actor=actor,
            action=action,
            task_id=task_id,
            before=before or {},
            after=after or {},
            note=note,
        )
    )


def _block_timeline(
    plan: BlockPlan, block: BlockWindow, tasks: Dict[str, MaintenanceTask], exclude_task_id: str
) -> List[Placed]:
    """(start_min, end_min, crew) of the tasks in `block`, other than `exclude_task_id`."""
    timeline: List[Placed] = []
    for st in plan.scheduled_tasks:
        if st.block_id != block.block_id or st.task_id == exclude_task_id or st.task_id not in tasks:
            continue
        start = int((st.scheduled_start - block.start_time).total_seconds() // 60)
        end = int((st.scheduled_end - block.start_time).total_seconds() // 60)
        timeline.append((start, end, tasks[st.task_id].crew_required))
    return timeline


class PlacementContext:
    """Candidate checks and task placement for one plan, in the plan's block timing mode."""

    def __init__(
        self,
        state: StateService,
        plan: BlockPlan,
        tasks: Dict[str, MaintenanceTask],
        candidate_model: Optional[CandidateModel] = None,
    ):
        self.flexible = plan.block_timing == BLOCK_TIMING_FLEXIBLE
        task_list = list(tasks.values())
        # Crew pools and machines across all blocks (P28): a moved task must also find its
        # depot's gangs and its machines free at the time it is placed.
        self.resources = getattr(state, "resources", None)
        self.resource_index = ResourceIndex(self.resources, task_list)
        # Blocks that would close the same section and line at the same time.
        self.track_clashes = track_clashes(state.blocks)
        self._candidate_model = candidate_model or CandidateModel(task_list, state.blocks, state.trains, state.goods)
        self._optimizer = (
            BlockPlanOptimizer(task_list, state.blocks, state.trains, state.goods, resources=self.resources)
            if self.flexible else None
        )

    def evaluate_pair(self, task: MaintenanceTask, block: BlockWindow) -> CandidateEvaluation:
        if self._optimizer is not None:
            return self._optimizer.evaluate_flexible_pair(task, block)
        return self._candidate_model.evaluate_pair(task, block)

    def longest_fit_minutes(self, block: BlockWindow) -> int:
        """Longest task the block can hold: its window, or its longest traffic gap if flexible."""
        if self._optimizer is not None:
            grid = self._optimizer.slot_grids()[block.block_id]
            return grid.max_gap_slots * grid.slot_minutes
        return block.duration_minutes

    def resource_timeline(self, plan: BlockPlan, task: MaintenanceTask) -> Optional[ResourceTimeline]:
        """Pool and machine uses of every other task in the plan (None without resources)."""
        if not self.resource_index.enabled:
            return None
        timeline = ResourceTimeline(self.resource_index)
        for st in plan.scheduled_tasks:
            if st.task_id == task.task_id:
                continue
            duration = int((st.scheduled_end - st.scheduled_start).total_seconds() // 60)
            timeline.add(st.task_id, st.block_id, abs_minute(st.scheduled_start), duration)
        return timeline

    def place(
        self,
        plan: BlockPlan,
        task: MaintenanceTask,
        block: BlockWindow,
        tasks: Dict[str, MaintenanceTask],
        use_resources: bool = True,
    ) -> Optional[Tuple[datetime, Optional[ChosenBlockWindow]]]:
        """Where `task` would start in `block`, and the block's possession afterwards.

        Fixed plans: earliest crew fit in the whole window (possession None = whole window).
        Flexible plans: earliest fit inside the current possession; otherwise the earliest
        fit in the traffic gap holding it (any gap if the block is unused), with the
        possession widened on the slot grid to cover the task and kept at least the
        minimum block length. None when the task fits nowhere.
        """
        resource_timeline = self.resource_timeline(plan, task) if use_resources else None
        if self._optimizer is None:
            start_min = earliest_feasible_start(
                _block_timeline(plan, block, tasks, task.task_id),
                task.estimated_duration_min, task.crew_required, block.resource_capacity,
                block.duration_minutes, abs_minute(block.start_time), resource_timeline, task.task_id,
            )
            if start_min is None:
                return None
            return block.start_time + timedelta(minutes=start_min), None

        grid = self._optimizer.slot_grids()[block.block_id]
        slot = grid.slot_minutes
        min_minutes = -(-self._optimizer.config.block_timing.min_block_minutes // slot) * slot

        def rel(dt: datetime) -> int:
            return int((dt - grid.grid_start).total_seconds() // 60)

        timeline: List[Placed] = [
            (rel(st.scheduled_start), rel(st.scheduled_end), tasks[st.task_id].crew_required)
            for st in plan.scheduled_tasks
            if st.block_id == block.block_id and st.task_id != task.task_id and st.task_id in tasks
        ]
        current = plan.block_windows.get(block.block_id) if timeline else None
        duration, crew, capacity = task.estimated_duration_min, task.crew_required, block.resource_capacity

        if current is not None:
            ws, we = rel(current.start_time), rel(current.end_time)
            start = earliest_feasible_start(
                timeline, duration, crew, capacity, we, abs_minute(grid.grid_start), resource_timeline,
                task.task_id, not_before=ws,
            )
            if start is not None:
                return grid.grid_start + timedelta(minutes=start), current

        for gap_start, gap_end in grid.gaps:
            gs, ge = gap_start * slot, gap_end * slot
            if current is not None and not (gs <= ws and we <= ge):
                continue
            start = earliest_feasible_start(
                timeline, duration, crew, capacity, ge, abs_minute(grid.grid_start), resource_timeline,
                task.task_id, not_before=gs,
            )
            if start is None:
                continue
            lo, hi = start, start + duration
            if current is not None:
                lo, hi = min(lo, ws), max(hi, we)
            lo = (lo // slot) * slot
            hi = -(-hi // slot) * slot
            if hi - lo < min_minutes:
                hi = min(ge, lo + min_minutes)
                lo = max(gs, hi - min_minutes)
            window = ChosenBlockWindow(
                block_id=block.block_id,
                start_time=grid.grid_start + timedelta(minutes=lo),
                end_time=grid.grid_start + timedelta(minutes=hi),
            )
            return grid.grid_start + timedelta(minutes=start), window
        return None


def check_assignment(
    state: StateService,
    plan: BlockPlan,
    task: MaintenanceTask,
    block: BlockWindow,
    tasks: Dict[str, MaintenanceTask],
    blocks: Dict[str, BlockWindow],
    context: Optional[Union[PlacementContext, CandidateModel]] = None,
) -> List[str]:
    """Reasons why `task` cannot be placed in `block` in this plan (empty list = allowed).

    The task's own current assignment is ignored, so this answers "what if it moved there".
    `context` may be a PlacementContext, or a CandidateModel to reuse for the pair checks.
    """
    if not isinstance(context, PlacementContext):
        context = PlacementContext(state, plan, tasks, candidate_model=context)
    evaluation = context.evaluate_pair(task, block)
    reasons = [] if evaluation.feasible else list(evaluation.reasons)

    # Planning horizon: the plan only covers blocks wholly inside [plan_start, horizon_end).
    if plan.plan_start is not None and plan.horizon_end is not None and not (
        plan.plan_start <= block.start_time and block.end_time <= plan.horizon_end
    ):
        reasons.append(
            f"OUTSIDE_HORIZON: Block '{block.block_id}' ({block.start_time} - {block.end_time}) is outside the "
            f"plan horizon {plan.plan_start} - {plan.horizon_end}"
        )
    # Rolling re-plans: frozen blocks keep exactly what the approved plan put in them.
    if block.block_id in plan.frozen_block_ids:
        reasons.append(
            f"FROZEN_BLOCK: Block '{block.block_id}' starts before {plan.frozen_until} and is frozen in this rolling re-plan"
        )
    current_block = _current_block(plan, task.task_id)
    if current_block is not None and current_block != block.block_id and current_block in plan.frozen_block_ids:
        reasons.append(
            f"TASK_FROZEN: Task '{task.task_id}' is in frozen block '{current_block}' and cannot be moved"
        )

    others = [
        st for st in plan.scheduled_tasks
        if st.block_id == block.block_id and st.task_id != task.task_id
    ]

    # Plan-level capacity checks (same as optimizer constraints 2 and 3).
    if len(others) + 1 > block.available_capacity:
        reasons.append(
            f"BLOCK_SLOTS_FULL: Block '{block.block_id}' already holds {len(others)} of "
            f"{block.available_capacity} task slots"
        )
    if (
        task.crew_required <= block.resource_capacity
        and task.estimated_duration_min <= context.longest_fit_minutes(block)
        and context.place(plan, task, block, tasks) is None
    ):
        where = "inside a traffic gap of" if context.flexible else "in"
        block_only = context.place(plan, task, block, tasks, use_resources=False)
        if block_only is None:
            reasons.append(
                f"CREW_CAPACITY_EXCEEDED: No {task.estimated_duration_min}-minute slot {where} block '{block.block_id}' "
                f"has {task.crew_required} crew free next to the tasks already there "
                f"(capacity {block.resource_capacity} at a time)"
            )
        else:
            # The block has room, but the task's depot gangs or machines are elsewhere
            # at every time it could work there (P28). Name them at the block-only time.
            timeline = context.resource_timeline(plan, task)
            clashes = timeline.clashes(task.task_id, abs_minute(block_only[0]), task.estimated_duration_min) if timeline else []
            reasons.append(
                f"RESOURCE_CLASH: No {task.estimated_duration_min}-minute slot {where} block '{block.block_id}' "
                f"has {task.task_id}'s crew pool gangs and machines free; at the earliest crew fit: "
                + ("; ".join(clashes) if clashes else "resources busy")
            )

    # The possession this move needs may not close track another used block already closes.
    clashing = context.track_clashes.get(block.block_id, set())
    used = {st.block_id for st in plan.scheduled_tasks if st.task_id != task.task_id} & clashing
    placement = context.place(plan, task, block, tasks) if used else None
    if placement is not None:
        window = placement[1] or block
        for other_id in sorted(used):
            other = plan.block_windows.get(other_id) or blocks[other_id]
            if window.start_time < other.end_time and other.start_time < window.end_time:
                reasons.append(
                    f"LINE_ALREADY_BLOCKED: Block '{other_id}' already closes this section and line "
                    f"{other.start_time.strftime('%H:%M')}-{other.end_time.strftime('%H:%M')}"
                )

    # Incompatible tasks may not share a block (constraint 5, either direction).
    for st in others:
        other = tasks.get(st.task_id)
        if other is None:
            continue
        if other.task_id in task.incompatible_tasks or task.task_id in other.incompatible_tasks:
            reasons.append(
                f"INCOMPATIBLE_TASK_IN_BLOCK: Task '{other.task_id}' in block '{block.block_id}' "
                f"cannot share a block with '{task.task_id}'"
            )

    # Precedence (constraint 4): predecessors scheduled and finished before this block starts,
    # and scheduled successors start after this block ends.
    assignment = {st.task_id: st.block_id for st in plan.scheduled_tasks if st.task_id != task.task_id}
    for pred_id in task.precedence:
        if pred_id not in tasks:
            continue
        pred_block_id = assignment.get(pred_id)
        if pred_block_id is None:
            reasons.append(f"PREDECESSOR_UNSCHEDULED: Predecessor '{pred_id}' is not scheduled in this plan")
            continue
        pred_block = blocks.get(pred_block_id)
        if pred_block is not None and block.start_time < pred_block.end_time:
            reasons.append(
                f"PRECEDENCE_VIOLATION: Predecessor '{pred_id}' in block '{pred_block_id}' ends "
                f"{pred_block.end_time} after block '{block.block_id}' starts {block.start_time}"
            )
    for succ in tasks.values():
        if task.task_id not in succ.precedence:
            continue
        succ_block_id = assignment.get(succ.task_id)
        succ_block = blocks.get(succ_block_id) if succ_block_id else None
        if succ_block is not None and succ_block.start_time < block.end_time:
            reasons.append(
                f"SUCCESSOR_CONFLICT: Successor '{succ.task_id}' in block '{succ_block_id}' starts "
                f"{succ_block.start_time} before block '{block.block_id}' ends {block.end_time}"
            )
    return reasons


def _apply_assignment(
    state: StateService,
    plan: BlockPlan,
    task: MaintenanceTask,
    block: BlockWindow,
    tasks: Dict[str, MaintenanceTask],
    explanation: str,
    context: Optional[PlacementContext] = None,
) -> None:
    """Put `task` in `block` and recompute the plan's metrics."""
    if context is None:
        context = PlacementContext(state, plan, tasks)
    placement = context.place(plan, task, block, tasks)
    if placement is None:  # check_assignment rejects this case; keep the block start as a fallback
        placement = (block.start_time, None)
    task_start, window = placement
    previous_block = _current_block(plan, task.task_id)
    plan.scheduled_tasks = [st for st in plan.scheduled_tasks if st.task_id != task.task_id]
    plan.scheduled_tasks.append(
        ScheduledTask(
            task_id=task.task_id,
            block_id=block.block_id,
            scheduled_start=task_start,
            scheduled_end=task_start + timedelta(minutes=task.estimated_duration_min),
            status=TaskStatus.SCHEDULED,
            explanation=explanation,
        )
    )
    if window is not None:
        plan.block_windows[block.block_id] = window
    if previous_block and not any(st.block_id == previous_block for st in plan.scheduled_tasks):
        plan.block_windows.pop(previous_block, None)  # block left empty: no possession
    evaluator = MetricsEvaluator(list(tasks.values()), plan_blocks(state, plan), state.trains, state.goods)
    evaluator.evaluate_plan(plan)  # also refreshes blocks_used and unscheduled_tasks
    if MANUAL_EDIT_WARNING not in plan.warnings:
        plan.warnings.append(MANUAL_EDIT_WARNING)


class PlanReviewService:
    @staticmethod
    def to_response(plan: BlockPlan) -> PlanResponse:
        return PlanService._to_plan_response(plan, _plan_type(plan))

    @staticmethod
    def get_plan(plan_id: str) -> PlanResponse:
        state = get_state()
        return PlanReviewService.to_response(_get_plan(state, plan_id))

    @staticmethod
    def feasible_blocks(plan_id: str, task_id: str) -> List[FeasibleBlockOption]:
        """Every block with the reasons a move of `task_id` there would be rejected."""
        state = get_state()
        plan = _get_plan(state, plan_id)
        tasks = _task_map(state, plan)
        task = _require_task(tasks, plan, task_id)
        blocks = _block_map(state)
        context = PlacementContext(state, plan, tasks)
        current = _current_block(plan, task_id)
        options = []
        for block in state.blocks:
            reasons = check_assignment(state, plan, task, block, tasks, blocks, context)
            options.append(
                FeasibleBlockOption(
                    block_id=block.block_id,
                    corridor_id=block.corridor_id,
                    line=block.line,
                    start_time=block.start_time,
                    end_time=block.end_time,
                    feasible=not reasons,
                    is_current=block.block_id == current,
                    reasons=reasons,
                )
            )
        return options

    @staticmethod
    def move(plan_id: str, task_id: str, new_block_id: str, actor: str, note: Optional[str] = None) -> PlanResponse:
        state = get_state()
        with state._lock:
            plan = _get_plan(state, plan_id)
            _require_draft(plan)
            tasks = _task_map(state, plan)
            blocks = _block_map(state)
            task = _require_task(tasks, plan, task_id)
            block = _require_block(blocks, new_block_id)
            current = _current_block(plan, task_id)

            reasons: List[str] = []
            if current == new_block_id:
                reasons.append(f"ALREADY_IN_BLOCK: Task '{task_id}' is already in block '{new_block_id}'")
            pinned_to = plan.pinned_assignments.get(task_id)
            if pinned_to is not None:
                reasons.append(f"TASK_PINNED: Task '{task_id}' is pinned to block '{pinned_to}'; unpin it first")
            reasons += check_assignment(state, plan, task, block, tasks, blocks)
            if reasons:
                raise PlanReviewError(422, f"Move of task '{task_id}' to block '{new_block_id}' rejected.", reasons)

            _apply_assignment(
                state, plan, task, block, tasks,
                explanation=f"Moved by {actor} from {current or 'UNSCHEDULED'} to {new_block_id} during plan review.",
            )
            _audit(
                plan, actor, "MOVE", task_id,
                before={"block_id": current},
                after={"block_id": new_block_id},
                note=note,
            )
            state.save_plan(plan)
            return PlanReviewService.to_response(plan)

    @staticmethod
    def pin(
        plan_id: str, task_id: str, block_id: Optional[str], actor: str, note: Optional[str] = None
    ) -> PlanResponse:
        state = get_state()
        with state._lock:
            plan = _get_plan(state, plan_id)
            _require_draft(plan)
            tasks = _task_map(state, plan)
            blocks = _block_map(state)
            task = _require_task(tasks, plan, task_id)
            current = _current_block(plan, task_id)
            target = block_id or current
            if target is None:
                raise PlanReviewError(
                    422,
                    f"Task '{task_id}' is not scheduled; give a block_id to pin it.",
                    [f"TASK_NOT_SCHEDULED: Task '{task_id}' has no block in plan '{plan_id}'"],
                )
            block = _require_block(blocks, target)
            previous_pin = plan.pinned_assignments.get(task_id)

            if target != current:
                # Pinning to another block places the task there: same checks as a move.
                reasons = check_assignment(state, plan, task, block, tasks, blocks)
                if reasons:
                    raise PlanReviewError(422, f"Pin of task '{task_id}' to block '{target}' rejected.", reasons)
                _apply_assignment(
                    state, plan, task, block, tasks,
                    explanation=f"Pinned by {actor} to {target} (moved from {current or 'UNSCHEDULED'}) during plan review.",
                )
            plan.pinned_assignments[task_id] = target
            _audit(
                plan, actor, "PIN", task_id,
                before={"block_id": current, "pinned_block_id": previous_pin},
                after={"block_id": target, "pinned_block_id": target},
                note=note,
            )
            state.save_plan(plan)
            return PlanReviewService.to_response(plan)

    @staticmethod
    def unpin(plan_id: str, task_id: str, actor: str, note: Optional[str] = None) -> PlanResponse:
        state = get_state()
        with state._lock:
            plan = _get_plan(state, plan_id)
            _require_draft(plan)
            previous_pin = plan.pinned_assignments.get(task_id)
            if previous_pin is None:
                raise PlanReviewError(
                    422,
                    f"Task '{task_id}' is not pinned in plan '{plan_id}'.",
                    [f"TASK_NOT_PINNED: Task '{task_id}' has no pin"],
                )
            del plan.pinned_assignments[task_id]
            _audit(
                plan, actor, "UNPIN", task_id,
                before={"pinned_block_id": previous_pin},
                after={"pinned_block_id": None},
                note=note,
            )
            state.save_plan(plan)
            return PlanReviewService.to_response(plan)

    @staticmethod
    def set_status(plan_id: str, new_status: PlanStatus, actor: str, note: Optional[str] = None) -> PlanResponse:
        state = get_state()
        with state._lock:
            plan = _get_plan(state, plan_id)
            allowed = ALLOWED_TRANSITIONS[plan.status]
            if new_status not in allowed:
                allowed_txt = ", ".join(s.value for s in allowed) or "none (APPROVED is final)"
                raise PlanReviewError(
                    409,
                    f"Cannot change plan '{plan_id}' from {plan.status.value} to {new_status.value}. "
                    f"Allowed: {allowed_txt}.",
                )
            before = {"status": plan.status.value}
            plan.status = new_status
            plan.status_note = note
            if new_status == PlanStatus.APPROVED:
                plan.approved_by = actor
                plan.approved_at = _now()
            _audit(
                plan, actor, "STATUS_CHANGE",
                before=before,
                after={"status": new_status.value},
                note=note,
            )
            state.save_plan(plan)
            return PlanReviewService.to_response(plan)

    @staticmethod
    def reoptimize(plan_id: str, actor: str, note: Optional[str] = None) -> PlanResponse:
        """Solve the plan again with every pin as a hard constraint; store it as a new DRAFT version."""
        state = get_state()
        with state._lock:
            source = _get_plan(state, plan_id)
            if source.status == PlanStatus.APPROVED:
                raise PlanReviewError(409, f"Plan '{plan_id}' is APPROVED and read-only; it cannot be re-optimised.")
            tasks = list(state.get_tasks_for_plan(plan_id))
            task_map = {t.task_id: t for t in tasks}
            blocks = _block_map(state)
            pins = dict(source.pinned_assignments)
            hint = {st.task_id: st.block_id for st in source.scheduled_tasks}
            # Only blocks inside the plan's horizon; frozen blocks (rolling re-plans) are kept as they are.
            block_list, trains, goods = plan_blocks(state, source), list(state.trains), list(state.goods)
            resources = state.resources
            frozen_ids = list(source.frozen_block_ids)
            frozen_tasks = {st.task_id for st in source.scheduled_tasks if st.block_id in set(frozen_ids)}
            pins = {t: b for t, b in pins.items() if t not in frozen_tasks}
            source_snapshot = source.model_copy(deep=True)
            timing_mode = source.block_timing if source.block_timing in (
                BLOCK_TIMING_FIXED, BLOCK_TIMING_FLEXIBLE
            ) else BLOCK_TIMING_FIXED

        # Every pin must be a feasible candidate pair (in the plan's timing mode), or
        # CP-SAT has no solution.
        optimizer = BlockPlanOptimizer(tasks, block_list, trains, goods)
        evaluate_pair = (
            optimizer.evaluate_flexible_pair if timing_mode == BLOCK_TIMING_FLEXIBLE
            else optimizer.candidate_model.evaluate_pair
        )
        reasons: List[str] = []
        horizon_block_ids = {b.block_id for b in block_list}
        for t_id, b_id in pins.items():
            if t_id not in task_map or b_id not in blocks:
                reasons.append(f"UNKNOWN_PIN: Pin {t_id} -> {b_id} refers to a missing task or block")
                continue
            if b_id not in horizon_block_ids:
                reasons.append(f"PIN {t_id} -> {b_id}: OUTSIDE_HORIZON: block is outside the plan horizon")
                continue
            if b_id in frozen_ids:
                reasons.append(f"PIN {t_id} -> {b_id}: FROZEN_BLOCK: block is frozen in this rolling re-plan")
                continue
            evaluation = evaluate_pair(task_map[t_id], blocks[b_id])
            if not evaluation.feasible:
                reasons += [f"PIN {t_id} -> {b_id}: {r}" for r in evaluation.reasons]
        if reasons:
            raise PlanReviewError(422, "Pinned assignments are not feasible; unpin them and retry.", reasons)

        # Solve outside the workspace lock: it can take seconds on large datasets.
        new_plan = PlanService.solve_with_frozen(
            tasks, block_list, trains, goods, frozen_ids, source_snapshot,
            horizon=source.horizon,
            block_timing=timing_mode,
            enable_objective=True,
            hard_pins=pins,
            solution_hint=hint,
            # Keep the work slack the planner chose for the plan being re-optimised.
            work_slack_pct=source_snapshot.work_slack_pct,
            # ... and same-work mode, if the plan was made with it.
            work_floor=source_snapshot.work_floor,
            resources=resources,
        )
        new_plan.plan_start, new_plan.horizon_end = source_snapshot.plan_start, source_snapshot.horizon_end
        new_plan.rolled_from_plan_id = source_snapshot.rolled_from_plan_id
        new_plan.frozen_until = source_snapshot.frozen_until
        placed = {st.task_id: st.block_id for st in new_plan.scheduled_tasks}
        broken = [f"{t} -> {b}" for t, b in pins.items() if placed.get(t) != b]
        if new_plan.solver_status not in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE) or broken:
            raise PlanReviewError(
                422,
                "Re-optimisation found no plan that keeps every pin.",
                [f"SOLVER_STATUS: {new_plan.solver_status.value}"]
                + [f"PIN_NOT_HONOURED: {b}" for b in broken]
                + new_plan.warnings,
            )

        MetricsEvaluator(tasks, block_list, trains, goods).evaluate_plan(new_plan)

        with state._lock:
            root_id = source.plan_id.split("-REOPT-")[0]
            new_plan.plan_id = f"{root_id}-REOPT-{state.next_plan_sequence():02d}"
            new_plan.pinned_assignments = dict(source.pinned_assignments)
            new_plan.status = PlanStatus.DRAFT
            moved = sorted(t for t, b in placed.items() if hint.get(t) != b)
            summary_before = {
                "plan_id": source.plan_id,
                "scheduled_tasks_count": len(source.scheduled_tasks),
                "total_block_hours": round(source.metrics.total_block_hours, 2),
            }
            summary_after = {
                "plan_id": new_plan.plan_id,
                "scheduled_tasks_count": len(new_plan.scheduled_tasks),
                "total_block_hours": round(new_plan.metrics.total_block_hours, 2),
                "hard_pins": len(pins),
                "work_slack_pct": new_plan.work_slack_pct,
                "work_floor": new_plan.work_floor,
                "tasks_changed": moved,
            }
            _audit(new_plan, actor, "CREATED_BY_REOPTIMIZE", before=summary_before, after=summary_after, note=note)
            _audit(source, actor, "REOPTIMIZE", before=summary_before, after=summary_after, note=note)
            state.register_plan(new_plan, tasks=tasks, make_active=True)
            state.save_plan(source)
            return PlanReviewService.to_response(new_plan)

    @staticmethod
    def audit_log(plan_id: str) -> List[PlanAuditEntry]:
        state = get_state()
        return list(_get_plan(state, plan_id).audit_log)
