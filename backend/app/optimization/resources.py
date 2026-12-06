"""
Department crew pools and named machines across blocks and corridors (P28).

A block's `resource_capacity` limits the crew working inside one possession. The
resources here are shared by every block on every corridor:

- Crew pools (`CrewPool`): a department's gangs at one depot. A task of that department
  on a corridor the depot serves holds ceil(crew_required / gang_size) whole gangs while
  it works; at no moment may the pool's tasks hold more than `gangs` gangs.
- Machines (`Machine`): a task holds every machine in its `resource_requirements` while
  it works and for the machine's `buffer_minutes` afterwards (travel / turnaround), so
  two uses of one machine never overlap, wherever they are.

The CP-SAT model states these as AddCumulative / AddNoOverlap constraints
(app.optimization.optimizer). This module holds the same rules for code that places
tasks one at a time: the greedy baselines, the optimiser's reported start times, plan
checks in tests and the "why is this task unscheduled" diagnostics.

Times are whole minutes since the Unix epoch, so tasks in different blocks compare
directly. With `resources=None` nothing is constrained (data without pools or machines).
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.core.clock import IST
from app.domain.models import (
    BlockPlan,
    BlockWindow,
    ChosenBlockWindow,
    CrewPool,
    Machine,
    MaintenanceTask,
    ResourcePools,
    ScheduledTask,
)
from app.optimization.block_timing import Placed, crew_in_use


class UnknownMachineError(ValueError):
    """A task needs a machine that is not in the resource pools."""


def abs_minute(dt: datetime) -> int:
    """Whole minutes since the Unix epoch (timezone-aware datetimes compare across blocks)."""
    return int(dt.timestamp() // 60)


def unknown_machine_errors(tasks: Iterable[MaintenanceTask], resources: ResourcePools) -> List[str]:
    """One message per task that names a machine missing from `resources` (empty = all known)."""
    known = sorted(resources.machine_map())
    errors = []
    for task in tasks:
        missing = resources.unknown_machines(task)
        if missing:
            errors.append(
                f"Task '{task.task_id}' needs unknown machine(s) {', '.join(repr(m) for m in missing)}; "
                f"known machines: {', '.join(known) if known else 'none'}"
            )
    return errors


class ResourceIndex:
    """Which crew pool and which machines each task uses."""

    def __init__(self, resources: Optional[ResourcePools], tasks: Iterable[MaintenanceTask]):
        self.resources = resources
        self.enabled = resources is not None
        self.machines: Dict[str, Machine] = resources.machine_map() if resources else {}
        self._pool: Dict[str, Optional[CrewPool]] = {}
        self._gangs: Dict[str, int] = {}
        self._task_machines: Dict[str, List[Machine]] = {}
        for task in tasks:
            self.register(task)

    def register(self, task: MaintenanceTask) -> None:
        if not self.enabled:
            self._pool[task.task_id] = None
            self._gangs[task.task_id] = 0
            self._task_machines[task.task_id] = []
            return
        pool = self.resources.pool_for(task)
        self._pool[task.task_id] = pool
        self._gangs[task.task_id] = pool.gangs_needed(task.crew_required) if pool else 0
        missing = self.resources.unknown_machines(task)
        if missing:
            raise UnknownMachineError(unknown_machine_errors([task], self.resources)[0])
        # A machine listed twice is still one machine.
        self._task_machines[task.task_id] = [self.machines[m] for m in dict.fromkeys(task.resource_requirements)]

    def pool(self, task_id: str) -> Optional[CrewPool]:
        return self._pool.get(task_id)

    def gangs(self, task_id: str) -> int:
        return self._gangs.get(task_id, 0)

    def task_machines(self, task_id: str) -> List[Machine]:
        return self._task_machines.get(task_id, [])

    def uses_shared_resources(self, task_id: str) -> bool:
        return bool(self._pool.get(task_id)) or bool(self._task_machines.get(task_id))


@dataclass
class _Use:
    task_id: str
    block_id: str
    start: int
    end: int  # end of work (machine uses add the buffer on top)


@dataclass
class Clash:
    """A crew pool or machine a task cannot have at some time."""
    kind: str  # CREW_POOL_TOO_SMALL, CREW_POOL_CLASH or MACHINE_CLASH
    resource_id: str  # pool_id or machine_id
    holders: List[str]  # tasks holding it at that time
    message: str


def _hhmm(minute: int) -> str:
    return datetime.fromtimestamp(minute * 60, tz=IST).strftime("%d %b %H:%M")


@dataclass
class ResourceTimeline:
    """Uses of the crew pools and machines placed so far (absolute minutes)."""

    index: ResourceIndex
    pool_uses: Dict[str, List[Tuple[_Use, int]]] = field(default_factory=dict)  # pool_id -> (use, gangs)
    machine_uses: Dict[str, List[_Use]] = field(default_factory=dict)

    def add(self, task_id: str, block_id: str, start: int, duration: int) -> None:
        use = _Use(task_id, block_id, start, start + duration)
        pool = self.index.pool(task_id)
        if pool is not None:
            self.pool_uses.setdefault(pool.pool_id, []).append((use, self.index.gangs(task_id)))
        for machine in self.index.task_machines(task_id):
            self.machine_uses.setdefault(machine.machine_id, []).append(use)

    def clash_details(self, task_id: str, start: int, duration: int) -> List["Clash"]:
        """Resources the task cannot have in [start, start + duration), with the tasks
        holding them. Empty list = it fits."""
        if not self.index.enabled:
            return []
        end = start + duration
        out: List[Clash] = []
        pool = self.index.pool(task_id)
        need = self.index.gangs(task_id)
        if pool is not None:
            if need > pool.gangs:
                out.append(Clash(
                    "CREW_POOL_TOO_SMALL", pool.pool_id, [],
                    f"CREW_POOL_TOO_SMALL: needs {need} {pool.department.value} gang(s) of {pool.gang_size}; "
                    f"depot {pool.depot} (pool {pool.pool_id}) has {pool.gangs}",
                ))
            else:
                overlapping = [
                    (u, g) for u, g in self.pool_uses.get(pool.pool_id, []) if u.start < end and start < u.end
                ]
                placed = [(u.start, u.end, g) for u, g in overlapping]
                if overlapping and crew_in_use(placed, start, end) + need > pool.gangs:
                    overlapping.sort(key=lambda ug: (ug[0].start, ug[0].task_id))
                    holders = ", ".join(
                        f"{u.task_id} ({u.block_id} {_hhmm(u.start)}-{_hhmm(u.end)[-5:]}, {g} gang(s))"
                        for u, g in overlapping
                    )
                    out.append(Clash(
                        "CREW_POOL_CLASH", pool.pool_id, [u.task_id for u, _ in overlapping],
                        f"CREW_POOL_CLASH: {pool.department.value} gangs of depot {pool.depot} (pool {pool.pool_id}, "
                        f"{pool.gangs} gang(s)) are held by {holders}; this task needs {need}",
                    ))
        for machine in self.index.task_machines(task_id):
            buf = machine.buffer_minutes
            for u in self.machine_uses.get(machine.machine_id, []):
                # Each use holds the machine for [start, end + buffer).
                if u.start < end + buf and start < u.end + buf:
                    out.append(Clash(
                        "MACHINE_CLASH", machine.machine_id, [u.task_id],
                        f"MACHINE_CLASH: {machine.machine_id} ({machine.machine_type}) is held by {u.task_id} in "
                        f"{u.block_id} {_hhmm(u.start)}-{_hhmm(u.end)[-5:]} (+{buf} min travel/turnaround)",
                    ))
                    break
        return out

    def clashes(self, task_id: str, start: int, duration: int) -> List[str]:
        """Messages of `clash_details` (empty list = the task fits)."""
        return [c.message for c in self.clash_details(task_id, start, duration)]

    def release_points(self, task_id: str, after: int) -> Set[int]:
        """Times after `after` at which a resource the task needs becomes free again."""
        points: Set[int] = set()
        pool = self.index.pool(task_id)
        if pool is not None:
            points.update(u.end for u, _ in self.pool_uses.get(pool.pool_id, []) if u.end > after)
        for machine in self.index.task_machines(task_id):
            buf = machine.buffer_minutes
            points.update(u.end + buf for u in self.machine_uses.get(machine.machine_id, []) if u.end + buf > after)
        return points


def earliest_feasible_start(
    placed: Sequence[Placed],
    duration: int,
    crew: int,
    capacity: int,
    window_minutes: int,
    window_abs_start: int,
    timeline: Optional[ResourceTimeline],
    task_id: str,
    not_before: int = 0,
    not_after: Optional[int] = None,
) -> Optional[int]:
    """Earliest start (minutes from the window start) at which the task fits the block's
    crew limit (`placed`, `capacity`) and, with a timeline, its crew pool and machines.

    Fitness only improves when something ends (a task in the block, a pool use, a machine
    use plus its buffer), so the earliest fit is `not_before` or one of those ends.
    None if it never fits (by `not_after`, if given, and before the window ends).
    """
    if crew > capacity or duration > window_minutes:
        return None
    candidates = {not_before} | {e for _, e, _ in placed if e > not_before}
    if timeline is not None:
        candidates |= {p - window_abs_start for p in timeline.release_points(task_id, window_abs_start + not_before)}
    for start in sorted(candidates):
        if start < not_before:
            continue
        if start + duration > window_minutes or (not_after is not None and start > not_after):
            return None
        if crew_in_use(placed, start, start + duration) + crew > capacity:
            continue
        if timeline is not None and timeline.clashes(task_id, window_abs_start + start, duration):
            continue
        return start
    return None


@dataclass
class TimedTask:
    """A placed task: block, absolute start minute, duration and crew."""
    task_id: str
    block_id: str
    start: int
    duration: int
    crew: int


def resource_clashes(items: Sequence[TimedTask], index: ResourceIndex) -> List[Tuple[str, str, str]]:
    """Every pair of placed tasks that break a crew pool or machine rule.

    Returns (task_id, other_task_id, message) with the task that starts later first.
    A crew pool overload is reported against each task holding gangs at that moment.
    """
    if not index.enabled:
        return []
    out: List[Tuple[str, str, str]] = []
    timeline = ResourceTimeline(index)
    for item in sorted(items, key=lambda it: (it.start, it.task_id)):
        for clash in timeline.clash_details(item.task_id, item.start, item.duration):
            for other in clash.holders or [item.task_id]:
                out.append((item.task_id, other, clash.message))
        timeline.add(item.task_id, item.block_id, item.start, item.duration)
    return out


def plan_resource_clashes(
    plan: BlockPlan, tasks: Iterable[MaintenanceTask], resources: Optional[ResourcePools]
) -> List[Tuple[str, str, str]]:
    """Crew-pool and machine clashes among a plan's scheduled tasks (empty = none)."""
    task_map = {t.task_id: t for t in tasks}
    index = ResourceIndex(resources, [task_map[st.task_id] for st in plan.scheduled_tasks])
    items = [
        TimedTask(
            st.task_id, st.block_id, abs_minute(st.scheduled_start),
            int((st.scheduled_end - st.scheduled_start).total_seconds() // 60),
            task_map[st.task_id].crew_required,
        )
        for st in plan.scheduled_tasks
    ]
    return resource_clashes(items, index)


def explain_resource_blocking(
    scheduled_tasks: Sequence[ScheduledTask],
    block_windows: Dict[str, ChosenBlockWindow],
    tasks: Iterable[MaintenanceTask],
    blocks: Iterable[BlockWindow],
    resources: Optional[ResourcePools],
    candidate_blocks: Dict[str, List[str]],
    incompatible: Optional[Dict[str, Set[str]]] = None,
) -> Dict[str, List[str]]:
    """For each unscheduled task kept out only by crew pools or machines: the reasons.

    `candidate_blocks` maps an unscheduled task to the blocks that passed its candidate
    checks. In each such block, the task is tried against the plan as it stands: free
    task slots, no incompatible task, the block's crew limit inside its possession. If
    it fits there at some time when its pool and machines are free, nothing is
    reported for the task (it was left out for another reason, e.g. the objective or
    precedence). If in every block where the block's own rules leave room the pool or a
    machine is taken, the result names the resource and the task holding it, per block.
    """
    if resources is None:
        return {}
    task_map = {t.task_id: t for t in tasks}
    block_map = {b.block_id: b for b in blocks}
    incompatible = incompatible or {}
    index = ResourceIndex(resources, task_map.values())
    timeline = ResourceTimeline(index)
    per_block: Dict[str, List[Placed]] = {}
    in_block: Dict[str, Set[str]] = {}
    for st in scheduled_tasks:
        start = abs_minute(st.scheduled_start)
        duration = int((st.scheduled_end - st.scheduled_start).total_seconds() // 60)
        timeline.add(st.task_id, st.block_id, start, duration)
        block = block_map.get(st.block_id)
        if block is None:
            continue
        window_start = abs_minute(_possession(block_windows, block)[0])
        per_block.setdefault(st.block_id, []).append(
            (start - window_start, start - window_start + duration, task_map[st.task_id].crew_required)
        )
        in_block.setdefault(st.block_id, set()).add(st.task_id)

    out: Dict[str, List[str]] = {}
    scheduled = {st.task_id for st in scheduled_tasks}
    for t_id, block_ids in candidate_blocks.items():
        if t_id in scheduled or t_id not in task_map:
            continue
        task = task_map[t_id]
        if not index.uses_shared_resources(t_id):
            continue
        reasons: List[str] = []
        fits_somewhere = False
        for b_id in block_ids:
            block = block_map.get(b_id)
            if block is None:
                continue
            if len(in_block.get(b_id, ())) >= block.available_capacity:
                continue
            if in_block.get(b_id, set()) & (incompatible.get(t_id, set()) | set(task.incompatible_tasks)):
                continue
            w_start, w_end = _possession(block_windows, block)
            w_abs = abs_minute(w_start)
            length = int((w_end - w_start).total_seconds() // 60)
            placed = per_block.get(b_id, [])
            block_only = earliest_feasible_start(
                placed, task.estimated_duration_min, task.crew_required, block.resource_capacity,
                length, w_abs, None, t_id,
            )
            if block_only is None:
                continue
            with_resources = earliest_feasible_start(
                placed, task.estimated_duration_min, task.crew_required, block.resource_capacity,
                length, w_abs, timeline, t_id,
            )
            if with_resources is not None:
                fits_somewhere = True
                break
            clash = timeline.clashes(t_id, w_abs + block_only, task.estimated_duration_min)
            reasons.extend(f"RESOURCE_CLASH in {b_id}: {c}" for c in clash)
        if reasons and not fits_somewhere:
            out[t_id] = reasons
    return out


def explain_plan_resource_blocking(
    plan: BlockPlan,
    tasks: Iterable[MaintenanceTask],
    blocks: Iterable[BlockWindow],
    resources: Optional[ResourcePools],
    candidate_blocks: Dict[str, List[str]],
) -> Dict[str, List[str]]:
    """explain_resource_blocking for a finished plan (an IBPS or a baseline plan)."""
    return explain_resource_blocking(
        plan.scheduled_tasks, plan.block_windows, tasks, blocks, resources, candidate_blocks
    )


def _possession(block_windows: Dict[str, ChosenBlockWindow], block: BlockWindow) -> Tuple[datetime, datetime]:
    """The block's possession in the plan: the chosen window if any, else the whole window."""
    chosen = block_windows.get(block.block_id)
    if chosen is not None:
        return chosen.start_time, chosen.end_time
    return block.start_time, block.end_time
