"""
Flexible block timing (task P11, issue #8).

The optimiser chooses when each used block starts and how long it lasts: a run of
15-minute slots, at least 1 h, inside a traffic gap (no priority-1 train) of the block
window. Block-hour, train-disruption and goods penalties follow the chosen interval.
The old fixed-window model stays available as block_timing="fixed" (API profile
"fixed_windows").
"""

from datetime import datetime, timedelta

import pytest

from app.domain.lines import line_share

from app.core.clock import IST
from app.config import AppConfig, BlockTimingSettings
from app.data.generator import generate_full_synthetic_dataset
from app.domain.enums import Line, Department, Direction, Severity, SolverStatus, TrafficDensity, TrainType
from app.domain.models import BlockWindow, GoodsForecast, MaintenanceTask, TrainMovement
from app.metrics.evaluator import MetricsEvaluator
from app.optimization.optimizer import BlockPlanOptimizer
from app.optimization.traffic_gaps import (
    build_block_slot_grid,
    ceil_to_grid,
    corridor_traffic_gaps,
    floor_to_grid,
    premium_free_periods,
)
from app.services.plan_review_service import _apply_assignment, check_assignment

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial

BASE_T = datetime(2026, 9, 1, 0, 0, tzinfo=IST)


def _task(task_id, duration=60, crew=2, dept=Department.ENGINEERING, severity=Severity.MAJOR, score=80.0):
    return MaintenanceTask(
        task_id=task_id,
        department=dept,
        asset_id=f"AST-{task_id}",
        asset_type="ASSET",
        corridor_id="KYN-PUN",
        location="KM 100/0",
        defect_type="DEFECT",
        severity=severity,
        criticality=score,
        safety_risk=score,
        estimated_duration_min=duration,
        crew_required=crew,
        earliest_start=BASE_T,
        deadline=BASE_T + timedelta(days=2),
    )


def _block(block_id="BLK-1", start_h=1.0, hours=4.0, crew_cap=12, slots=4):
    start = BASE_T + timedelta(hours=start_h)
    return BlockWindow(
        block_id=block_id,
        corridor_id="KYN-PUN",
        start_time=start,
        end_time=start + timedelta(hours=hours),
        available_capacity=slots,
        resource_capacity=crew_cap,
        safety_constraints=["POWER_BLOCK_AVAILABLE", "TRAFFIC_BLOCK_GRANTED"],
    )


def _train(train_id, start_h, end_h, priority, penalty=500.0):
    return TrainMovement(
        train_id=train_id,
        corridor_id="KYN-PUN",
        train_type=TrainType.VANDE_BHARAT if priority == 1 else TrainType.PASSENGER,
        direction=Direction.UP,
        start_time=BASE_T + timedelta(hours=start_h),
        end_time=BASE_T + timedelta(hours=end_h),
        operational_priority=priority,
        disruption_penalty=penalty,
    )


def _goods(start_h, end_h, density):
    return GoodsForecast(
        corridor_id="KYN-PUN",
        time_window=f"W{start_h}",
        start_time=BASE_T + timedelta(hours=start_h),
        end_time=BASE_T + timedelta(hours=end_h),
        expected_goods_trains=3,
        probability=1.0,
        traffic_density=density,
    )


def _at(h):
    return BASE_T + timedelta(hours=h)


# ---------------------------------------------------------------- gaps and slot grid

def test_grid_rounding():
    t = datetime(2026, 9, 1, 1, 10, tzinfo=IST)
    assert ceil_to_grid(t, 15) == datetime(2026, 9, 1, 1, 15, tzinfo=IST)
    assert floor_to_grid(t, 15) == datetime(2026, 9, 1, 1, 0, tzinfo=IST)
    assert ceil_to_grid(datetime(2026, 9, 1, 1, 15, tzinfo=IST), 15) == datetime(2026, 9, 1, 1, 15, tzinfo=IST)


def test_premium_free_periods_come_from_priority_1_trains_only():
    trains = [_train("VB", 11.5, 12.5, 1), _train("PASS", 12.75, 13.0, 3)]
    free = premium_free_periods(trains, "KYN-PUN", _at(11), _at(14))
    assert free == [(_at(11), _at(11.5)), (_at(12.5), _at(14))]
    # Per corridor and block line over the corridor's horizon (earliest block start ..
    # latest block end); a corridor-level block is on BOTH lines.
    gaps = corridor_traffic_gaps([_block(start_h=11, hours=3)], trains)
    assert gaps == {("KYN-PUN", Line.BOTH): free}


def test_gap_shorter_than_minimum_block_is_not_usable():
    """Day window 11:00-14:00 with a premium train 11:30-12:30: only 12:30-14:00 can hold a block."""
    block = _block(start_h=11, hours=3)
    trains = [_train("VB", 11.5, 12.5, 1)]
    grid = build_block_slot_grid(block, trains, [], corridor_traffic_gaps([block], trains))
    assert grid.n_slots == 12
    assert grid.gap_windows() == [(_at(12.5), _at(14))]
    assert grid.max_gap_slots == 6
    assert not any(grid.allowed[:6]) and all(grid.allowed[6:])


def test_off_grid_window_is_snapped_inward():
    block = BlockWindow(
        block_id="B", corridor_id="KYN-PUN",
        start_time=BASE_T + timedelta(hours=1, minutes=10),
        end_time=BASE_T + timedelta(hours=3, minutes=50),
    )
    grid = build_block_slot_grid(block, [], [], {})
    assert grid.grid_start == BASE_T + timedelta(hours=1, minutes=15)
    assert grid.offset_minutes == 5
    assert grid.n_slots == 10  # 01:15 .. 03:45


def test_goods_cost_is_spread_per_slot_over_the_forecast_window():
    block = _block(start_h=0, hours=6)
    grid = build_block_slot_grid(block, [], [_goods(0, 6, TrafficDensity.HIGH)], {})
    assert sum(grid.goods_cost) == pytest.approx(30.0)  # whole window = old per-forecast cost
    assert grid.goods_cost[0] == pytest.approx(30.0 / 24)


# ---------------------------------------------------------------- optimiser

def test_short_task_gets_a_short_possession_at_the_window_start():
    task = _task("T-1", duration=60)
    block = _block(hours=4)
    flexible = BlockPlanOptimizer([task], [block], [], []).solve(block_timing="flexible")
    fixed = BlockPlanOptimizer([task], [block], [], []).solve(block_timing="fixed")

    assert flexible.block_timing == "flexible" and fixed.block_timing == "fixed"
    assert fixed.block_windows == {}
    window = flexible.block_windows["BLK-1"]
    assert (window.start_time, window.end_time) == (_at(1), _at(2))
    st = flexible.scheduled_tasks[0]
    assert window.start_time <= st.scheduled_start < st.scheduled_end <= window.end_time
    assert flexible.metrics.total_block_hours == 1.0
    assert fixed.metrics.total_block_hours == 4.0
    assert "chosen inside window 01:00-05:00" in st.explanation


def test_possession_is_at_least_one_hour_and_on_the_15_minute_grid():
    tasks = [_task("T-SHORT", duration=30), _task("T-ODD", duration=70, crew=12)]
    block = _block(hours=4, crew_cap=12)
    plan = BlockPlanOptimizer(tasks, [block], [], []).solve(block_timing="flexible")
    window = plan.block_windows["BLK-1"]
    minutes = (window.end_time - window.start_time).total_seconds() / 60
    # 70-min task with all 12 crew, then the 30-min task: 100 min -> 105 min on the grid.
    assert minutes == 105
    assert window.start_time.minute % 15 == 0 and window.end_time.minute % 15 == 0
    one = BlockPlanOptimizer([_task("T-SHORT", duration=30)], [block], [], []).solve(block_timing="flexible")
    w1 = one.block_windows["BLK-1"]
    assert w1.end_time - w1.start_time == timedelta(hours=1)


def test_window_with_premium_train_is_usable_in_its_gap_only_when_flexible():
    block = _block(start_h=11, hours=3)
    trains = [_train("VB", 11.5, 12.5, 1)]
    task = _task("T-1", duration=60)
    fixed = BlockPlanOptimizer([task], [block], trains, []).solve(block_timing="fixed")
    assert fixed.scheduled_tasks == []

    flexible = BlockPlanOptimizer([task], [block], trains, []).solve(block_timing="flexible")
    window = flexible.block_windows["BLK-1"]
    assert window.start_time >= _at(12.5) and window.end_time <= _at(14)
    metrics = MetricsEvaluator([task], [block], trains, []).evaluate_plan(flexible)
    assert metrics.train_conflicts_count == 0

    # A task longer than the longest gap is rejected with the reason.
    long_task = _task("T-LONG", duration=120)
    evaluation = BlockPlanOptimizer([long_task], [block], trains, []).evaluate_flexible_pair(long_task, block)
    assert not evaluation.feasible
    assert any(r.startswith("DURATION_EXCEEDED") for r in evaluation.reasons)


def test_window_fully_covered_by_premium_trains_reports_train_conflict():
    block = _block(start_h=1, hours=2)
    trains = [_train("VB", 0.5, 2.5, 1)]
    task = _task("T-1")
    evaluation = BlockPlanOptimizer([task], [block], trains, []).evaluate_flexible_pair(task, block)
    assert not evaluation.feasible
    assert evaluation.reasons[0].startswith("TRAIN_CONFLICT")


def test_train_disruption_follows_the_chosen_interval():
    """A low-priority train late in the window is avoided by possessing the start only."""
    block = _block(start_h=1, hours=4)
    trains = [_train("PASS", 4.0, 4.5, 3, penalty=800.0)]
    task = _task("T-1", duration=90)
    plan = BlockPlanOptimizer([task], [block], trains, []).solve(block_timing="flexible")
    window = plan.block_windows["BLK-1"]
    assert window.end_time <= _at(4.0)
    assert plan.objective_breakdown["train_disruption_penalty_term"] == 0.0
    # With the whole window possessed the train is always disrupted, which costs more than
    # the task is worth, so the fixed-window model leaves the task unscheduled.
    fixed = BlockPlanOptimizer([task], [block], trains, []).solve(block_timing="fixed")
    assert fixed.scheduled_tasks == []
    assert len(plan.scheduled_tasks) == 1


def test_goods_penalty_follows_the_chosen_interval():
    """Heavy freight in the first two hours: the possession goes after it."""
    block = _block(start_h=1, hours=4)
    goods = [_goods(1, 3, TrafficDensity.HIGH), _goods(3, 5, TrafficDensity.LOW)]
    task = _task("T-1", duration=60)
    plan = BlockPlanOptimizer([task], [block], [], goods).solve(block_timing="flexible")
    window = plan.block_windows["BLK-1"]
    assert window.start_time >= _at(3)
    metrics = MetricsEvaluator([task], [block], [], goods).evaluate_plan(plan)
    assert metrics.expected_goods_trains_affected == pytest.approx(3 * 1.0 * 0.5)  # 1 h of the 2 h low window


def test_flexible_solve_is_deterministic_and_rejects_unknown_mode():
    tasks = [_task(f"T-{i}", duration=45 + 15 * i, crew=4) for i in range(4)]
    blocks = [_block("B1", start_h=1), _block("B2", start_h=25)]
    # B1 and B2 tie on the objective, so with parallel workers CP-SAT may return either
    # one (it did on CI). Repeatability is a property of deterministic search.
    cfg = AppConfig()
    cfg = cfg.model_copy(update={"solver_settings": cfg.solver_settings.model_copy(
        update={"deterministic_search": True})})
    first = BlockPlanOptimizer(tasks, blocks, [], [], config=cfg).solve(block_timing="flexible")
    second = BlockPlanOptimizer(tasks, blocks, [], [], config=cfg).solve(block_timing="flexible")
    assert first.block_windows == second.block_windows
    assert [(s.task_id, s.scheduled_start) for s in first.scheduled_tasks] == [
        (s.task_id, s.scheduled_start) for s in second.scheduled_tasks
    ]
    with pytest.raises(ValueError):
        BlockPlanOptimizer(tasks, blocks, [], []).solve(block_timing="sometimes")


def test_config_mode_is_the_default_and_fixed_can_be_configured():
    task, block = _task("T-1"), _block()
    assert AppConfig().block_timing.mode == "flexible"
    cfg = AppConfig(block_timing=BlockTimingSettings(mode="fixed"))
    assert BlockPlanOptimizer([task], [block], [], [], config=cfg).solve().block_timing == "fixed"
    optimizer = BlockPlanOptimizer([task], [block], [], [])
    assert optimizer.solve().block_timing == "flexible"
    assert set(optimizer.block_intervals) == {"BLK-1"}  # one optional interval per block


# ---------------------------------------------------------------- acceptance: demo fixture

def test_fixture_flexible_blocks_are_shorter_and_save_block_hours(demo_fixture):
    args = (demo_fixture["tasks"], demo_fixture["blocks"], demo_fixture["trains"], demo_fixture["goods"])
    evaluator = MetricsEvaluator(*args)
    fixed = BlockPlanOptimizer(*args).solve(block_timing="fixed")
    flexible = BlockPlanOptimizer(*args).solve(block_timing="flexible")
    evaluator.evaluate_plan(fixed)
    evaluator.evaluate_plan(flexible)

    assert flexible.solver_status == SolverStatus.OPTIMAL
    windows = {b.block_id: b for b in demo_fixture["blocks"]}
    # Every used block has a chosen possession inside its window, on the grid, >= 1 h.
    assert set(flexible.block_windows) == set(flexible.blocks_used)
    for b_id, w in flexible.block_windows.items():
        assert windows[b_id].start_time <= w.start_time < w.end_time <= windows[b_id].end_time
        assert w.end_time - w.start_time >= timedelta(hours=1)
        assert w.start_time.minute % 15 == 0
    # Blocks shorter than 4 h and than their own window where the work allows.
    shorter = [b for b, w in flexible.block_windows.items() if w.duration_hours < windows[b].duration_hours]
    assert shorter and all(w.duration_hours < 4.0 for w in flexible.block_windows.values())
    # Total block-hours drop vs fixed mode, without clearing fewer critical tasks.
    assert flexible.metrics.total_block_hours < fixed.metrics.total_block_hours
    # Line-weighted block-hours (P29: a single-line block counts half the corridor; since
    # P30 every fixture block is single-line).
    assert fixed.metrics.total_block_hours == 11.25
    assert flexible.metrics.total_block_hours == 7.62
    assert flexible.metrics.critical_tasks_completed >= fixed.metrics.critical_tasks_completed
    assert flexible.metrics.scheduled_tasks_count >= fixed.metrics.scheduled_tasks_count
    # Every task works inside its block's chosen possession.
    for st in flexible.scheduled_tasks:
        w = flexible.block_windows[st.block_id]
        assert w.start_time <= st.scheduled_start < st.scheduled_end <= w.end_time


def test_evaluator_uses_chosen_windows(demo_fixture):
    args = (demo_fixture["tasks"], demo_fixture["blocks"], demo_fixture["trains"], demo_fixture["goods"])
    plan = BlockPlanOptimizer(*args).solve(block_timing="flexible")
    metrics = MetricsEvaluator(*args).evaluate_plan(plan)
    lines = {b.block_id: b.line for b in demo_fixture["blocks"]}
    assert metrics.total_block_hours == round(
        sum(w.duration_hours * line_share(lines[b_id]) for b_id, w in plan.block_windows.items()), 2
    )
    assert metrics.possession_hours_used == pytest.approx(metrics.total_block_hours)
    for b_id, pct in metrics.time_utilization_pct_by_block.items():
        assert 0.0 < pct <= 100.0


# ---------------------------------------------------------------- planner review on flexible plans

def test_move_into_flexible_plan_widens_the_possession():
    a = _task("T-A", duration=60, crew=3)
    b = _task("T-B", duration=90, crew=3)
    block = _block(hours=4, crew_cap=4)
    tasks = {t.task_id: t for t in (a, b)}
    plan = BlockPlanOptimizer([a], [block], [], []).solve(block_timing="flexible")
    MetricsEvaluator([a], [block], [], []).evaluate_plan(plan)
    assert plan.metrics.total_block_hours == 1.0

    class _State:  # the bits of StateService the review helpers read
        blocks, trains, goods = [block], [], []

    assert check_assignment(_State, plan, b, block, tasks, {block.block_id: block}) == []
    _apply_assignment(_State, plan, b, block, tasks, "moved")
    st_b = next(st for st in plan.scheduled_tasks if st.task_id == "T-B")
    # Crews of 3 + 3 exceed the capacity of 4, so T-B runs after T-A and the possession grows.
    assert st_b.scheduled_start == _at(2)
    assert st_b.scheduled_end == _at(3.5)
    w = plan.block_windows["BLK-1"]
    assert (w.start_time, w.end_time) == (_at(1), _at(3.5))
    assert plan.metrics.total_block_hours == 2.5


def test_review_checks_use_traffic_gaps_for_flexible_plans():
    block = _block(start_h=11, hours=3)
    trains = [_train("VB", 11.5, 12.5, 1)]
    a, b = _task("T-A"), _task("T-B")
    tasks = {t.task_id: t for t in (a, b)}
    plan = BlockPlanOptimizer([a], [block], trains, []).solve(block_timing="flexible")
    assert plan.blocks_used == ["BLK-1"]

    class _State:
        blocks, trains, goods = [block], [_train("VB", 11.5, 12.5, 1)], []

    # The fixed-window check would reject the block for the premium train; the plan's
    # own (flexible) check accepts it and places the task inside the gap.
    assert check_assignment(_State, plan, b, block, tasks, {block.block_id: block}) == []
    _apply_assignment(_State, plan, b, block, tasks, "moved")
    w = plan.block_windows["BLK-1"]
    assert w.start_time >= _at(12.5)
    for st in plan.scheduled_tasks:
        assert w.start_time <= st.scheduled_start < st.scheduled_end <= w.end_time


# ---------------------------------------------------------------- acceptance: full dataset

@pytest.mark.slow
def test_full_dataset_flexible_solves_within_time_limit():
    tasks, blocks, trains, goods = generate_full_synthetic_dataset(seed=42)
    optimizer = BlockPlanOptimizer(tasks, blocks, trains, goods)
    plan = optimizer.solve(block_timing="flexible")
    assert plan.solver_status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)
    cfg = optimizer.config
    time_cap = cfg.solver_settings.time_limit_seconds + cfg.possession_pass.time_limit_seconds
    assert plan.objective_breakdown["solver_wall_time_seconds"] <= time_cap + 2.0
    assert plan.model_build_seconds < 5.0
    grids = optimizer.slot_grids()
    for b_id, w in plan.block_windows.items():
        gaps = grids[b_id].gap_windows()
        assert any(gs <= w.start_time and w.end_time <= ge for gs, ge in gaps)
        assert w.end_time - w.start_time >= timedelta(hours=1)
