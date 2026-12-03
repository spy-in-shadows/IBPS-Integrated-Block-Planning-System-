"""
Full-dataset check for honest solver reporting (task P03).

Solves the 200-task / 72-block synthetic dataset with the default settings and checks
that the reported status, gap and timings are consistent with each other. It does not
assert OPTIMAL: that depends on the machine's cores and the configured worker count.
Deselect with `pytest -m "not slow"`.
"""

import pytest

from app.data.generator import generate_full_synthetic_dataset
from app.domain.enums import SolverStatus
from app.optimization.optimizer import BlockPlanOptimizer


# serial: asserts wall-clock time, so it must not share the CPU with xdist workers.
@pytest.mark.slow
@pytest.mark.serial
def test_full_dataset_reports_consistent_status_gap_and_timing():
    tasks, blocks, trains, goods = generate_full_synthetic_dataset(seed=42)
    optimizer = BlockPlanOptimizer(tasks, blocks, trains, goods)
    plan = optimizer.solve(enable_objective=True)

    assert plan.solver_status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)
    assert plan.optimality_gap_pct is not None and plan.optimality_gap_pct >= 0.0
    if plan.solver_status == SolverStatus.OPTIMAL:
        assert plan.optimality_gap_pct == 0.0
        assert plan.objective_breakdown.get("possession_pass_gap_pct", 0.0) == 0.0

    # Model build was ~0.10 s before P03 and ~0.03 s after; 1 s leaves room for slow CI.
    assert plan.model_build_seconds < 1.0
    solver_time = plan.objective_breakdown["solver_wall_time_seconds"]
    assert plan.wall_time_seconds >= solver_time + plan.model_build_seconds * 0.99

    cfg = optimizer.config
    time_cap = cfg.solver_settings.time_limit_seconds + cfg.possession_pass.time_limit_seconds
    assert solver_time <= time_cap + 2.0
