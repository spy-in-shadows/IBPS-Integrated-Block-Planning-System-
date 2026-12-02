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
    MetricsEvaluator,
    compute_time_utilization,
    compute_track_availability,
)
from app.optimization.baseline import BaselineScheduler
from app.optimization.optimizer import BlockPlanOptimizer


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
    assert o_metrics.scheduled_tasks_count >= b_metrics.scheduled_tasks_count
    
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
