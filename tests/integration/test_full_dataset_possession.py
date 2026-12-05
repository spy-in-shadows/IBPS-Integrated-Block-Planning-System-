"""
Full-dataset guard for the possession-minimising second pass (task P02).

Runs the baseline and the two-pass CP-SAT optimizer on the 200-task / 72-block
synthetic dataset and checks the acceptance claims: fewer block-hours than the
baseline, more critical tasks cleared, more same-section clubbed blocks, and the
whole run inside the solver's configured time budget.

The optimizer runs the API default (flexible block timing) and the baseline here keeps
every used block for its whole window, so the block-hour check guards the possession pass;
it is not a claim about the saving from flexible timing. That saving is only claimed
against baselines with trimmed possessions (P27), in results/block_timing.md and the
"Flexible timing (trimmed baselines)" section of results/benchmark.md.

Bounded by the two CP-SAT time limits (30 s + 30 s by default) plus model building. Deselect with `pytest -m "not slow"`.
"""

import time

from app.config import PossessionPassSettings, SolverSettings

import pytest

from app.data.generator import generate_full_synthetic_dataset
from app.metrics.evaluator import MetricsEvaluator
from app.optimization.baseline import BaselineScheduler
from app.optimization.optimizer import BlockPlanOptimizer

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial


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
    assert optimized.metrics.critical_tasks_completed > baseline.metrics.critical_tasks_completed
    assert (
        optimized.metrics.multi_department_clubbed_blocks_count
        > baseline.metrics.multi_department_clubbed_blocks_count
    )
    # The possession pass may give up at most (1 - retention ratio) of the pass-1 objective
    # to release blocks (nothing at the default ratio 1.0, i.e. 0% work slack). The baseline
    # runs crews one after another inside a block too and can place more routine tasks, so
    # the optimiser's priority-% may fall slightly below it; the gap is held to a small
    # margin so a real regression still fails here.
    breakdown = optimized.objective_breakdown
    assert breakdown["total_objective_value"] >= breakdown["primary_pass_objective_floor"]
    assert (
        optimized.metrics.priority_score_completion_pct
        >= baseline.metrics.priority_score_completion_pct - 5.0
    )
    # Pass 2 cannot close its proof on this dataset and runs to its time limit, so the
    # wall time is bounded by the two configured CP-SAT limits (30 s + 30 s by default)
    # plus model building and the baseline, not by a fixed 60 s: with 4 search workers
    # (a GitHub runner) pass 1 can also run to its limit and the total reaches ~60 s.
    budget = SolverSettings().time_limit_seconds + PossessionPassSettings().time_limit_seconds + 10.0
    assert elapsed < budget, f"full-dataset baseline + optimizer took {elapsed:.1f}s (budget {budget:.0f}s)"
