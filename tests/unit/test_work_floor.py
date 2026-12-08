"""
Same-work mode (P25): work_floor="best_baseline".

The three greedy baselines run first; the plan must do at least the best baseline's work
(critical tasks, integer-scaled priority, every critical task all three schedule), and the
possession pass then minimises block-hours with no floor on the first-pass objective.
"""

import pytest

from app.benchmark import benchmark_config
from app.config import WORK_FLOOR_BEST_BASELINE
from app.data.generator import generate_synthetic_scenario, get_demo_fixture_data
from app.domain.enums import Line, PlanHorizon, SolverStatus, TaskStatus
from app.domain.models import BlockPlan, PlanMetrics, ScheduledTask, is_critical
from app.metrics.evaluator import MetricsEvaluator
from app.optimization.baseline import solve_all_baselines
from app.optimization.optimizer import BlockPlanOptimizer
from app.optimization.work_floor import WorkFloor, best_baseline_work_floor, priority_points, scheduled_work

# serial: runs CP-SAT solves with wall-clock time limits.
pytestmark = pytest.mark.serial

MULT = 10


def _solve(data, **kwargs):
    tasks, blocks, trains, goods = data[:4]
    optimizer = BlockPlanOptimizer(tasks, blocks, trains, goods, config=benchmark_config(8, 60.0))
    plan = optimizer.solve(work_floor=WORK_FLOOR_BEST_BASELINE, **kwargs)
    return optimizer, plan


def _check_floors(optimizer: BlockPlanOptimizer, plan: BlockPlan) -> None:
    floor = optimizer.last_work_floor
    scheduled = {st.task_id for st in plan.scheduled_tasks}
    critical, points = scheduled_work(optimizer.task_map, scheduled, MULT)
    assert critical >= floor.min_critical
    assert points >= floor.min_priority_points
    assert set(floor.keep_scheduled) <= scheduled
    assert plan.work_floor == WORK_FLOOR_BEST_BASELINE
    assert plan.objective_breakdown["work_floor_critical_tasks"] == floor.min_critical
    assert plan.objective_breakdown["work_floor_priority_points"] == floor.min_priority_points
    assert plan.objective_breakdown["best_baseline_block_hours"] == floor.best_baseline_block_hours


def test_floor_is_the_best_baseline_on_each_measure():
    """Floors come from different baselines when they are best on different measures."""
    from app.domain.enums import PriorityBand, Severity

    fixture_tasks, fixture_blocks, *_ = get_demo_fixture_data()

    def task(base, tid, score, critical):
        return base.model_copy(update={
            "task_id": tid, "priority_score": score,
            "priority_band": PriorityBand.CRITICAL if critical else PriorityBand.ROUTINE,
            "severity": Severity.CRITICAL if critical else Severity.ROUTINE,
        })

    tasks = {t.task_id: t for t in [
        task(fixture_tasks[0], "A", 90.0, True), task(fixture_tasks[1], "B", 80.0, True),
        task(fixture_tasks[2], "C", 70.04, False),
    ]}
    # A both-lines block and an UP-line block (since P30 the fixture has no BOTH block, so
    # the first is a DN-line block widened to BOTH).
    b2 = next(b for b in fixture_blocks if b.line == Line.UP)
    b1 = next(b for b in fixture_blocks if b.line == Line.DN).model_copy(update={"line": Line.BOTH})
    blocks = {b1.block_id: b1, b2.block_id: b2}
    start = b1.start_time

    def plan(ids, used):
        return BlockPlan(
            plan_id="P", horizon=PlanHorizon.WEEKLY, generated_at=start,
            scheduled_tasks=[
                ScheduledTask(task_id=t, block_id=used[0], scheduled_start=start, scheduled_end=start,
                              status=TaskStatus.SCHEDULED, explanation="")
                for t in ids
            ],
            unscheduled_tasks=[], blocks_used=used, solver_status=SolverStatus.FEASIBLE,
            metrics=PlanMetrics(total_tasks=3, scheduled_tasks_count=len(ids), unscheduled_tasks_count=0,
                                total_critical_tasks=2, critical_tasks_completed=0, total_priority_score=0,
                                completed_priority_score=0, priority_score_completion_pct=0, blocks_used_count=1,
                                total_block_hours=0, train_conflicts_count=0, total_train_disruption_penalty=0,
                                average_block_utilization_pct=0, multi_department_clubbed_blocks_count=0),
        )

    floor = best_baseline_work_floor(
        tasks, blocks,
        {
            "x": plan(["A", "B"], [b1.block_id]),                # most critical tasks (2)
            "y": plan(["A", "C"], [b2.block_id]),                # 1 critical task
            "z": plan(["A", "B", "C"], [b1.block_id, b2.block_id]),  # most points, most hours
        },
        MULT,
    )
    assert floor.min_critical == 2
    assert floor.min_priority_points == 900 + 800 + 700  # 70.04 x 10 rounds to 700, as in the objective
    assert floor.keep_scheduled == ("A",)  # the only critical task every baseline schedules
    # Block-hours are line-weighted (P29): b1 takes both lines, b2 (UP only) half the corridor.
    assert (b1.line, b2.line) == (Line.BOTH, Line.UP)
    h1, h2 = b1.duration_hours, b2.duration_hours * 0.5
    assert floor.best_baseline_block_hours == min(h1, h2)
    assert floor.baselines["z"][2] == h1 + h2
    assert priority_points(tasks["C"], MULT) == 700


def test_same_work_on_the_demo_fixture_meets_the_floors_with_fewer_block_hours():
    optimizer, plan = _solve(get_demo_fixture_data())
    assert plan.solver_status == SolverStatus.OPTIMAL
    _check_floors(optimizer, plan)
    tasks, blocks, trains, goods, _ = get_demo_fixture_data()
    MetricsEvaluator(optimizer.tasks, blocks, trains, goods).evaluate_plan(plan)
    assert plan.metrics.total_block_hours < optimizer.last_work_floor.best_baseline_block_hours
    # Before P29 this test also required no more block-hours than the default (0% slack)
    # IBPS plan. With the fixture's real KYN-KJT trains the default plan leaves low-value
    # work unscheduled, so it does less work than the same-work plan and that comparison
    # no longer compares like with like; it was removed.


def test_same_work_matches_the_floors_on_a_synthetic_scenario():
    optimizer, plan = _solve(generate_synthetic_scenario(1234, n_tasks=40, n_corridors=4))
    assert plan.solver_status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)
    _check_floors(optimizer, plan)


def test_same_work_ignores_work_slack_and_has_no_objective_floor():
    optimizer, plan = _solve(get_demo_fixture_data(), objective_retention_ratio=0.9)
    _, plan0 = _solve(get_demo_fixture_data())
    assert "primary_pass_objective_floor" not in plan.objective_breakdown
    assert plan.objective_breakdown["possession_pass_applied"] == 1.0
    assert {st.task_id for st in plan.scheduled_tasks} == {st.task_id for st in plan0.scheduled_tasks}
    assert plan.blocks_used == plan0.blocks_used


def test_impossible_floor_is_reported_infeasible(monkeypatch):
    tasks, blocks, trains, goods, _ = get_demo_fixture_data()
    optimizer = BlockPlanOptimizer(tasks, blocks, trains, goods, config=benchmark_config(8, 60.0))
    n_critical = sum(1 for t in optimizer.tasks if is_critical(t))
    impossible = WorkFloor(min_critical=n_critical + 1, min_priority_points=0, keep_scheduled=(),
                           best_baseline_block_hours=10.0)
    monkeypatch.setattr(optimizer, "best_baseline_floor", lambda horizon=None: impossible)
    plan = optimizer.solve(work_floor=WORK_FLOOR_BEST_BASELINE)
    assert plan.solver_status == SolverStatus.INFEASIBLE
    assert plan.scheduled_tasks == []
    assert any(w.startswith("Same-work mode: no plan does at least") for w in plan.warnings)


def test_invalid_work_floor_and_pure_csp_are_rejected():
    tasks, blocks, trains, goods, _ = get_demo_fixture_data()
    optimizer = BlockPlanOptimizer(tasks, blocks, trains, goods)
    with pytest.raises(ValueError, match="work_floor must be one of"):
        optimizer.solve(work_floor="greedy")
    with pytest.raises(ValueError, match="needs the objective"):
        optimizer.solve(enable_objective=False, work_floor=WORK_FLOOR_BEST_BASELINE)


def test_floor_uses_the_same_baselines_as_the_benchmark():
    tasks, blocks, trains, goods, _ = get_demo_fixture_data()
    optimizer = BlockPlanOptimizer(tasks, blocks, trains, goods, config=benchmark_config(8, 60.0))
    floor = optimizer.best_baseline_floor()
    plans = solve_all_baselines(optimizer.tasks, blocks, trains, goods)
    assert set(floor.baselines) == set(plans)
    assert floor.min_critical == max(
        sum(1 for st in p.scheduled_tasks if is_critical(optimizer.task_map[st.task_id])) for p in plans.values()
    )
