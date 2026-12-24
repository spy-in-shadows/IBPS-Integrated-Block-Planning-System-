"""The Durg-Nagpur week: real windows read correctly, made-up jobs consistent, and no planner
closes one line twice at the same time."""

from datetime import timedelta

import pytest

from app.config import AppConfig, SolverSettings
from app.core.clock import ist_datetime
from app.data.durg_nagpur import (
    WEEK_DAYS,
    WEEK_START,
    corridor_resources,
    get_durg_nagpur_data,
    load_sections,
    pending_jobs,
    section_periods,
    week_blocks,
)
from app.data.generator import overdue_is_consistent
from app.domain.enums import Department, Line, Severity
from app.domain.lines import full_closures, is_single_line, track_clashes
from app.domain.models import BlockWindow, MaintenanceTask
from app.optimization.baseline import BASELINE_STRATEGIES, BaselineScheduler
from app.optimization.optimizer import BlockPlanOptimizer
from app.optimization.resources import unknown_machine_errors

WEEK_END = WEEK_START + timedelta(days=WEEK_DAYS)


def test_sections_run_from_durg_to_nagpur_with_the_printed_windows():
    sections = load_sections()
    assert len(sections) == 31
    assert (sections[0].from_code, sections[-1].to_code) == ("DURG", "NGP")
    assert all(a.to_code == b.from_code for a, b in zip(sections, sections[1:]))
    first = sections[0]
    assert (first.window(Line.DN).start, first.window(Line.DN).end) == ("00:20", "03:20")
    assert (first.window(Line.UP).start, first.window(Line.UP).end) == ("00:05", "03:05")


def test_most_sections_have_no_window_with_both_lines_closed():
    """19 of the 31 sections never have both windows open together (project research, Dec 2026)."""
    def overlap(section):
        def minutes(line):
            w = section.window(line)
            start = int(w.start[:2]) * 60 + int(w.start[3:])
            return [(start + shift, start + shift + w.minutes) for shift in (0, 1440)]
        return max(min(a[1], b[1]) - max(a[0], b[0]) for a in minutes(Line.UP) for b in minutes(Line.DN))

    sections = load_sections()
    assert sum(overlap(s) <= 0 for s in sections) == 19
    for s in sections:
        if section_periods(s, Line.BOTH):
            assert overlap(s) >= 60


def test_blocks_lie_on_quarter_hours_inside_the_printed_window_and_the_week():
    blocks = week_blocks()
    assert len({b.block_id for b in blocks}) == len(blocks)
    sections = {s.section_id: s for s in load_sections()}
    for b in blocks:
        assert WEEK_START <= b.start_time < b.end_time <= WEEK_END
        assert b.start_time.minute % 15 == 0 and b.end_time.minute % 15 == 0
        for line in (Line.UP, Line.DN) if b.line == Line.BOTH else (b.line,):
            w = sections[b.corridor_id].window(line)
            inside = [
                (day, day + timedelta(minutes=w.minutes))
                for day in (
                    b.start_time.replace(hour=int(w.start[:2]), minute=int(w.start[3:])) + timedelta(days=shift)
                    for shift in (-1, 0)
                )
            ]
            assert any(start <= b.start_time and b.end_time <= end for start, end in inside), b.block_id


def test_made_up_jobs_are_repeatable_and_consistent():
    jobs = pending_jobs()
    assert [j.model_dump() for j in jobs] == [j.model_dump() for j in pending_jobs()]
    assert {j.department for j in jobs} == set(Department)
    assert all(overdue_is_consistent(j, WEEK_START) for j in jobs)
    assert all(WEEK_START <= j.earliest_start < j.deadline <= WEEK_END for j in jobs)
    resources = corridor_resources()
    assert not unknown_machine_errors(jobs, resources)
    assert all(resources.pool_for(j) for j in jobs)


def _block(block_id, line, start, end, sections=("S1",)):
    return BlockWindow(
        block_id=block_id, corridor_id="C", section_ids=list(sections), line=line,
        start_time=start, end_time=end, resource_capacity=12,
    )


NIGHT = ist_datetime(2026, 12, 28, 1)


def _hours(h):
    return NIGHT + timedelta(hours=h)


def test_track_clashes_needs_the_same_section_line_and_time():
    blocks = [
        _block("UP", Line.UP, _hours(0), _hours(3)),
        _block("DN", Line.DN, _hours(0), _hours(3)),
        _block("BOTH", Line.BOTH, _hours(1), _hours(4)),
        _block("LATER", Line.BOTH, _hours(4), _hours(6)),
        _block("ELSEWHERE", Line.BOTH, _hours(0), _hours(6), sections=("S2",)),
        _block("WHOLE-CORRIDOR", Line.BOTH, _hours(0), _hours(6), sections=()),
    ]
    assert track_clashes(blocks) == {"UP": {"BOTH"}, "DN": {"BOTH"}, "BOTH": {"UP", "DN"}}


def _job(task_id, line, minutes):
    return MaintenanceTask(
        task_id=task_id, department=Department.ENGINEERING, asset_id=task_id, asset_type="RAIL_TRACK",
        corridor_id="C", section_id="S1", location="S1", line=line, defect_type="RAIL_RENEWAL",
        severity=Severity.MAJOR, criticality=70, safety_risk=70, estimated_duration_min=minutes, crew_required=4,
        earliest_start=NIGHT - timedelta(days=1), deadline=NIGHT + timedelta(days=2),
    )


def _solve(jobs, blocks, timing):
    config = AppConfig(solver_settings=SolverSettings(num_search_workers=1, time_limit_seconds=10))
    return BlockPlanOptimizer(jobs, blocks, [], [], config=config).solve(block_timing=timing)


@pytest.mark.serial
def test_optimiser_does_not_close_one_line_twice():
    """An UP window and a both-lines window at the same place and time."""
    blocks = [_block("UP", Line.UP, _hours(0), _hours(3)), _block("BOTH", Line.BOTH, _hours(0), _hours(3))]

    # Two 90-minute jobs of two kinds fit one after the other, in separate possessions.
    jobs = [_job("BOTH-LINES", Line.BOTH, 90), _job("UP-LINE", Line.UP, 90)]
    jobs[1].incompatible_tasks = ["BOTH-LINES"]
    plan = _solve(jobs, blocks, "flexible")
    assert not plan.unscheduled_tasks
    a, b = sorted(plan.block_windows.values(), key=lambda w: w.start_time)
    assert a.end_time <= b.start_time

    # Two 105-minute jobs do not, and whole-window blocks never do.
    long_jobs = [_job("BOTH-LINES", Line.BOTH, 105), _job("UP-LINE", Line.UP, 105)]
    long_jobs[1].incompatible_tasks = ["BOTH-LINES"]
    assert len(_solve(long_jobs, blocks, "flexible").scheduled_tasks) == 1
    assert len(_solve(jobs, blocks, "fixed").scheduled_tasks) == 1


@pytest.mark.serial
def test_both_lines_are_closed_only_for_a_job_that_needs_it():
    blocks = [
        _block(line.value, line, _hours(0), _hours(3)) for line in (Line.BOTH, Line.DN, Line.UP)
    ]
    single = [_job("UP-LINE", Line.UP, 90), _job("DN-LINE", Line.DN, 90)]
    assert set(_solve(single, blocks, "flexible").blocks_used) == {"UP", "DN"}
    assert set(BaselineScheduler(single, blocks, [], []).solve().blocks_used) == {"UP", "DN"}

    # With a job that needs both lines, the others share its block instead of closing more.
    plan = _solve([*single, _job("CROSSOVER", Line.BOTH, 90)], blocks, "flexible")
    assert plan.blocks_used == ["BOTH"] and not plan.unscheduled_tasks


@pytest.mark.parametrize("strategy", BASELINE_STRATEGIES)
def test_baselines_do_not_close_one_line_twice(strategy):
    for seed in range(1, 11):
        jobs, blocks, resources = get_durg_nagpur_data(seed)
        plan = BaselineScheduler(jobs, blocks, [], [], strategy=strategy, resources=resources).solve()
        clashes, used = track_clashes(blocks), set(plan.blocks_used)
        assert not any(clashes.get(b, set()) & used for b in used)
        # Both lines are closed only where a job needs it.
        lines = {}
        for st in plan.scheduled_tasks:
            lines.setdefault(st.block_id, []).append(next(j.line for j in jobs if j.task_id == st.task_id))
        for b in full_closures(blocks, clashes) & used:
            assert not all(is_single_line(line) for line in lines[b])


def test_departments_that_never_share_keep_a_block_to_themselves():
    jobs, blocks, resources = get_durg_nagpur_data()
    department = {j.task_id: j.department for j in jobs}

    def shared_blocks(**options):
        plan = BaselineScheduler(jobs, blocks, [], [], resources=resources, **options).solve()
        users = {}
        for st in plan.scheduled_tasks:
            users.setdefault(st.block_id, set()).add(department[st.task_id])
        return sum(len(d) > 1 for d in users.values())

    assert shared_blocks() > 0
    assert shared_blocks(share_between_departments=False) == 0
