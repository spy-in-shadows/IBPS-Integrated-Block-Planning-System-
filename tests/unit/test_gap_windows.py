"""
P30: block windows from the gaps in a real section timetable (backend/app/data/gap_windows.py).

These tests check the rule itself on the KYN-KJT section file; they solve no plan.
"""

from datetime import timedelta

from app.data import gap_windows as gw
from app.data.generator import ist_datetime
from app.data.sections import load_section
from app.domain.enums import Line

START = ist_datetime(2026, 9, 1)
DAYS = 7


def _windows():
    return gw.timetable_gap_windows(load_section("KYN-KJT"), START, DAYS)


def test_rule_parameters_are_the_existing_grid_and_minimum_plus_one_clearance():
    from app.config import settings

    timing = settings.block_timing
    assert gw.SLOT_MINUTES == timing.slot_minutes
    assert gw.MIN_WINDOW_MINUTES == timing.min_block_minutes
    assert gw.CLEARANCE_MINUTES == 10


def test_no_window_has_a_train_or_its_clearance_on_its_line():
    section = load_section("KYN-KJT")
    busy = gw.line_occupations(section, START, DAYS)
    clearance = timedelta(minutes=gw.CLEARANCE_MINUTES)
    trains = section.train_movements(START - timedelta(days=1), DAYS + 2)
    for line, windows in _windows().items():
        lines = (Line.UP, Line.DN) if line == Line.BOTH else (line,)
        for start, end in windows:
            for l in lines:
                assert all(e <= start or s >= end for s, e in busy[l]), (line, start)
            for t in trains:
                t_line = Line.UP if t.direction.value == "UP" else Line.DN
                if t_line in lines:
                    assert t.end_time + clearance <= start or t.start_time - clearance >= end, (t.train_id, start)


def test_windows_are_on_the_grid_long_enough_and_inside_the_horizon():
    end = START + timedelta(days=DAYS)
    for windows in _windows().values():
        for start, stop in windows:
            assert START <= start < stop <= end
            assert stop - start >= timedelta(minutes=gw.MIN_WINDOW_MINUTES)
            for t in (start, stop):
                assert t.minute % gw.SLOT_MINUTES == 0 and t.second == 0


def test_windows_are_maximal_gaps():
    """A window cannot be widened by one grid step without meeting a train (or the horizon)."""
    section = load_section("KYN-KJT")
    busy = gw.line_occupations(section, START, DAYS)
    step = timedelta(minutes=gw.SLOT_MINUTES)
    end = START + timedelta(days=DAYS)
    for line, windows in _windows().items():
        occ = busy[Line.UP] + busy[Line.DN] if line == Line.BOTH else busy[line]
        for start, stop in windows:
            if start > START:
                assert any(s < start and e > start - step for s, e in occ), (line, start)
            if stop < end:
                assert any(s < stop + step and e > stop for s, e in occ), (line, stop)


def test_both_line_windows_only_where_the_ohe_is_common():
    section = load_section("KYN-KJT")
    assert section.ohe_common
    assert Line.BOTH in _windows()
    plain = section.model_copy(update={"ohe_common": False})
    assert Line.BOTH not in gw.timetable_gap_windows(plain, START, DAYS)


def test_free_periods_on_a_toy_timetable():
    t0 = START
    h = lambda x: t0 + timedelta(minutes=x)
    busy = [(h(0), h(70)), (h(100), h(200)), (h(212), h(300))]
    # Gaps: 70-100 (30 min: too short), 200-212 (too short), 300-480: snapped 300-480.
    assert gw._free_periods(busy, h(0), h(480)) == [(h(300), h(480))]
    # Inward snapping: a gap 07:05-08:20 becomes 07:15-08:15 (60 min, kept).
    assert gw._free_periods([(h(0), h(425)), (h(500), h(600))], h(0), h(600)) == [(h(435), h(495))]


def test_kyn_kjt_gives_the_windows_its_timetable_allows():
    """What the rule gives on the real KYN-KJT timetable (input data, not a plan result):
    a short UP-line gap around midnight, a DN-line gap of 1.5 h before dawn, and no hour
    in which both lines are clear, so no full traffic block for power-block work."""
    w = _windows()
    up, dn = w[Line.UP], w[Line.DN]
    assert w[Line.BOTH] == []
    assert len(dn) == DAYS
    assert all((e - s) == timedelta(minutes=90) and s.strftime("%H:%M") == "02:45" for s, e in dn)
    assert len(up) == DAYS
    assert up[0] == (START, START + timedelta(hours=1))  # the midnight gap, cut at the horizon start
    assert all(s.strftime("%H:%M") == "23:45" and e - s == timedelta(minutes=75) for s, e in up[1:])
