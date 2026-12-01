"""
Task timing inside a block window.

A block is a time window; each task in it works for its estimated duration and holds
its crew for that time. The crew working at the same moment may not exceed the
block's resource_capacity (a cumulative resource). These helpers place tasks in time
for the greedy baseline, the planner review checks and the optimiser's reported
start times. Times are whole minutes from the block start.
"""

from typing import Dict, List, Optional, Sequence, Tuple

# (start_min, end_min, crew) of a task already placed in the block
Placed = Tuple[int, int, int]


def crew_in_use(placed: Sequence[Placed], start: int, end: int) -> int:
    """Highest crew in use at any moment in [start, end)."""
    # Usage only rises when a task starts, so check `start` and every start inside the range.
    points = [start] + [s for s, _, _ in placed if start < s < end]
    return max(sum(c for s, e, c in placed if s <= t < e) for t in points)


def earliest_start(
    placed: Sequence[Placed],
    duration: int,
    crew: int,
    capacity: int,
    block_minutes: int,
    not_before: int = 0,
) -> Optional[int]:
    """Earliest start (minutes from block start) at which a task of `duration` minutes and
    `crew` crew fits under `capacity` and ends by `block_minutes`; None if it never fits.
    """
    if crew > capacity or duration > block_minutes:
        return None
    # Crew use only drops when a task ends, so the earliest fit is at `not_before` or at an end.
    candidates = sorted({not_before} | {e for _, e, _ in placed if e > not_before})
    for start in candidates:
        if start + duration > block_minutes:
            return None
        if crew_in_use(placed, start, start + duration) + crew <= capacity:
            return start
    return None


def left_shift(
    items: Sequence[Tuple[str, int, int, int]],
    capacity: int,
    block_minutes: int,
) -> Dict[str, int]:
    """Move each task as early as it can go, keeping the crew limit.

    `items` holds (task_id, start, duration, crew) of a feasible schedule. Tasks are
    re-placed in order of their given start, each at its earliest fit next to the tasks
    already re-placed. No task moves later (the tasks before it only moved earlier), so
    the result stays feasible. Returns task_id -> new start.
    """
    placed: List[Placed] = []
    starts: Dict[str, int] = {}
    for task_id, start, duration, crew in sorted(items, key=lambda it: (it[1], it[0])):
        new_start = earliest_start(placed, duration, crew, capacity, block_minutes)
        if new_start is None or new_start > start:
            new_start = start  # cannot happen for a feasible input; keep the given time
        placed.append((new_start, new_start + duration, crew))
        starts[task_id] = new_start
    return starts
