"""
Unit tests for MetricsEvaluator and Plan Comparison.
"""

from datetime import datetime, timedelta

import pytest

from app.core.clock import IST
from app.domain.enums import Department, PlanHorizon, Severity, SolverStatus, TrafficDensity
from app.domain.models import (
    BlockPlan,
    BlockWindow,
    GoodsForecast,
    MaintenanceTask,
    PlanMetrics,
    ScheduledTask,
)
from app.metrics.evaluator import (
    DEFERRED_RISK_FORMULA,
    MetricsEvaluator,
    compute_deferred_risk,
    compute_time_utilization,
    compute_track_availability,
)
from app.optimization.baseline import BaselineScheduler
from app.optimization.optimizer import BlockPlanOptimizer

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial


def test_metrics_evaluator_live_computation(demo_fixture):
    tasks = demo_fixture["tasks"]
    blocks = demo_fixture["blocks"]
    trains = demo_fixture["trains"]
    goods = demo_fixture["goods"]

    evaluator = MetricsEvaluator(tasks, blocks, trains, goods)

    # Solve baseline and evaluate
    baseline_scheduler = BaselineScheduler(tasks, blocks, trains, goods)
    baseline_plan = baseline_scheduler.solve()
    b_metrics = evaluator.evaluate_plan(baseline_plan)

    assert b_metrics.total_tasks == len(tasks)
    assert b_metrics.scheduled_tasks_count + b_metrics.unscheduled_tasks_count == len(tasks)
    assert 0.0 <= b_metrics.track_availability_pct <= 100.0
    assert 0.0 <= b_metrics.average_time_utilization_pct <= 100.0
    assert not hasattr(b_metrics, "simulated_asset_availability_pct")

    # Solve optimizer and evaluate
    optimizer = BlockPlanOptimizer(tasks, blocks, trains, goods)
    opt_plan = optimizer.solve(enable_objective=True)
    o_metrics = evaluator.evaluate_plan(opt_plan)

    assert o_metrics.total_tasks == len(tasks)
    # P30: KYN-PUN's windows are its real timetable's gaps, so no plan hits a train, and the
    # optimiser schedules at least the first-fit baseline's tasks and critical tasks. (P29,
    # with trains in every KYN-PUN night block, asserted fewer train conflicts instead.)
    assert o_metrics.critical_tasks_completed >= b_metrics.critical_tasks_completed
    assert o_metrics.scheduled_tasks_count >= b_metrics.scheduled_tasks_count
    assert o_metrics.train_conflicts_count == b_metrics.train_conflicts_count == 0
    
    comparisons = evaluator.compare_plans(baseline_plan, opt_plan)
    assert len(comparisons) > 0
    for c in comparisons:
        assert c.metric_name is not None
        assert isinstance(c.delta, float)
        assert c.formula, f"{c.metric_name} has no formula"
    names = {c.metric_name for c in comparisons}
    assert {"track_availability_pct", "average_time_utilization_pct"} <= names
    assert "simulated_asset_availability_pct" not in names


# ─── Hand-made 2-block example ──────────────────────────────────────────────
#
# Corridor A has two blocks, 00:00-02:00 (cap 2) and 10:00-14:00 (cap 1), so its
# horizon is 00:00-14:00 = 14 h. Corridor B has one block 00:00-06:00 that is never
# used, horizon 6 h.
#
# Tasks: T1 (60 min) + T2 (90 min) in BLK-A1, T3 (300 min) in BLK-A2.
#
# Track availability
#   A:       (14 - (2 + 4)) / 14       = 57.142857..% -> 57.14
#   B:       (6 - 0) / 6               = 100.0
#   overall: (20 - 6) / 20             = 70.0
# Time utilisation
#   BLK-A1:  (60 + 90) / (120 x 2)     = 62.5
#   BLK-A2:  300 / (240 x 1) = 125 -> capped 100.0
#   average: (62.5 + 100) / 2          = 81.25

T0 = datetime(2026, 1, 5, 0, 0, tzinfo=IST)


def _block(block_id, corridor, start_h, end_h, cap):
    return BlockWindow(
        block_id=block_id,
        corridor_id=corridor,
        start_time=T0 + timedelta(hours=start_h),
        end_time=T0 + timedelta(hours=end_h),
        available_capacity=cap,
    )


def _task(task_id, minutes):
    return MaintenanceTask(
        task_id=task_id,
        department=Department.ENGINEERING,
        asset_id=f"AST-{task_id}",
        asset_type="TRACK",
        corridor_id="A",
        location="KM 1",
        defect_type="test",
        severity=Severity.MINOR,
        criticality=10.0,
        safety_risk=10.0,
        estimated_duration_min=minutes,
        earliest_start=T0,
        deadline=T0 + timedelta(days=1),
        priority_score=10.0,
    )


@pytest.fixture
def two_block_example():
    blocks = [
        _block("BLK-A1", "A", 0, 2, 2),
        _block("BLK-A2", "A", 10, 14, 1),
        _block("BLK-B1", "B", 0, 6, 3),
    ]
    tasks = [_task("T1", 60), _task("T2", 90), _task("T3", 300)]
    placement = {"T1": "BLK-A1", "T2": "BLK-A1", "T3": "BLK-A2"}
    block_map = {b.block_id: b for b in blocks}
    scheduled = [
        ScheduledTask(
            task_id=t_id,
            block_id=b_id,
            scheduled_start=block_map[b_id].start_time,
            scheduled_end=block_map[b_id].end_time,
        )
        for t_id, b_id in placement.items()
    ]
    return blocks, tasks, scheduled


def test_track_availability_two_block_example(two_block_example):
    blocks, _, _ = two_block_example
    overall, per_corridor, horizon_h, possession_h = compute_track_availability(
        blocks, ["BLK-A1", "BLK-A2"]
    )
    assert horizon_h == 20.0
    assert possession_h == 6.0
    assert per_corridor == {"A": round((14 - 6) / 14 * 100, 2), "B": 100.0}
    assert per_corridor["A"] == 57.14
    assert overall == 70.0


def test_track_availability_counts_overlapping_used_blocks_once():
    blocks = [_block("X1", "A", 0, 4, 1), _block("X2", "A", 2, 6, 1), _block("X3", "A", 6, 10, 1)]
    overall, per_corridor, horizon_h, possession_h = compute_track_availability(blocks, ["X1", "X2"])
    # horizon 0-10 = 10 h, possession = union(0-4, 2-6) = 6 h
    assert horizon_h == 10.0
    assert possession_h == 6.0
    assert overall == per_corridor["A"] == 40.0


def test_track_availability_with_no_blocks_used(two_block_example):
    blocks, _, _ = two_block_example
    overall, per_corridor, _, possession_h = compute_track_availability(blocks, [])
    assert possession_h == 0.0
    assert overall == 100.0
    assert set(per_corridor.values()) == {100.0}


def test_time_utilization_two_block_example(two_block_example):
    blocks, tasks, scheduled = two_block_example
    per_block, average = compute_time_utilization(
        scheduled, {t.task_id: t for t in tasks}, {b.block_id: b for b in blocks}
    )
    assert per_block == {"BLK-A1": 62.5, "BLK-A2": 100.0}
    assert average == 81.25


def test_evaluate_plan_reports_new_metrics_on_two_block_example(two_block_example):
    blocks, tasks, scheduled = two_block_example
    goods = [
        # 4 expected trains at p=0.5 over 00:00-04:00; BLK-A1 blocks 2 of those 4 h -> 4*0.5*0.5 = 1.0
        GoodsForecast(
            corridor_id="A",
            time_window="night",
            start_time=T0,
            end_time=T0 + timedelta(hours=4),
            expected_goods_trains=4,
            probability=0.5,
            traffic_density=TrafficDensity.HIGH,
        ),
    ]
    evaluator = MetricsEvaluator(tasks, blocks, [], goods)
    placeholder = PlanMetrics(
        total_tasks=0, scheduled_tasks_count=0, unscheduled_tasks_count=0,
        total_critical_tasks=0, critical_tasks_completed=0, total_priority_score=0.0,
        completed_priority_score=0.0, priority_score_completion_pct=0.0, blocks_used_count=0,
        total_block_hours=0.0, train_conflicts_count=0, total_train_disruption_penalty=0.0,
        average_block_utilization_pct=0.0, multi_department_clubbed_blocks_count=0,
    )
    plan = BlockPlan(
        plan_id="TEST", horizon=PlanHorizon.WEEKLY, generated_at=T0, scheduled_tasks=scheduled,
        unscheduled_tasks=[], blocks_used=[], metrics=placeholder, solver_status=SolverStatus.FEASIBLE,
    )
    m = evaluator.evaluate_plan(plan)

    assert m.track_availability_pct == 70.0
    assert m.track_availability_pct_by_corridor == {"A": 57.14, "B": 100.0}
    assert m.corridor_horizon_hours == 20.0
    assert m.possession_hours_used == 6.0
    assert m.time_utilization_pct_by_block == {"BLK-A1": 62.5, "BLK-A2": 100.0}
    assert m.average_time_utilization_pct == 81.25
    # slot-based utilisation for comparison: A1 2/2 = 100, A2 1/1 = 100
    assert m.average_block_utilization_pct == 100.0
    assert m.total_block_hours == 6.0
    assert m.expected_goods_trains_affected == 1.0


# ─── Deferred maintenance risk ──────────────────────────────────────────────

def _plan(scheduled):
    placeholder = PlanMetrics(
        total_tasks=0, scheduled_tasks_count=0, unscheduled_tasks_count=0,
        total_critical_tasks=0, critical_tasks_completed=0, total_priority_score=0.0,
        completed_priority_score=0.0, priority_score_completion_pct=0.0, blocks_used_count=0,
        total_block_hours=0.0, train_conflicts_count=0, total_train_disruption_penalty=0.0,
        average_block_utilization_pct=0.0, multi_department_clubbed_blocks_count=0,
    )
    return BlockPlan(
        plan_id="TEST", horizon=PlanHorizon.WEEKLY, generated_at=T0, scheduled_tasks=list(scheduled),
        unscheduled_tasks=[], blocks_used=[], metrics=placeholder, solver_status=SolverStatus.FEASIBLE,
    )


def test_empty_plan_defers_all_risk_and_keeps_full_availability(two_block_example):
    blocks, tasks, _ = two_block_example
    m = MetricsEvaluator(tasks, blocks, [], []).evaluate_plan(_plan([]))
    assert m.track_availability_pct == 100.0
    assert m.deferred_risk_pct == 100.0
    assert m.deferred_risk > 0


def test_scheduling_one_more_task_never_increases_deferred_risk(two_block_example):
    blocks, tasks, scheduled = two_block_example
    evaluator = MetricsEvaluator(tasks, blocks, [], [])
    previous = None
    for n in range(len(scheduled) + 1):
        m = evaluator.evaluate_plan(_plan(scheduled[:n]))
        if previous is not None:
            assert m.deferred_risk <= previous.deferred_risk
            assert m.deferred_risk_pct <= previous.deferred_risk_pct
            assert m.deferred_critical_tasks <= previous.deferred_critical_tasks
        previous = m
    assert previous.deferred_risk == 0.0 and previous.deferred_risk_pct == 0.0


# One block 00:00 day 0 to 00:00 day 2, so the horizon is 2 days.
#   T1: score 10, earliest day 0, overdue 0 -> days at risk max(1, 2) + 0 = 2 -> 20
#   T2: score 30, earliest day 1, overdue 3 -> max(1, 1) + 3 = 4            -> 120
#   T3: score 20, earliest day 3 (after horizon), CRITICAL -> max(1, -1) = 1 -> 20
# Total 160. Scheduling only T1 leaves 140 deferred = 87.5%, one critical task deferred.
def test_deferred_risk_hand_computed_three_task_example():
    blocks = [_block("BLK", "A", 0, 48, 3)]
    t1 = _task("T1", 60)
    t2 = _task("T2", 60).model_copy(update={
        "priority_score": 30.0, "earliest_start": T0 + timedelta(days=1), "overdue_days": 3,
    })
    t3 = _task("T3", 60).model_copy(update={
        "priority_score": 20.0, "earliest_start": T0 + timedelta(days=3),
        "deadline": T0 + timedelta(days=4), "severity": Severity.CRITICAL,
    })
    tasks = [t1, t2, t3]
    assert compute_deferred_risk(tasks, ["T1"], blocks) == (140.0, 87.5, 1)

    scheduled = [ScheduledTask(task_id="T1", block_id="BLK", scheduled_start=T0, scheduled_end=T0 + timedelta(hours=1))]
    evaluator = MetricsEvaluator(tasks, blocks, [], [])
    partial = _plan(scheduled)
    m = evaluator.evaluate_plan(partial)
    assert (m.deferred_risk, m.deferred_risk_pct, m.deferred_critical_tasks) == (140.0, 87.5, 1)

    empty = _plan([])
    evaluator.evaluate_plan(empty)
    by_name = {c.metric_name: c for c in evaluator.compare_plans(empty, partial)}
    risk = by_name["deferred_risk_pct"]
    assert risk.higher_is_better is False
    assert risk.formula == DEFERRED_RISK_FORMULA
    assert risk.baseline_value == 100.0 and risk.optimized_value == 87.5
    assert risk.improvement_pct == 12.5
    assert by_name["deferred_critical_tasks"].higher_is_better is False


def test_critical_tasks_kpi_uses_the_one_critical_definition():
    """Critical = CRITICAL priority band or CRITICAL severity, the rule of deferred risk.

    A high score alone does not make a task critical, so "Critical tasks done" and
    "Critical tasks deferred" always add up to the same total.
    """
    from app.domain.enums import PriorityBand
    from app.domain.models import is_critical

    blocks = [_block("BLK", "A", 0, 48, 3)]
    by_band = _task("BAND", 60).model_copy(update={"priority_band": PriorityBand.CRITICAL, "severity": Severity.MINOR})
    by_severity = _task("SEV", 60).model_copy(update={"priority_band": PriorityBand.MEDIUM, "severity": Severity.CRITICAL})
    high_score = _task("SCORE", 60).model_copy(update={
        "priority_score": 95.0, "priority_band": PriorityBand.HIGH, "severity": Severity.MAJOR,
    })
    tasks = [by_band, by_severity, high_score]
    assert [is_critical(t) for t in tasks] == [True, True, False]

    scheduled = [ScheduledTask(task_id="BAND", block_id="BLK", scheduled_start=T0, scheduled_end=T0 + timedelta(hours=1))]
    m = MetricsEvaluator(tasks, blocks, [], []).evaluate_plan(_plan(scheduled))
    assert m.total_critical_tasks == 2
    assert m.critical_tasks_completed == 1
    assert m.deferred_critical_tasks == 1
    assert compute_deferred_risk(tasks, ["BAND"], blocks)[2] == m.deferred_critical_tasks
