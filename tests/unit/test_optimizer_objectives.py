"""
Unit tests for CP-SAT Optimizer Objective Terms.
Tests clubbing bonus, priority maximization, and incremental objective behavior.
"""

from datetime import datetime, timedelta
from app.core.clock import IST
from app.domain.models import MaintenanceTask, BlockWindow
from app.domain.enums import Department, Severity, SolverStatus
from app.optimization.optimizer import BlockPlanOptimizer
import pytest

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial


def test_cross_department_clubbing_incentive():
    """
    Given 1 block that accommodates both Engg and S&T tasks vs separate isolated options,
    the optimizer should choose to club them into the shared block to earn the clubbing bonus.
    """
    base_t = datetime(2026, 9, 1, 0, 0, tzinfo=IST)
    task_eng = MaintenanceTask(
        task_id="T-ENG",
        department=Department.ENGINEERING,
        asset_id="AST-1",
        asset_type="RAIL",
        corridor_id="KYN-PUN",
        location="KM 100",
        defect_type="TRACK_MAINT",
        severity=Severity.MAJOR,
        criticality=70.0,
        safety_risk=70.0,
        estimated_duration_min=60,
        crew_required=3,
        earliest_start=base_t,
        deadline=base_t + timedelta(days=2),
    )
    task_snt = MaintenanceTask(
        task_id="T-SNT",
        department=Department.S_AND_T,
        asset_id="AST-2",
        asset_type="SIGNAL",
        corridor_id="KYN-PUN",
        location="KM 100",
        defect_type="POINT_MAINT",
        severity=Severity.MAJOR,
        criticality=70.0,
        safety_risk=70.0,
        estimated_duration_min=60,
        crew_required=2,
        earliest_start=base_t,
        deadline=base_t + timedelta(days=2),
    )

    shared_block = BlockWindow(
        block_id="B-SHARED",
        corridor_id="KYN-PUN",
        start_time=base_t + timedelta(hours=1),
        end_time=base_t + timedelta(hours=4),
        available_capacity=4,
        resource_capacity=10,
        permitted_departments=[Department.ENGINEERING, Department.S_AND_T],
    )

    optimizer = BlockPlanOptimizer([task_eng, task_snt], [shared_block], [], [])
    plan = optimizer.solve(enable_objective=True)

    assert plan.solver_status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)
    assert len(plan.scheduled_tasks) == 2
    assert plan.scheduled_tasks[0].block_id == "B-SHARED"
    assert plan.scheduled_tasks[1].block_id == "B-SHARED"


def _evaluated_plans(demo_fixture, config=None, **solve_kwargs):
    from app.metrics.evaluator import MetricsEvaluator
    from app.optimization.baseline import BaselineScheduler

    args = (demo_fixture["tasks"], demo_fixture["blocks"], demo_fixture["trains"], demo_fixture["goods"])
    evaluator = MetricsEvaluator(*args)
    baseline = BaselineScheduler(*args).solve()
    evaluator.evaluate_plan(baseline)
    optimized = BlockPlanOptimizer(*args, config=config).solve(enable_objective=True, **solve_kwargs)
    evaluator.evaluate_plan(optimized)
    return baseline, optimized


def test_possession_pass_uses_no_more_block_hours_than_baseline_on_fixture(demo_fixture):
    """
    The lexicographic second pass must not use more possession time than the first-fit
    baseline on the demo fixture, nor clear fewer critical tasks, and must club more
    departments in the same section.

    On the one-week fixture the siloed baseline books each department's request into its
    earliest free night, so work on the same section is spread over several possessions;
    the optimiser serves it from one shared possession and uses fewer block-hours.
    Since P30 the fixture's KYN-PUN windows are the real KYN-KJT timetable's gaps, so no
    plan hits a train (P29, with trains in every KYN-PUN night block, asserted fewer train
    conflicts than the baseline; both are now 0) and the optimiser again fulfils at least
    the baseline's priority (a claim P29 had removed).
    """
    baseline, optimized = _evaluated_plans(demo_fixture, block_timing="fixed")

    assert optimized.solver_status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)
    assert optimized.objective_breakdown["possession_pass_applied"] == 1.0
    assert optimized.metrics.total_block_hours <= baseline.metrics.total_block_hours
    assert optimized.metrics.blocks_used_count <= baseline.metrics.blocks_used_count
    assert (
        optimized.metrics.multi_department_clubbed_blocks_count
        > baseline.metrics.multi_department_clubbed_blocks_count
    )
    assert optimized.metrics.critical_tasks_completed >= baseline.metrics.critical_tasks_completed
    assert optimized.metrics.priority_score_completion_pct >= baseline.metrics.priority_score_completion_pct
    assert optimized.metrics.train_conflicts_count == baseline.metrics.train_conflicts_count == 0


def test_default_slack_clears_more_critical_work_on_fixture(demo_fixture):
    """At 0% work slack the optimiser clears more critical tasks than the baseline, with at
    least its task count and priority, and neither plan runs a block through a train.

    P29 (trains in every KYN-PUN night block) dropped the task-count and priority claims
    and asserted fewer train conflicts and less disruption instead. Since P30 KYN-PUN's
    windows are its timetable's gaps: both plans hit 0 trains, and the dropped claims
    hold again.
    """
    baseline, optimized = _evaluated_plans(demo_fixture, block_timing="fixed")
    assert optimized.metrics.critical_tasks_completed > baseline.metrics.critical_tasks_completed
    assert optimized.metrics.scheduled_tasks_count >= baseline.metrics.scheduled_tasks_count
    assert optimized.metrics.priority_score_completion_pct >= baseline.metrics.priority_score_completion_pct
    assert optimized.metrics.train_conflicts_count == baseline.metrics.train_conflicts_count == 0
    assert optimized.metrics.total_train_disruption_penalty == baseline.metrics.total_train_disruption_penalty == 0


def test_possession_pass_respects_objective_floor_and_critical_count(demo_fixture):
    """Pass 2 may trade at most (1 - retention ratio) of the pass-1 objective, never critical tasks."""
    from app.config import settings

    _, single = _evaluated_plans(demo_fixture, minimize_possession=False)
    _, lexi = _evaluated_plans(demo_fixture)

    assert "possession_pass_applied" not in single.objective_breakdown
    breakdown = lexi.objective_breakdown
    primary = breakdown["primary_pass_objective_value"]
    ratio = settings.possession_pass.objective_retention_ratio

    assert primary == single.objective_breakdown["total_objective_value"]
    assert breakdown["primary_pass_objective_floor"] >= primary - abs(primary) * (1.0 - ratio)
    assert breakdown["total_objective_value"] >= breakdown["primary_pass_objective_floor"]
    # Line-weighted as the metrics are, also when every block is single-line (the P30 fixture);
    # the metric is rounded to 2 decimals.
    assert breakdown["primary_pass_block_hours"] == pytest.approx(single.metrics.total_block_hours, abs=0.005)
    assert lexi.metrics.total_block_hours <= single.metrics.total_block_hours
    assert lexi.metrics.critical_tasks_completed >= single.metrics.critical_tasks_completed


def test_possession_pass_is_noop_when_retention_is_100_percent(demo_fixture):
    """With a 100% floor the second pass may not give up any objective, so it keeps pass-1 quality."""
    from app.config import AppConfig, PossessionPassSettings

    cfg = AppConfig(possession_pass=PossessionPassSettings(objective_retention_ratio=1.0))
    args = (demo_fixture["tasks"], demo_fixture["blocks"], demo_fixture["trains"], demo_fixture["goods"])
    plan = BlockPlanOptimizer(*args, config=cfg).solve(enable_objective=True)

    breakdown = plan.objective_breakdown
    assert breakdown["possession_pass_applied"] == 1.0
    assert breakdown["total_objective_value"] >= breakdown["primary_pass_objective_value"]


def test_possession_pass_drops_redundant_block():
    """
    One task fits in either a 2 h or a 6 h block. With the pass-1 block-hour penalty
    switched off, pass 1 is indifferent between them; the second pass must pick the
    shorter possession.
    """
    from app.config import AppConfig, OptimizationObjectiveWeights

    cfg = AppConfig(objective_weights=OptimizationObjectiveWeights(block_usage_penalty_per_hour=0))
    base_t = datetime(2026, 9, 1, 0, 0, tzinfo=IST)
    task = MaintenanceTask(
        task_id="T-1",
        department=Department.ENGINEERING,
        asset_id="AST-1",
        asset_type="RAIL",
        corridor_id="KYN-PUN",
        location="KM 100",
        defect_type="TRACK_MAINT",
        severity=Severity.MAJOR,
        criticality=70.0,
        safety_risk=70.0,
        estimated_duration_min=60,
        crew_required=2,
        earliest_start=base_t,
        deadline=base_t + timedelta(days=2),
    )
    short_block = BlockWindow(
        block_id="B-SHORT",
        corridor_id="KYN-PUN",
        start_time=base_t + timedelta(hours=1),
        end_time=base_t + timedelta(hours=3),
        available_capacity=2,
        resource_capacity=10,
        permitted_departments=[Department.ENGINEERING],
    )
    long_block = short_block.model_copy(update={
        "block_id": "B-LONG",
        "start_time": base_t + timedelta(hours=5),
        "end_time": base_t + timedelta(hours=11),
    })

    optimizer = BlockPlanOptimizer([task], [long_block, short_block], [], [], config=cfg)
    plan = optimizer.solve(enable_objective=True, block_timing="fixed")

    assert plan.objective_breakdown["possession_pass_applied"] == 1.0
    assert plan.blocks_used == ["B-SHORT"]
    assert plan.metrics.total_block_hours == 2.0


def test_possession_pass_keeps_pinned_what_if_assignments():
    """
    In a what-if replan, pass 2 must not drop or move pinned work that pass 1 kept,
    even when releasing that work's block would save possession hours within the
    allowed objective loss. Without pins the same block is released (control case).
    """
    from app.config import AppConfig, PossessionPassSettings

    base_t = datetime(2026, 9, 1, 0, 0, tzinfo=IST)

    def make_task(task_id, severity, score):
        return MaintenanceTask(
            task_id=task_id,
            department=Department.ENGINEERING,
            asset_id=f"AST-{task_id}",
            asset_type="RAIL",
            corridor_id="KYN-PUN",
            location="KM 100",
            defect_type="TRACK_MAINT",
            severity=severity,
            criticality=score,
            safety_risk=score,
            estimated_duration_min=60,
            crew_required=1,
            earliest_start=base_t,
            deadline=base_t + timedelta(days=2),
        )

    high_tasks = [make_task(f"T-HIGH-{i}", Severity.MAJOR, 90.0) for i in range(4)]
    low_task = make_task("T-LOW", Severity.ROUTINE, 30.0)
    main_block = BlockWindow(
        block_id="B-MAIN",
        corridor_id="KYN-PUN",
        start_time=base_t + timedelta(hours=1),
        end_time=base_t + timedelta(hours=4),
        available_capacity=4,
        resource_capacity=10,
        permitted_departments=[Department.ENGINEERING],
    )
    extra_block = main_block.model_copy(update={
        "block_id": "B-EXTRA",
        "start_time": base_t + timedelta(hours=6),
        "end_time": base_t + timedelta(hours=12),
        "available_capacity": 1,
    })
    # A loose floor makes releasing B-EXTRA affordable for pass 2.
    cfg = AppConfig(possession_pass=PossessionPassSettings(objective_retention_ratio=0.5))
    tasks = high_tasks + [low_task]
    blocks = [main_block, extra_block]

    unpinned = BlockPlanOptimizer(tasks, blocks, [], [], config=cfg).solve(enable_objective=True, block_timing="fixed")
    assert unpinned.objective_breakdown["primary_pass_block_hours"] == 9.0
    assert unpinned.blocks_used == ["B-MAIN"]  # control: pass 2 releases B-EXTRA without pins

    pins = {t.task_id: "B-MAIN" for t in high_tasks}
    pins["T-LOW"] = "B-EXTRA"
    pinned = BlockPlanOptimizer(tasks, blocks, [], [], config=cfg).solve(
        enable_objective=True, pinned_assignments=pins, block_timing="fixed"
    )
    assert pinned.objective_breakdown["possession_pass_applied"] == 1.0
    assert pinned.objective_breakdown["primary_pass_pinned_kept"] == 5.0
    assignments = {st.task_id: st.block_id for st in pinned.scheduled_tasks}
    assert assignments == pins
