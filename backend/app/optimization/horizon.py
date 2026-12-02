"""
Planning horizon - which blocks and tasks a plan covers.

A plan covers the window [plan_start, plan_start + horizon days): WEEKLY = 7 days,
MONTHLY = 30 days, as in the Rolling Block Programme. By default plan_start is
midnight of the day the earliest block starts.

- A block is in the horizon when its whole window lies inside it
  (plan_start <= block start and block end <= horizon end). Blocks that cross the
  horizon edge are left for a later plan, so a plan never possesses track outside it.
- A task is in the horizon when it can start before the horizon ends
  (earliest_start < horizon end). Tasks that only become workable later are left for
  a later plan. Overdue tasks (deadline before plan_start) stay in, so they show up
  as unscheduled instead of silently disappearing.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable, List, Optional

from app.core.clock import now_ist
from app.domain.enums import PlanHorizon
from app.domain.models import BlockWindow, MaintenanceTask

HORIZON_DAYS = {
    PlanHorizon.WEEKLY: 7,
    PlanHorizon.MONTHLY: 30,
}


def horizon_days(horizon: PlanHorizon) -> int:
    return HORIZON_DAYS[PlanHorizon(horizon)]


def default_plan_start(blocks: Iterable[BlockWindow]) -> datetime:
    """Midnight of the day the earliest block starts (today's midnight if there are no blocks)."""
    starts = [b.start_time for b in blocks]
    first = min(starts) if starts else now_ist()
    return first.replace(hour=0, minute=0, second=0, microsecond=0)


def block_in_window(block: BlockWindow, start: datetime, end: datetime) -> bool:
    return start <= block.start_time and block.end_time <= end


def task_in_window(task: MaintenanceTask, end: datetime) -> bool:
    return task.earliest_start < end


@dataclass
class HorizonScope:
    """The window a plan covers and the blocks and tasks inside it."""
    horizon: PlanHorizon
    start: datetime
    end: datetime
    tasks: List[MaintenanceTask]
    blocks: List[BlockWindow]


def scope_for_horizon(
    tasks: Iterable[MaintenanceTask],
    blocks: Iterable[BlockWindow],
    horizon: PlanHorizon,
    plan_start: Optional[datetime] = None,
) -> HorizonScope:
    """Blocks and tasks inside [plan_start, plan_start + horizon days), input order kept."""
    blocks = list(blocks)
    start = plan_start if plan_start is not None else default_plan_start(blocks)
    end = start + timedelta(days=horizon_days(horizon))
    return HorizonScope(
        horizon=PlanHorizon(horizon),
        start=start,
        end=end,
        tasks=[t for t in tasks if task_in_window(t, end)],
        blocks=[b for b in blocks if block_in_window(b, start, end)],
    )
