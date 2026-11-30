"""
Full-dataset guard for the possession-minimising second pass (task P02).

Runs the baseline and the two-pass CP-SAT optimizer on the 200-task / 72-block
synthetic dataset and checks the acceptance claims: fewer block-hours than the
baseline, no fewer critical tasks cleared, and the whole run inside 60 s.

Takes about 40 s (30 s pass-1 time limit + 10 s pass-2 time limit). Deselect with
`pytest -m "not slow"` for a quick run.
"""

import time

import pytest

from app.data.generator import generate_full_synthetic_dataset
from app.metrics.evaluator import MetricsEvaluator
from app.optimization.baseline import BaselineScheduler
from app.optimization.optimizer import BlockPlanOptimizer


@pytest.mark.slow
def test_full_dataset_saves_possession_hours_vs_baseline():
    tasks, blocks, trains, goods = generate_full_synthetic_dataset(seed=42)
    evaluator = MetricsEvaluator(tasks, blocks, trains, goods)

    started = time.perf_counter()
    baseline = BaselineScheduler(tasks, blocks, trains, goods).solve()
    evaluator.evaluate_plan(baseline)
    optimized = BlockPlanOptimizer(tasks, blocks, trains, goods).solve(enable_objective=True)
    evaluator.evaluate_plan(optimized)
    elapsed = time.perf_counter() - started

    assert optimized.objective_breakdown["possession_pass_applied"] == 1.0
    assert optimized.metrics.total_block_hours < baseline.metrics.total_block_hours
    assert optimized.metrics.critical_tasks_completed >= baseline.metrics.critical_tasks_completed
    assert (
        optimized.metrics.priority_score_completion_pct
        >= baseline.metrics.priority_score_completion_pct
    )
    assert elapsed < 60.0, f"full-dataset baseline + optimizer took {elapsed:.1f}s"
