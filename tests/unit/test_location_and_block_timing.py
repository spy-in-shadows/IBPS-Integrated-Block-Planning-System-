"""
Location-aware clubbing and task timing inside blocks (task P10, issues #9, #10, #24).

- Clubbing only counts departments working in the same track section of a block.
- Crew is a cumulative resource over time inside a block: tasks whose crews add up to
  more than resource_capacity may not overlap, but may run one after another.
- ScheduledTask carries the task's own start and end, not the block's.
The optimiser and the greedy baseline follow the same rules.
"""

import csv
import io
from datetime import datetime, timedelta
from typing import List

import pytest

from app.core.clock import IST
from app.data.generator import generate_synthetic_scenario
from app.domain.enums import Department, Severity, SolverStatus
from app.domain.location import is_clubbed, parse_km, section_for_km, section_from_location
from app.domain.models import BlockPlan, BlockWindow, MaintenanceTask, ScheduledTask
from app.metrics.evaluator import MetricsEvaluator
from app.optimization.baseline import BaselineScheduler
from app.optimization.block_timing import crew_in_use, earliest_start, left_shift
from app.optimization.candidate_model import CandidateModel
from app.optimization.optimizer import BlockPlanOptimizer
from app.services.data_ingestion_service import DataIngestionService
from app.services.export_service import ExportService
from app.services.plan_review_service import _apply_assignment, check_assignment

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial

BASE_T = datetime(2026, 9, 1, 0, 0, tzinfo=IST)


def _task(task_id: str, dept: Department, km: float, crew: int = 2, duration: int = 60,
          severity: Severity = Severity.MAJOR) -> MaintenanceTask:
    return MaintenanceTask(
        task_id=task_id,
        department=dept,
        asset_id=f"AST-{task_id}",
        asset_type="ASSET",
        corridor_id="KYN-PUN",
        location=f"KM {km:g}/0",
        section_id=section_for_km("KYN-PUN", km),
        defect_type="DEFECT",
        severity=severity,
        criticality=80.0,
        safety_risk=80.0,
        overdue_days=2,
        estimated_duration_min=duration,
        crew_required=crew,
        earliest_start=BASE_T,
        deadline=BASE_T + timedelta(days=2),
    )


def _block(block_id: str = "BLK-1", minutes: int = 240, crew_cap: int = 12, slots: int = 4,
           section_ids: List[str] = None) -> BlockWindow:
    return BlockWindow(
        block_id=block_id,
        corridor_id="KYN-PUN",
        start_time=BASE_T + timedelta(hours=1),
        end_time=BASE_T + timedelta(hours=1, minutes=minutes),
        available_capacity=slots,
        resource_capacity=crew_cap,
        safety_constraints=["POWER_BLOCK_AVAILABLE", "TRAFFIC_BLOCK_GRANTED"],
        section_ids=section_ids or [],
    )


def _max_crew_at_any_time(plan: BlockPlan, tasks: List[MaintenanceTask], block_id: str) -> int:
    crew = {t.task_id: t.crew_required for t in tasks}
    in_block = [st for st in plan.scheduled_tasks if st.block_id == block_id]
    return max(
        sum(crew[o.task_id] for o in in_block if o.scheduled_start <= st.scheduled_start < o.scheduled_end)
        for st in in_block
    )


# ---------------------------------------------------------------- sections

def test_section_helpers():
    assert parse_km("KM 104/2-104/6") == 104.0
    assert parse_km("km62 (Kalyan Yard)") == 62.0
    assert parse_km("Kalyan Yard") is None
    assert section_for_km("KYN-PUN", 104) == "KYN-PUN:KM100-110"
    assert section_for_km("KYN-PUN", 55) == "KYN-PUN:KM050-060"
    assert section_for_km("KYN-PUN", 5) == "KYN-PUN:KM000-010"
    assert section_from_location("KYN-PUN", "KM 102/4") == section_from_location("KYN-PUN", "KM 104/2")
    assert section_from_location("KYN-PUN", "Pune yard") is None
    assert is_clubbed([(Department.ENGINEERING, "A"), (Department.TRD, "A")])
    assert not is_clubbed([(Department.ENGINEERING, "A"), (Department.TRD, "B")])


# Pairs 50 km apart at different places on the corridor: across an old 60 km bucket
# boundary (30/80), inside one old 60 km bucket (61/111, 5/55, 0/50), and at section
# edges (59.9/109.9). None of them may be clubbed, wherever they sit.
FIFTY_KM_PAIRS = [(30, 80), (61, 111), (5, 55), (0, 50), (59.9, 109.9), (120, 170), (200, 250)]


@pytest.mark.parametrize("km_a,km_b", FIFTY_KM_PAIRS)
def test_any_two_km_posts_50_km_apart_are_in_different_sections(km_a, km_b):
    assert section_for_km("KYN-PUN", km_a) != section_for_km("KYN-PUN", km_b)
    assert not is_clubbed([(Department.ENGINEERING, section_for_km("KYN-PUN", km_a)),
                           (Department.S_AND_T, section_for_km("KYN-PUN", km_b))])


def test_tasks_in_one_section_are_always_less_than_50_km_apart():
    """Sweep the corridor: two posts in the same section are never 50 km (or more) apart."""
    posts = [k / 2 for k in range(0, 601)]  # KM 0 to KM 300 in 0.5 km steps
    for a in posts:
        for b in posts:
            if b - a >= 50:
                assert section_for_km("KYN-PUN", a) != section_for_km("KYN-PUN", b)


@pytest.mark.parametrize("solver", ["optimizer", "baseline"])
@pytest.mark.parametrize("km_a,km_b", [(30, 80), (61, 111), (5, 55)])
def test_two_tasks_50_km_apart_in_one_block_are_not_clubbed(solver, km_a, km_b):
    """ENG and S&T 50 km apart share a block window but not a work site."""
    eng = _task(f"T-ENG-KM{km_a}", Department.ENGINEERING, km=km_a)
    snt = _task(f"T-SNT-KM{km_b}", Department.S_AND_T, km=km_b)
    assert eng.section_id != snt.section_id
    tasks, blocks = [eng, snt], [_block()]

    if solver == "optimizer":
        plan = BlockPlanOptimizer(tasks, blocks, [], []).solve(minimize_possession=False)
        assert plan.objective_breakdown["clubbing_bonus_term"] == 0.0
    else:
        plan = BaselineScheduler(tasks, blocks, [], []).solve()

    metrics = MetricsEvaluator(tasks, blocks, [], []).evaluate_plan(plan)
    assert {st.block_id for st in plan.scheduled_tasks} == {"BLK-1"}
    assert len(plan.scheduled_tasks) == 2
    assert metrics.multi_department_clubbed_blocks_count == 0


def test_same_section_tasks_are_clubbed_and_earn_the_bonus():
    eng = _task("T-ENG-KM100", Department.ENGINEERING, km=100)
    snt = _task("T-SNT-KM104", Department.S_AND_T, km=104)
    trd = _task("T-TRD-KM30", Department.TRD, km=30)  # other section: no extra bonus
    tasks, blocks = [eng, snt, trd], [_block()]
    optimizer = BlockPlanOptimizer(tasks, blocks, [], [])
    plan = optimizer.solve(minimize_possession=False)

    assert len(plan.scheduled_tasks) == 3
    bonus = optimizer.config.objective_weights.clubbing_bonus_per_extra_dept
    assert plan.objective_breakdown["clubbing_bonus_term"] == float(bonus)  # one extra dept, not two
    assert MetricsEvaluator(tasks, blocks, [], []).evaluate_plan(plan).multi_department_clubbed_blocks_count == 1


def test_single_department_block_earns_no_clubbing_bonus():
    """One department alone is not clubbing (the old formulation paid a bonus for it)."""
    tasks = [_task("T-ENG-1", Department.ENGINEERING, km=100), _task("T-ENG-2", Department.ENGINEERING, km=101)]
    plan = BlockPlanOptimizer(tasks, [_block()], [], []).solve(minimize_possession=False)
    assert len(plan.scheduled_tasks) == 2
    assert plan.objective_breakdown["clubbing_bonus_term"] == 0.0


def test_block_limited_to_sections_rejects_work_elsewhere():
    block = _block(section_ids=["KYN-PUN:KM100-110"])
    inside = _task("T-IN", Department.ENGINEERING, km=100)
    outside = _task("T-OUT", Department.ENGINEERING, km=10)
    model = CandidateModel([inside, outside], [block], [], [])
    assert model.evaluate_pair(inside, block).feasible
    rejected = model.evaluate_pair(outside, block)
    assert not rejected.feasible
    assert any(r.startswith("SECTION_MISMATCH") for r in rejected.reasons)


def test_generator_and_fixture_assign_sections_from_km_posts(demo_fixture):
    for task in demo_fixture["tasks"] + [demo_fixture["emergency_task"]]:
        assert task.section_id == section_from_location(task.corridor_id, task.location)
    tasks, blocks, _, _ = generate_synthetic_scenario(seed=3, n_tasks=40, n_corridors=2)
    for task in tasks:
        assert task.section_id == section_for_km(task.corridor_id, parse_km(task.location))
    assert all(b.section_ids == [] for b in blocks)


# ---------------------------------------------------------------- crew over time

@pytest.mark.parametrize("solver", ["optimizer", "baseline"])
def test_three_tasks_over_crew_capacity_cannot_overlap(solver):
    """Crews 4 + 4 + 4 = 12 > 8: all three fit in a 3 h block only if they do not all overlap."""
    tasks = [_task(f"T-{i}", Department.ENGINEERING, km=100, crew=4, duration=60) for i in range(3)]
    blocks = [_block(minutes=180, crew_cap=8)]
    if solver == "optimizer":
        plan = BlockPlanOptimizer(tasks, blocks, [], []).solve()
        assert plan.solver_status == SolverStatus.OPTIMAL
    else:
        plan = BaselineScheduler(tasks, blocks, [], []).solve()

    assert len(plan.scheduled_tasks) == 3
    assert _max_crew_at_any_time(plan, tasks, "BLK-1") <= 8
    block = blocks[0]
    for st in plan.scheduled_tasks:
        assert block.start_time <= st.scheduled_start < st.scheduled_end <= block.end_time
        assert st.scheduled_end - st.scheduled_start == timedelta(minutes=60)
    # Not all three start together: at least one runs after another.
    assert len({st.scheduled_start for st in plan.scheduled_tasks}) >= 2


@pytest.mark.parametrize("solver", ["optimizer", "baseline"])
def test_tasks_over_crew_capacity_that_cannot_be_sequenced_are_not_all_scheduled(solver):
    """Same three tasks in a 90-minute block: a third task would have to overlap the other two."""
    tasks = [_task(f"T-{i}", Department.ENGINEERING, km=100, crew=4, duration=60) for i in range(3)]
    blocks = [_block(minutes=90, crew_cap=8)]
    if solver == "optimizer":
        plan = BlockPlanOptimizer(tasks, blocks, [], []).solve()
    else:
        plan = BaselineScheduler(tasks, blocks, [], []).solve()
    assert len(plan.scheduled_tasks) == 2
    assert _max_crew_at_any_time(plan, tasks, "BLK-1") <= 8


def test_scheduled_end_is_task_end_not_block_end():
    """Issue #24: a 60-minute task in a 4-hour block ends 60 minutes after it starts."""
    task = _task("T-SHORT", Department.ENGINEERING, km=100, duration=60)
    block = _block(minutes=240)
    for plan in (
        BlockPlanOptimizer([task], [block], [], []).solve(),
        BaselineScheduler([task], [block], [], []).solve(),
    ):
        st = plan.scheduled_tasks[0]
        assert st.scheduled_start == block.start_time
        assert st.scheduled_end == block.start_time + timedelta(minutes=60)
        assert st.scheduled_end != block.end_time


def test_block_timing_helpers():
    placed = [(0, 60, 4), (0, 90, 4)]
    assert crew_in_use(placed, 0, 30) == 8
    assert crew_in_use(placed, 60, 90) == 4
    assert earliest_start(placed, 60, 4, 8, 180) == 60
    assert earliest_start(placed, 60, 8, 8, 180) == 90
    assert earliest_start(placed, 100, 8, 8, 180) is None  # would end at 190 > 180
    assert earliest_start([], 60, 9, 8, 180) is None
    # Left shift keeps order, moves tasks earlier and never breaks the crew limit.
    starts = left_shift([("A", 10, 60, 4), ("B", 30, 60, 4), ("C", 100, 60, 4)], 8, 180)
    assert starts == {"A": 0, "B": 0, "C": 60}


def test_planner_move_is_checked_and_placed_over_time():
    """A move into a block where the crew only fits later is placed after the running work."""
    a = _task("T-A", Department.ENGINEERING, km=100, crew=6, duration=60)
    b = _task("T-B", Department.S_AND_T, km=100, crew=4, duration=60)
    c = _task("T-C", Department.TRD, km=100, crew=4, duration=90)
    block = _block(minutes=120, crew_cap=8)
    tasks = {t.task_id: t for t in (a, b, c)}
    plan = BaselineScheduler([a], [block], [], []).solve()
    model = CandidateModel(list(tasks.values()), [block], [], [])

    class _State:  # the bits of StateService the review helpers read
        blocks, trains, goods = [block], [], []

    assert check_assignment(_State, plan, b, block, tasks, {block.block_id: block}, model) == []
    _apply_assignment(_State, plan, b, block, tasks, "moved")
    st_b = next(st for st in plan.scheduled_tasks if st.task_id == "T-B")
    assert st_b.scheduled_start == block.start_time + timedelta(minutes=60)
    assert st_b.scheduled_end == block.end_time

    # T-C (90 min, 4 crew) cannot fit: at 0-60 only 2 crew are free, and after 60 only 60 min remain.
    reasons = check_assignment(_State, plan, c, block, tasks, {block.block_id: block}, model)
    assert any(r.startswith("CREW_CAPACITY_EXCEEDED") for r in reasons)


# ---------------------------------------------------------------- ingestion and export

def test_ingestion_reads_or_derives_sections():
    service = DataIngestionService()
    csv_text = (
        "Task ID,Department,Corridor,Location,Track Section\n"
        "T-1,ENGINEERING,KYN-PUN,KM 104/2,kyn-pun:km060-120\n"
        "T-2,S&T,KYN-PUN,KM 55/1,\n"
        "T-3,TRD,KYN-PUN,Pune Yard,\n"
    )
    tasks, report = service.clean_and_parse_tasks(csv_text)
    by_id = {t.task_id: t for t in tasks}
    assert by_id["T-1"].section_id == "KYN-PUN:KM060-120"  # given explicitly: kept as is
    assert by_id["T-2"].section_id == "KYN-PUN:KM050-060"
    assert by_id["T-3"].section_id is None
    assert any(c["field"] == "section_id" and c["corrected"] == "KYN-PUN:KM050-060" for c in report.corrections)
    assert any(w.get("task_id") == "T-3" and "track section" in w["message"] for w in report.warnings)


def test_templates_carry_sections():
    service = DataIngestionService()
    tasks, _ = service.clean_and_parse_tasks(service.get_sample_csv_template("tasks"))
    assert all(t.section_id == section_from_location(t.corridor_id, t.location) for t in tasks)
    blocks, _ = service.clean_and_parse_blocks(service.get_sample_csv_template("blocks"))
    by_id = {b.block_id: b for b in blocks}
    assert by_id["BLK-KP-ENG-EARLY"].section_ids == ["KYN-PUN:KM060-070"]
    assert by_id["BLK-KP-NIGHT-01"].section_ids == []


def test_export_csv_shows_task_start_and_end(demo_fixture):
    args = (demo_fixture["tasks"], demo_fixture["blocks"], demo_fixture["trains"], demo_fixture["goods"])
    plan = BlockPlanOptimizer(*args).solve()
    MetricsEvaluator(*args).evaluate_plan(plan)
    text = ExportService.export_schedule_csv(plan, demo_fixture["tasks"], demo_fixture["blocks"])

    rows = list(csv.reader(io.StringIO(text)))
    header = next(r for r in rows if r and r[0] == "Task ID")
    col = {name: header.index(name) for name in
           ("Section", "Block Window Start", "Block Window End", "Task Start", "Task End", "Task Duration (min)")}
    after_header = rows[rows.index(header) + 1:]
    body = after_header[: after_header.index([])]  # scheduled table ends at the first blank row
    assert len(body) == len(plan.scheduled_tasks)

    fmt = "%Y-%m-%d %H:%M"
    ends_before_block_end = 0
    for r in body:
        t_start = datetime.strptime(r[col["Task Start"]], fmt)
        t_end = datetime.strptime(r[col["Task End"]], fmt)
        b_start = datetime.strptime(r[col["Block Window Start"]], fmt)
        b_end = datetime.strptime(r[col["Block Window End"]], fmt)
        assert b_start <= t_start < t_end <= b_end
        assert (t_end - t_start) == timedelta(minutes=int(r[col["Task Duration (min)"]]))
        assert r[col["Section"]]
        ends_before_block_end += t_end < b_end
    assert ends_before_block_end > 0  # task times, not block times
