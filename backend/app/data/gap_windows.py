"""
Block windows from the gaps in a real section timetable (P30).

One rule, fixed before any plan was solved with it (the commit that adds this module
solves nothing), turns a section's published train paths into the block windows the
division could grant. The windows are planning input, so IBPS and every greedy baseline
are given exactly the same ones:

1. Occupation. Every train path occupies its line on the section from its time at one
   end to its time at the other end (``RailSection.train_movements``), widened by
   ``CLEARANCE_MINUTES`` on each side: time for the train to clear and for the block to
   be granted and returned. The daily timetable is repeated from the day before the
   horizon to the day after it, so the horizon's edges are not mistaken for gaps.
2. Single-line windows. On each line (UP, DN), every period with no occupation, snapped
   inward to the ``SLOT_MINUTES`` clock grid, is a window if it lasts at least
   ``MIN_WINDOW_MINUTES``.
3. Full traffic blocks. Where the section's OHE is common to both lines, every period
   with no occupation on either line, snapped and filtered the same way, is also a
   window on BOTH lines (the only kind a power block there can use).
4. Horizon. Windows are cut to the planning horizon and filtered again by length.

``SLOT_MINUTES`` and ``MIN_WINDOW_MINUTES`` are the existing flexible-timing settings
(``block_timing.slot_minutes`` and ``block_timing.min_block_minutes`` in app/config.py);
``CLEARANCE_MINUTES`` is the rule's only new parameter. Nothing in the rule looks at
maintenance tasks, so it cannot be fitted to the work.
"""

from datetime import datetime, timedelta
from typing import Dict, List, Tuple

from app.data.sections import RailSection
from app.domain.enums import Direction, Line
from app.optimization.traffic_gaps import ceil_to_grid, floor_to_grid

CLEARANCE_MINUTES = 10
SLOT_MINUTES = 15
MIN_WINDOW_MINUTES = 60

Interval = Tuple[datetime, datetime]


def _merge(intervals: List[Interval]) -> List[Interval]:
    merged: List[Interval] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _free_periods(busy: List[Interval], start: datetime, end: datetime) -> List[Interval]:
    """Periods inside [start, end) not covered by `busy`, snapped inward to the grid,
    at least MIN_WINDOW_MINUTES long."""
    out: List[Interval] = []
    cursor = start
    for b_start, b_end in _merge(busy) + [(end, end)]:
        if b_start > cursor:
            lo = ceil_to_grid(cursor, SLOT_MINUTES)
            hi = floor_to_grid(min(b_start, end), SLOT_MINUTES)
            if hi - lo >= timedelta(minutes=MIN_WINDOW_MINUTES):
                out.append((lo, hi))
        cursor = max(cursor, b_end)
        if cursor >= end:
            break
    return out


def line_occupations(section: RailSection, start_day: datetime, days: int) -> Dict[Line, List[Interval]]:
    """Each line's train occupations (with clearance), merged, over the horizon plus one
    day either side."""
    clearance = timedelta(minutes=CLEARANCE_MINUTES)
    busy: Dict[Line, List[Interval]] = {Line.UP: [], Line.DN: []}
    for train in section.train_movements(start_day - timedelta(days=1), days + 2):
        line = Line.UP if train.direction == Direction.UP else Line.DN
        busy[line].append((train.start_time - clearance, train.end_time + clearance))
    return {line: _merge(intervals) for line, intervals in busy.items()}


def timetable_gap_windows(section: RailSection, start_day: datetime, days: int) -> Dict[Line, List[Interval]]:
    """The rule above: block windows per line (UP, DN, and BOTH where the OHE is common)
    inside [start_day, start_day + days)."""
    end = start_day + timedelta(days=days)
    busy = line_occupations(section, start_day, days)
    windows = {line: _free_periods(busy[line], start_day, end) for line in (Line.UP, Line.DN)}
    if section.ohe_common:
        windows[Line.BOTH] = _free_periods(busy[Line.UP] + busy[Line.DN], start_day, end)
    return windows
