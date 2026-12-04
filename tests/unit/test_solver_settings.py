"""
Solver settings and honest solve reporting (task P03).

Covers:
- CP-SAT worker count and time limits are read from environment variables.
- The optimizer reports solver_status, wall_time_seconds, model_build_seconds and
  optimality_gap_pct on the plan and the diagnostic report.
- The per-block train-conflict cache in the candidate model returns the same answer
  as an uncached scan.
"""

import pytest
from pydantic import ValidationError

from app.config import (
    AppConfig,
    DEFAULT_POSSESSION_TIME_LIMIT_SECONDS,
    DEFAULT_SOLVER_TIME_LIMIT_SECONDS,
    DEFAULT_SOLVER_WORKERS,
    ENV_POSSESSION_TIME_LIMIT,
    ENV_SOLVER_TIME_LIMIT,
    ENV_SOLVER_WORKERS,
    PossessionPassSettings,
    SolverSettings,
)
from app.domain.enums import SolverStatus
from app.optimization.candidate_model import CandidateModel
from app.optimization.optimizer import BlockPlanOptimizer

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial


@pytest.fixture
def clean_solver_env(monkeypatch):
    for name in (ENV_SOLVER_WORKERS, ENV_SOLVER_TIME_LIMIT, ENV_POSSESSION_TIME_LIMIT):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


# ─── Env-configurable settings ────────────────────────────────────────────────

def test_solver_settings_defaults_without_env(clean_solver_env):
    s = SolverSettings()
    assert DEFAULT_SOLVER_WORKERS == 8
    assert s.num_search_workers == DEFAULT_SOLVER_WORKERS
    assert s.time_limit_seconds == DEFAULT_SOLVER_TIME_LIMIT_SECONDS
    assert PossessionPassSettings().time_limit_seconds == DEFAULT_POSSESSION_TIME_LIMIT_SECONDS


def test_solver_settings_read_from_env(clean_solver_env):
    clean_solver_env.setenv(ENV_SOLVER_WORKERS, "2")
    clean_solver_env.setenv(ENV_SOLVER_TIME_LIMIT, "12.5")
    clean_solver_env.setenv(ENV_POSSESSION_TIME_LIMIT, "4")
    cfg = AppConfig()
    assert cfg.solver_settings.num_search_workers == 2
    assert cfg.solver_settings.time_limit_seconds == 12.5
    assert cfg.possession_pass.time_limit_seconds == 4.0


def test_blank_env_falls_back_to_default(clean_solver_env):
    clean_solver_env.setenv(ENV_SOLVER_WORKERS, "  ")
    assert SolverSettings().num_search_workers == DEFAULT_SOLVER_WORKERS


@pytest.mark.parametrize("name,value", [
    (ENV_SOLVER_WORKERS, "eight"),
    (ENV_SOLVER_WORKERS, "2.5"),
    (ENV_SOLVER_TIME_LIMIT, "fast"),
])
def test_malformed_env_raises_with_variable_name(clean_solver_env, name, value):
    clean_solver_env.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        AppConfig()


@pytest.mark.parametrize("name,value", [
    (ENV_SOLVER_WORKERS, "0"),
    (ENV_SOLVER_TIME_LIMIT, "0"),
    (ENV_POSSESSION_TIME_LIMIT, "-1"),
])
def test_out_of_range_env_is_rejected(clean_solver_env, name, value):
    clean_solver_env.setenv(name, value)
    with pytest.raises(ValidationError):
        AppConfig()


def test_optimizer_uses_configured_workers_and_limit(demo_fixture, clean_solver_env):
    clean_solver_env.setenv(ENV_SOLVER_WORKERS, "3")
    clean_solver_env.setenv(ENV_SOLVER_TIME_LIMIT, "7")
    optimizer = BlockPlanOptimizer(
        demo_fixture["tasks"], demo_fixture["blocks"], demo_fixture["trains"], demo_fixture["goods"],
        config=AppConfig(),
    )
    optimizer.solve(enable_objective=True)
    report = optimizer.last_diagnostic_report
    assert report.num_search_workers == 3
    assert report.time_limit_seconds == 7.0


def test_deterministic_time_limit_reaches_every_cp_sat_pass(demo_fixture, monkeypatch):
    """P26: the optional deterministic-time budget is set on both passes; unset by default."""
    from ortools.sat.python import cp_model

    seen = []
    original = cp_model.CpSolver.Solve

    def recording_solve(self, model, *args, **kwargs):
        seen.append(self.parameters.max_deterministic_time)
        return original(self, model, *args, **kwargs)

    monkeypatch.setattr(cp_model.CpSolver, "Solve", recording_solve)
    fx = demo_fixture
    config = AppConfig(solver_settings=SolverSettings(deterministic_time_limit=50.0, deterministic_search=True))
    plan = BlockPlanOptimizer(fx["tasks"], fx["blocks"], fx["trains"], fx["goods"], config=config).solve()
    assert plan.solver_status == SolverStatus.OPTIMAL
    assert len(seen) == 2 and seen == [50.0, 50.0]

    seen.clear()
    BlockPlanOptimizer(fx["tasks"], fx["blocks"], fx["trains"], fx["goods"], config=AppConfig()).solve()
    assert SolverSettings().deterministic_time_limit is None
    assert seen and all(v > 1e9 for v in seen)  # CP-SAT's default: no budget

    with pytest.raises(ValidationError):
        SolverSettings(deterministic_time_limit=0)


# ─── Honest solve reporting ───────────────────────────────────────────────────

def _optimizer(fx):
    return BlockPlanOptimizer(fx["tasks"], fx["blocks"], fx["trains"], fx["goods"])


def test_plan_reports_status_gap_and_timings(demo_fixture):
    optimizer = _optimizer(demo_fixture)
    plan = optimizer.solve(enable_objective=True)

    # The 21-task fixture is small enough to prove optimal.
    assert plan.solver_status == SolverStatus.OPTIMAL
    assert plan.optimality_gap_pct == 0.0
    assert plan.wall_time_seconds is not None and plan.wall_time_seconds > 0
    assert plan.model_build_seconds is not None and 0 < plan.model_build_seconds <= plan.wall_time_seconds
    # End-to-end time includes every CP-SAT pass.
    assert plan.wall_time_seconds >= plan.objective_breakdown["solver_wall_time_seconds"]
    assert plan.objective_breakdown["primary_pass_gap_pct"] == 0.0
    assert "wall_time_seconds" not in plan.objective_breakdown

    report = optimizer.last_diagnostic_report
    assert report.solver_status == plan.solver_status
    assert report.optimality_gap_pct == plan.optimality_gap_pct
    assert report.wall_time_seconds == plan.wall_time_seconds
    assert report.model_build_seconds == plan.model_build_seconds


def test_pure_csp_has_no_gap(demo_fixture):
    plan = _optimizer(demo_fixture).solve(enable_objective=False)
    assert plan.solver_status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)
    assert plan.optimality_gap_pct is None
    assert plan.wall_time_seconds is not None and plan.wall_time_seconds > 0


@pytest.mark.parametrize("objective,bound,expected", [
    (100.0, 100.0, 0.0),
    (100.0, 110.0, 10.0),
    (-200.0, -150.0, 25.0),
    (0.0, 5.0, 500.0),  # denominator floored at 1 to avoid division by zero
])
def test_gap_pct(objective, bound, expected):
    assert BlockPlanOptimizer._gap_pct(objective, bound) == pytest.approx(expected)


def test_unscheduled_reasons_match_candidate_model(demo_fixture):
    """Unscheduled diagnostics now come from the build-time index; they must match a fresh scan."""
    optimizer = _optimizer(demo_fixture)
    plan = optimizer.solve(enable_objective=True)
    details = optimizer.last_diagnostic_report.unscheduled_tasks_details
    fresh = CandidateModel(demo_fixture["tasks"], demo_fixture["blocks"], demo_fixture["trains"], demo_fixture["goods"])
    for t_id in plan.unscheduled_tasks:
        blocks = fresh.get_feasible_blocks_for_task(t_id)
        if blocks:
            assert details[t_id] == [f"COMPETED_OUT_BY_HIGHER_PRIORITY_TASKS (Feasible blocks: {', '.join(blocks)})"]
        else:
            assert details[t_id] == ["NO_FEASIBLE_BLOCKS_MEETING_PHYSICAL_OR_TRAIN_CONSTRAINTS"]


# ─── Candidate model train-conflict cache ─────────────────────────────────────

def test_train_conflict_cache_matches_uncached_scan(demo_fixture):
    model = CandidateModel(demo_fixture["tasks"], demo_fixture["blocks"], demo_fixture["trains"], demo_fixture["goods"])
    for block in demo_fixture["blocks"]:
        first = model.has_hard_train_conflict(block)
        uncached = CandidateModel([], [block], demo_fixture["trains"], []).has_hard_train_conflict(block)
        assert first == uncached
        # Mutating a returned list must not corrupt the cached answer.
        first[1].append("tampered")
        assert model.has_hard_train_conflict(block) == uncached


def test_train_conflict_cache_respects_changed_block_times(demo_fixture):
    """A block with the same id but different times must not reuse a stale cache entry."""
    model = CandidateModel(demo_fixture["tasks"], demo_fixture["blocks"], demo_fixture["trains"], demo_fixture["goods"])
    conflicting = [b for b in demo_fixture["blocks"] if model.has_hard_train_conflict(b)[0]]
    if not conflicting:
        pytest.skip("demo fixture has no premium-train conflict block")
    block = conflicting[0]
    trains_on_corridor = [t for t in demo_fixture["trains"] if t.corridor_id == block.corridor_id]
    latest_end = max(t.end_time for t in trains_on_corridor)
    moved = block.model_copy(update={
        "start_time": latest_end + (block.end_time - block.start_time),
        "end_time": latest_end + 2 * (block.end_time - block.start_time),
    })
    assert model.has_hard_train_conflict(moved) == (False, [])
