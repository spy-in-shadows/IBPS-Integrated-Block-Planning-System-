"""
Traffic gaps and 15-minute slot costs for flexible block timing.

In flexible mode the optimiser does not take a block window as a fixed possession.
The window is the envelope the division can grant; the solver picks when the
possession starts and how long it lasts inside it. That choice is limited by the
train timetable:

- A **traffic gap** is a period on a corridor's line with no priority-1 (premium)
  train running on it (P29: per line; a train on the other line does not close a
  gap of a single-line block, and a BOTH block sees the trains of both lines). Gaps
  are derived per corridor and line from the timetable over the corridor's
  planning horizon (earliest block start to latest block end), then cut to each
  block window and snapped inward to the slot grid. Only gaps at least
  `min_block_minutes` long can hold a possession.
- The window is split into slots of `slot_minutes` on the clock grid (00:00, 00:15,
  ...). A chosen possession is a run of whole slots inside one gap.
- For every slot the costs that depend on the chosen interval are precomputed: the
  lower-priority trains running in it (each disrupted train is penalised once) and the
  pro-rated goods-traffic cost of the forecast windows it overlaps.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Sequence, Tuple

from app.domain.enums import Line, TrafficDensity
from app.domain.lines import line_conflicts, train_hits_block
from app.domain.models import BlockWindow, GoodsForecast, TrainMovement

# Old per-forecast goods cost by density (as used for fixed windows), spread over the
# forecast window in flexible mode.
GOODS_DENSITY_COST = {TrafficDensity.HIGH: 30, TrafficDensity.MEDIUM: 15, TrafficDensity.LOW: 5}

Interval = Tuple[datetime, datetime]


def goods_density_cost(forecast: GoodsForecast) -> int:
    return GOODS_DENSITY_COST.get(forecast.traffic_density, 5)


def _minutes_since_midnight(dt: datetime) -> float:
    return dt.hour * 60 + dt.minute + dt.second / 60.0 + dt.microsecond / 60_000_000.0


def ceil_to_grid(dt: datetime, slot_minutes: int) -> datetime:
    """First grid point (multiple of slot_minutes after midnight) at or after `dt`."""
    day = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    minutes = _minutes_since_midnight(dt)
    slots = int(minutes // slot_minutes)
    if slots * slot_minutes < minutes:
        slots += 1
    return day + timedelta(minutes=slots * slot_minutes)


def floor_to_grid(dt: datetime, slot_minutes: int) -> datetime:
    """Last grid point at or before `dt`."""
    day = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    slots = int(_minutes_since_midnight(dt) // slot_minutes)
    return day + timedelta(minutes=slots * slot_minutes)


def premium_free_periods(
    trains: Iterable[TrainMovement],
    corridor_id: str,
    horizon_start: datetime,
    horizon_end: datetime,
    line: Line = Line.BOTH,
) -> List[Interval]:
    """Periods in [horizon_start, horizon_end) on `corridor_id` with no priority-1 train
    running on a line a block on `line` takes."""
    busy = sorted(
        (max(t.start_time, horizon_start), min(t.end_time, horizon_end))
        for t in trains
        if t.corridor_id == corridor_id
        and line_conflicts(t.direction, line)
        and t.operational_priority == 1
        and t.start_time < horizon_end
        and t.end_time > horizon_start
    )
    free: List[Interval] = []
    cursor = horizon_start
    for start, end in busy:
        if start > cursor:
            free.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < horizon_end:
        free.append((cursor, horizon_end))
    return free


def corridor_traffic_gaps(
    blocks: Iterable[BlockWindow], trains: Sequence[TrainMovement]
) -> Dict[Tuple[str, Line], List[Interval]]:
    """Premium-train-free periods per (corridor, block line) over the corridor's planning
    horizon (earliest block start to latest block end on that corridor), for every line
    a block of the corridor takes."""
    horizon: Dict[str, Interval] = {}
    lines: Dict[str, set] = {}
    for b in blocks:
        lo, hi = horizon.get(b.corridor_id, (b.start_time, b.end_time))
        horizon[b.corridor_id] = (min(lo, b.start_time), max(hi, b.end_time))
        lines.setdefault(b.corridor_id, set()).add(b.line)
    return {
        (corridor, line): premium_free_periods(trains, corridor, start, end, line)
        for corridor, (start, end) in sorted(horizon.items())
        for line in sorted(lines[corridor], key=lambda l: l.value)
    }


@dataclass
class BlockSlotGrid:
    """Slot grid of one block window and the per-slot costs of using each slot."""

    block_id: str
    grid_start: datetime  # start of slot 0 (first grid point inside the window)
    slot_minutes: int
    n_slots: int
    offset_minutes: int  # grid_start - block.start_time, in minutes
    allowed: List[bool]  # slot lies inside a traffic gap of at least the minimum length
    gaps: List[Tuple[int, int]]  # [first_slot, end_slot) of each usable gap
    train_slots: Dict[int, List[int]] = field(default_factory=dict)  # train index -> slots it touches
    goods_cost: List[float] = field(default_factory=list)  # pro-rated goods cost per slot (unscaled)

    @property
    def max_gap_slots(self) -> int:
        return max((e - s for s, e in self.gaps), default=0)

    def slot_time(self, slot: int) -> datetime:
        return self.grid_start + timedelta(minutes=slot * self.slot_minutes)

    def gap_windows(self) -> List[Interval]:
        return [(self.slot_time(s), self.slot_time(e)) for s, e in self.gaps]

    @property
    def hull(self) -> Interval:
        """Earliest gap start to latest gap end (the span a possession can lie in)."""
        if not self.gaps:
            return (self.grid_start, self.grid_start)
        return (self.slot_time(self.gaps[0][0]), self.slot_time(self.gaps[-1][1]))


def build_block_slot_grid(
    block: BlockWindow,
    trains: Sequence[TrainMovement],
    goods: Sequence[GoodsForecast],
    corridor_gaps: Dict[Tuple[str, Line], List[Interval]],
    slot_minutes: int = 15,
    min_block_minutes: int = 60,
) -> BlockSlotGrid:
    """Slot grid, usable gaps and per-slot costs of `block`.

    `trains` is indexed by position: `train_slots` maps a train's index in `trains`
    to the slots of this block it overlaps (priority-1 trains never appear: their
    slots are outside every gap).
    """
    grid_start = ceil_to_grid(block.start_time, slot_minutes)
    grid_end = floor_to_grid(block.end_time, slot_minutes)
    n_slots = max(0, int((grid_end - grid_start).total_seconds() // 60) // slot_minutes)
    offset = int((grid_start - block.start_time).total_seconds() // 60)
    min_slots = max(1, -(-min_block_minutes // slot_minutes))

    def slot_bounds(i: int) -> Interval:
        s = grid_start + timedelta(minutes=i * slot_minutes)
        return s, s + timedelta(minutes=slot_minutes)

    # A slot is free when it lies entirely inside one premium-free period of the block's
    # corridor and line.
    free_periods = corridor_gaps.get((block.corridor_id, block.line))
    if free_periods is None:
        free_periods = premium_free_periods(trains, block.corridor_id, block.start_time, block.end_time, block.line)
    free = []
    for i in range(n_slots):
        s, e = slot_bounds(i)
        free.append(any(fs <= s and e <= fe for fs, fe in free_periods))

    gaps: List[Tuple[int, int]] = []
    i = 0
    while i < n_slots:
        if not free[i]:
            i += 1
            continue
        j = i
        while j < n_slots and free[j]:
            j += 1
        if j - i >= min_slots:
            gaps.append((i, j))
        i = j
    allowed = [False] * n_slots
    for s, e in gaps:
        for k in range(s, e):
            allowed[k] = True

    train_slots: Dict[int, List[int]] = {}
    for idx, trn in enumerate(trains):
        if not train_hits_block(trn, block) or trn.operational_priority == 1:
            continue
        touched = [
            k for k in range(n_slots)
            if allowed[k] and max(slot_bounds(k)[0], trn.start_time) < min(slot_bounds(k)[1], trn.end_time)
        ]
        if touched:
            train_slots[idx] = touched

    goods_cost = [0.0] * n_slots
    for gf in goods:
        if gf.corridor_id != block.corridor_id:
            continue
        window_min = (gf.end_time - gf.start_time).total_seconds() / 60.0
        if window_min <= 0:
            continue
        for k in range(n_slots):
            s, e = slot_bounds(k)
            overlap = (min(e, gf.end_time) - max(s, gf.start_time)).total_seconds() / 60.0
            if overlap > 0:
                goods_cost[k] += goods_density_cost(gf) * overlap / window_min

    return BlockSlotGrid(
        block_id=block.block_id,
        grid_start=grid_start,
        slot_minutes=slot_minutes,
        n_slots=n_slots,
        offset_minutes=offset,
        allowed=allowed,
        gaps=gaps,
        train_slots=train_slots,
        goods_cost=goods_cost,
    )
