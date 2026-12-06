"""
P29: per-line blocks. A block takes the UP line, the DN line or BOTH (a full traffic
block); a train conflicts only with blocks on its line or on BOTH; a task can only use a
block that takes its line; only work on compatible lines shares a possession; and a
single-line block takes half of a double-line corridor. Crew pools and machines are shared
across lines. All data is synthetic.
"""

from datetime import datetime, timedelta

import pytest

from app.core.clock import IST
from app.domain.enums import Department, Direction, Line, Severity, SolverStatus, TrainType
from app.domain.lines import (
    block_covers,
    line_conflicts,
    line_groups,
    line_share,
    lines_compatible,
    train_hits_block,
)
from app.domain.location import is_clubbed
from app.domain.models import BlockWindow, CrewPool, Machine, MaintenanceTask, ResourcePools, TrainMovement
from app.metrics.evaluator import MetricsEvaluator, compute_track_availability
from app.optimization.baseline import BASELINE_STRATEGIES, BaselineScheduler
from app.optimization.candidate_model import CandidateModel
from app.optimization.optimizer import BlockPlanOptimizer
from app.optimization.resources import plan_resource_clashes
from app.optimization.traffic_gaps import corridor_traffic_gaps

# serial: runs CP-SAT solves with wall-clock time limits (see tests/unit/test_optimizer_constraints.py).
pytestmark = pytest.mark.serial

BASE = datetime(2026, 9, 1, 0, 0, tzinfo=IST)
ENG, SNT, TRD = Department.ENGINEERING, Department.S_AND_T, Department.TRD
CORRIDOR = "KYN-PUN"


def _block(block_id, line, start_h=1, end_h=4, corridor=CORRIDOR, slots=3, crew=12):
    return BlockWindow(
        block_id=block_id,
        corridor_id=corridor,
        line=line,
        start_time=BASE + timedelta(hours=start_h),
        end_time=BASE + timedelta(hours=end_h),
        available_capacity=slots,
        resource_capacity=crew,
        safety_constraints=["POWER_BLOCK_AVAILABLE", "TRAFFIC_BLOCK_GRANTED"],
        permitted_departments=[ENG, SNT, TRD],
    )


def _task(task_id, line, dept=ENG, minutes=60, crew=3, machines=(), section="KYN-PUN:KM100-110", crit=80.0):
    return MaintenanceTask(
        task_id=task_id,
        department=dept,
        asset_id=f"AST-{task_id}",
        asset_type="TRACK",
        corridor_id=CORRIDOR,
        location="KM 104/2",
        section_id=section,
        line=line,
        defect_type="ROUTINE_INSPECTION",
        severity=Severity.MAJOR,
        criticality=crit,
        safety_risk=crit,
        estimated_duration_min=minutes,
        crew_required=crew,
        resource_requirements=list(machines),
        earliest_start=BASE,
        deadline=BASE + timedelta(days=1),
    )


def _train(train_id, direction, start_h, end_h, priority=1, penalty=900.0):
    return TrainMovement(
        train_id=train_id,
        corridor_id=CORRIDOR,
        train_type=TrainType.VANDE_BHARAT if priority == 1 else TrainType.PASSENGER,
        direction=direction,
        start_time=BASE + timedelta(hours=start_h),
        end_time=BASE + timedelta(hours=end_h),
        operational_priority=priority,
        disruption_penalty=penalty,
    )


# --------------------------------------------------------------------------- acceptance


def test_up_train_does_not_conflict_with_a_dn_only_block_and_does_with_both():
    up_train = _train("VB-UP", Direction.UP, 2, 3)
    assert not train_hits_block(up_train, _block("DN", Line.DN))
    assert train_hits_block(up_train, _block("BOTH", Line.BOTH))
    assert train_hits_block(up_train, _block("UP", Line.UP))
    # Another corridor never conflicts.
    assert not train_hits_block(up_train, _block("OTHER", Line.BOTH, corridor="CSTM-KYN"))


def test_line_conflict_table():
    assert line_conflicts(Direction.UP, Line.UP) and line_conflicts(Direction.UP, Line.BOTH)
    assert not line_conflicts(Direction.UP, Line.DN)
    assert line_conflicts(Direction.DOWN, Line.DN) and not line_conflicts(Direction.DOWN, Line.UP)
    # A BIDIRECTIONAL train (single-line working or unknown) uses both lines.
    assert all(line_conflicts(Direction.BIDIRECTIONAL, line) for line in Line)


def test_premium_up_train_is_a_hard_conflict_for_up_and_both_blocks_only():
    """A priority-1 UP train inside the window: the candidate model rejects the UP and
    BOTH blocks with TRAIN_CONFLICT and accepts the DN block."""
    train = _train("VB-UP", Direction.UP, 1, 4)  # covers the whole window
    tasks = [_task("T-UP", Line.UP), _task("T-DN", Line.DN), _task("T-ANY", None)]
    blocks = [_block("B-UP", Line.UP), _block("B-DN", Line.DN), _block("B-BOTH", Line.BOTH)]
    model = CandidateModel(tasks, blocks, [train], [])
    by_id = {t.task_id: t for t in tasks}
    for task_id, block_id in (("T-UP", "B-UP"), ("T-ANY", "B-BOTH")):
        result = model.evaluate_pair(by_id[task_id], next(b for b in blocks if b.block_id == block_id))
        assert not result.feasible and any("TRAIN_CONFLICT" in r for r in result.reasons), (task_id, block_id)
    for task_id in ("T-DN", "T-ANY"):
        result = model.evaluate_pair(by_id[task_id], blocks[1])
        assert result.feasible, (task_id, result.reasons)


def test_traffic_gaps_are_per_line():
    train = _train("VB-UP", Direction.UP, 2, 3)
    blocks = [_block("B-UP", Line.UP), _block("B-DN", Line.DN)]
    gaps = corridor_traffic_gaps(blocks, [train])
    assert gaps[(CORRIDOR, Line.DN)] == [(BASE + timedelta(hours=1), BASE + timedelta(hours=4))]
    assert gaps[(CORRIDOR, Line.UP)] == [
        (BASE + timedelta(hours=1), BASE + timedelta(hours=2)),
        (BASE + timedelta(hours=3), BASE + timedelta(hours=4)),
    ]


# --------------------------------------------------------------------------- coverage and clubbing


def test_a_block_covers_its_line_and_both_covers_everything():
    assert block_covers(Line.UP, Line.UP) and block_covers(Line.UP, None)
    assert not block_covers(Line.UP, Line.DN) and not block_covers(Line.UP, Line.BOTH)
    assert all(block_covers(Line.BOTH, line) for line in (Line.UP, Line.DN, Line.BOTH, None))


def test_line_mismatch_is_a_candidate_rejection():
    model = CandidateModel([_task("T", Line.DN)], [_block("B", Line.UP)], [], [])
    result = model.evaluate_pair(_task("T", Line.DN), _block("B", Line.UP))
    assert not result.feasible
    assert any(r.startswith("LINE_MISMATCH") for r in result.reasons)


def test_lines_compatible_and_groups():
    assert lines_compatible(Line.UP, Line.UP) and lines_compatible(Line.UP, Line.BOTH)
    assert lines_compatible(None, Line.DN) and not lines_compatible(Line.UP, Line.DN)
    assert line_groups([("a", Line.UP), ("b", Line.DN), ("c", Line.BOTH), ("d", None)]) == [
        ["a", "c", "d"], ["b", "c", "d"],
    ]
    assert line_groups([("a", Line.BOTH), ("b", None)]) == [["a", "b"]]
    assert line_groups([]) == []


def test_clubbing_counts_only_work_that_can_share_a_possession():
    sec = "KYN-PUN:KM100-110"
    assert is_clubbed([(ENG, sec, Line.UP), (SNT, sec, Line.UP)])
    assert not is_clubbed([(ENG, sec, Line.UP), (SNT, sec, Line.DN)])
    assert is_clubbed([(SNT, sec, Line.UP), (TRD, sec, Line.BOTH)])
    assert not is_clubbed([(ENG, sec, Line.UP), (SNT, "KYN-PUN:KM110-120", Line.UP)])
    # Older data without lines behaves as before.
    assert is_clubbed([(ENG, sec), (SNT, sec)])


def test_evaluator_does_not_count_up_and_dn_work_as_clubbed():
    blocks = [_block("B", Line.BOTH)]
    tasks = [_task("E-UP", Line.UP, dept=ENG), _task("S-DN", Line.DN, dept=SNT)]
    plan = BlockPlanOptimizer(tasks, blocks, [], []).solve(block_timing="fixed")
    metrics = MetricsEvaluator(tasks, blocks, [], []).evaluate_plan(plan)
    assert metrics.scheduled_tasks_count == 2
    assert metrics.multi_department_clubbed_blocks_count == 0
    same_line = [_task("E-UP", Line.UP, dept=ENG), _task("S-UP", Line.UP, dept=SNT)]
    plan = BlockPlanOptimizer(same_line, blocks, [], []).solve(block_timing="fixed")
    assert MetricsEvaluator(same_line, blocks, [], []).evaluate_plan(plan).multi_department_clubbed_blocks_count == 1


def test_optimizer_clubbing_bonus_needs_compatible_lines():
    """The clubbing bonus is the same as the evaluator's count: UP and DN work in one BOTH
    block earns none, UP and UP earns one extra department."""
    blocks = [_block("B", Line.BOTH)]
    split = BlockPlanOptimizer([_task("E", Line.UP, dept=ENG), _task("S", Line.DN, dept=SNT)], blocks, [], [])
    same = BlockPlanOptimizer([_task("E", Line.UP, dept=ENG), _task("S", Line.UP, dept=SNT)], blocks, [], [])
    split_plan, same_plan = split.solve(block_timing="fixed"), same.solve(block_timing="fixed")
    assert split_plan.objective_breakdown["clubbing_bonus_term"] == 0
    assert same_plan.objective_breakdown["clubbing_bonus_term"] > 0


# --------------------------------------------------------------------------- possession by line


def test_line_share():
    assert line_share(Line.BOTH) == 1.0 and line_share(Line.UP) == line_share(Line.DN) == 0.5


def test_up_and_dn_blocks_at_the_same_time_are_one_full_closure():
    up, dn, both = _block("UP", Line.UP), _block("DN", Line.DN), _block("BOTH", Line.BOTH)
    # Horizon 3 h on one corridor.
    _, _, horizon, possession = compute_track_availability([up, dn, both], ["UP"])
    assert (horizon, possession) == (3.0, 1.5)
    assert compute_track_availability([up, dn, both], ["UP", "DN"])[3] == 3.0
    assert compute_track_availability([up, dn, both], ["BOTH"])[3] == 3.0
    # BOTH already closes both lines: adding UP on top takes nothing more.
    assert compute_track_availability([up, dn, both], ["BOTH", "UP"])[3] == 3.0


def test_block_hours_weight_single_line_blocks_by_half():
    tasks = [_task("E", Line.UP)]
    blocks = [_block("B-UP", Line.UP)]
    plan = BaselineScheduler(tasks, blocks, [], []).solve()
    assert MetricsEvaluator(tasks, blocks, [], []).evaluate_plan(plan).total_block_hours == 1.5


def test_optimizer_prefers_a_single_line_block_for_single_line_work():
    """Same window, one UP task: an UP block costs half the possession of a BOTH block."""
    tasks = [_task("E", Line.UP)]
    blocks = [_block("B-BOTH", Line.BOTH), _block("B-UP", Line.UP)]
    for mode in ("fixed", "flexible"):
        plan = BlockPlanOptimizer(tasks, blocks, [], []).solve(block_timing=mode)
        assert [st.block_id for st in plan.scheduled_tasks] == ["B-UP"], mode
        primary = plan.objective_breakdown["primary_pass_block_hours"]
        assert primary == MetricsEvaluator(tasks, blocks, [], []).evaluate_plan(plan).total_block_hours, mode


def test_corridor_level_data_is_unchanged_by_line_weighting():
    """Every block on BOTH and no task lines: the possession numbers are the plain union."""
    blocks = [_block("B1", Line.BOTH, 1, 4), _block("B2", Line.BOTH, 2, 5)]
    _, _, horizon, possession = compute_track_availability(blocks, ["B1", "B2"])
    assert (horizon, possession) == (4.0, 4.0)


# --------------------------------------------------------------------------- resources across lines


WAGON = Machine(machine_id="TW-1", machine_type="TOWER_WAGON", department=TRD, home_corridor_id=CORRIDOR,
                buffer_minutes=0)


@pytest.mark.parametrize("mode", ["fixed", "flexible"])
def test_a_machine_cannot_work_up_and_dn_at_the_same_time(mode):
    """An UP block and a DN block at the same time, a 3 h TRD job in each needing the one
    tower wagon: only one is done, by IBPS and by every baseline."""
    tasks = [
        _task("W-UP", Line.UP, dept=TRD, minutes=180, machines=["TW-1"]),
        _task("W-DN", Line.DN, dept=TRD, minutes=180, machines=["TW-1"], crit=70.0),
    ]
    blocks = [_block("B-UP", Line.UP), _block("B-DN", Line.DN)]
    resources = ResourcePools(machines=[WAGON])
    plan = BlockPlanOptimizer(tasks, blocks, [], [], resources=resources).solve(block_timing=mode)
    assert plan.solver_status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)
    assert len(plan.scheduled_tasks) == 1
    assert plan_resource_clashes(plan, tasks, resources) == []
    for strategy in BASELINE_STRATEGIES:
        base = BaselineScheduler(tasks, blocks, [], [], strategy=strategy, resources=resources).solve()
        assert len(base.scheduled_tasks) == 1, strategy
    # Without the shared machine both lines are worked at once.
    free = BlockPlanOptimizer(tasks, blocks, [], []).solve(block_timing=mode)
    assert len(free.scheduled_tasks) == 2


@pytest.mark.parametrize("mode", ["fixed", "flexible"])
def test_a_gang_cannot_work_up_and_dn_at_the_same_time(mode):
    pool = ResourcePools(crew_pools=[CrewPool(
        pool_id="ENG-KYN", department=ENG, depot="KALYAN", corridor_ids=[CORRIDOR], gangs=1, gang_size=6,
    )])
    tasks = [_task("G-UP", Line.UP, minutes=180, crew=4), _task("G-DN", Line.DN, minutes=180, crew=4, crit=70.0)]
    blocks = [_block("B-UP", Line.UP), _block("B-DN", Line.DN)]
    plan = BlockPlanOptimizer(tasks, blocks, [], [], resources=pool).solve(block_timing=mode)
    assert [st.task_id for st in plan.scheduled_tasks] == ["G-UP"]
    assert plan_resource_clashes(plan, tasks, pool) == []
    for strategy in BASELINE_STRATEGIES:
        base = BaselineScheduler(tasks, blocks, [], [], strategy=strategy, resources=pool).solve()
        assert len(base.scheduled_tasks) == 1, strategy
