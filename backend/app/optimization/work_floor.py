"""
Same-work mode (P25): the work floor taken from the best greedy baseline.

With ``work_floor="best_baseline"`` the optimiser first runs the three greedy baselines
(siloed, priority-first, round-robin) on the same tasks and blocks, and derives three hard
floors from them:

- critical tasks done >= the most critical tasks any baseline does;
- priority-weighted fulfilment >= the most any baseline fulfils, measured in the integer
  units of the objective's priority term (round(priority_score x
  priority_completion_multiplier) per scheduled task);
- every critical task that all three baselines schedule stays scheduled.

Each floor is the best baseline value on that measure, so the floors may come from
different baselines. Pass 1 maximises the usual objective subject to the floors; pass 2
minimises block-hours subject to the same floors and every hard rule, with no floor on the
pass-1 objective and no slack on the floors themselves. The answer is the least track time
that buys at least the best greedy plan's work.
"""

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Tuple

from app.domain.models import BlockPlan, MaintenanceTask, is_critical


def priority_points(task: MaintenanceTask, multiplier: int) -> int:
    """Integer priority value of one scheduled task, exactly as the objective's term A scores it."""
    return int(round((task.priority_score or 50.0) * multiplier))


@dataclass(frozen=True)
class WorkFloor:
    """Hard work floors for the same-work solve, and where they came from."""

    min_critical: int
    min_priority_points: int
    keep_scheduled: Tuple[str, ...]
    best_baseline_block_hours: float
    # Per baseline: (critical tasks done, priority points, block-hours).
    baselines: Dict[str, Tuple[int, int, float]] = field(default_factory=dict)

    def as_breakdown(self) -> Dict[str, float]:
        """Entries for the plan's objective_breakdown."""
        return {
            "work_floor_critical_tasks": float(self.min_critical),
            "work_floor_priority_points": float(self.min_priority_points),
            "work_floor_kept_critical_tasks": float(len(self.keep_scheduled)),
            "best_baseline_block_hours": float(self.best_baseline_block_hours),
        }


def plan_block_hours(plan: BlockPlan, blocks: Mapping[str, object]) -> float:
    """Block-hours of a baseline plan (each used block possessed for its whole window),
    weighted by the share of the corridor each block takes (app.domain.lines.line_share)."""
    from app.domain.lines import line_share

    return sum(blocks[b_id].duration_hours * line_share(blocks[b_id].line) for b_id in plan.blocks_used)


def best_baseline_work_floor(
    task_map: Mapping[str, MaintenanceTask],
    block_map: Mapping[str, object],
    plans: Mapping[str, BlockPlan],
    multiplier: int,
) -> WorkFloor:
    """The floors of the module docstring, from the baseline plans keyed by strategy.

    ``task_map`` holds the tasks as the optimiser scored them, so the priority points match
    the optimiser's own objective term.
    """
    if not plans:
        raise ValueError("best_baseline_work_floor needs at least one baseline plan")
    per_plan: Dict[str, Tuple[int, int, float]] = {}
    critical_sets: List[set] = []
    for name, plan in plans.items():
        ids = [st.task_id for st in plan.scheduled_tasks if st.task_id in task_map]
        critical = {t for t in ids if is_critical(task_map[t])}
        points = sum(priority_points(task_map[t], multiplier) for t in ids)
        per_plan[name] = (len(critical), points, plan_block_hours(plan, block_map))
        critical_sets.append(critical)
    always = set.intersection(*critical_sets)
    return WorkFloor(
        min_critical=max(v[0] for v in per_plan.values()),
        min_priority_points=max(v[1] for v in per_plan.values()),
        keep_scheduled=tuple(t for t in task_map if t in always),
        best_baseline_block_hours=min(v[2] for v in per_plan.values()),
        baselines=per_plan,
    )


def scheduled_work(task_map: Mapping[str, MaintenanceTask], scheduled_ids: Iterable[str], multiplier: int) -> Tuple[int, int]:
    """(critical tasks done, priority points) of a set of scheduled task ids."""
    ids = [t for t in scheduled_ids if t in task_map]
    return (
        sum(1 for t in ids if is_critical(task_map[t])),
        sum(priority_points(task_map[t], multiplier) for t in ids),
    )
