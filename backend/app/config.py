"""
IBPS Configuration Module
Contains priority weights, solver parameters, scoring thresholds, and system constants.
"""

import os
from typing import Literal

from pydantic import BaseModel, Field


# Environment variables that override the CP-SAT solver settings. They are read each
# time a SolverSettings is created, so a fresh AppConfig() picks up the current values.
ENV_SOLVER_WORKERS = "IBPS_SOLVER_WORKERS"
ENV_SOLVER_TIME_LIMIT = "IBPS_SOLVER_TIME_LIMIT_SECONDS"
ENV_POSSESSION_TIME_LIMIT = "IBPS_POSSESSION_TIME_LIMIT_SECONDS"

DEFAULT_SOLVER_WORKERS = 8
DEFAULT_SOLVER_TIME_LIMIT_SECONDS = 30.0
DEFAULT_POSSESSION_TIME_LIMIT_SECONDS = 30.0


def _env_number(name: str, default, cast):
    """Read a numeric env var; unset or blank means `default`. A malformed value raises."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return cast(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable {name}={raw!r} is not a valid {cast.__name__}") from exc


class PriorityScoringWeights(BaseModel):
    """Weights for explainable priority scoring. Must sum to 1.0."""
    w_severity: float = Field(default=0.25, description="Weight for defect severity")
    w_criticality: float = Field(default=0.25, description="Weight for asset criticality")
    w_safety_risk: float = Field(default=0.25, description="Weight for safety risk level")
    w_overdue: float = Field(default=0.15, description="Weight for overdue days")
    w_traffic_criticality: float = Field(default=0.10, description="Weight for corridor traffic criticality")

    def validate_weights(self) -> bool:
        return abs((self.w_severity + self.w_criticality + self.w_safety_risk + 
                    self.w_overdue + self.w_traffic_criticality) - 1.0) < 1e-4


class PriorityThresholds(BaseModel):
    """Score thresholds for priority band classification [0, 100]."""
    critical: float = 80.0
    high: float = 60.0
    medium: float = 40.0
    routine: float = 0.0


class OptimizationObjectiveWeights(BaseModel):
    """Weights for soft objective terms in CP-SAT optimizer (scaled to integers in solver)."""
    priority_completion_multiplier: int = Field(default=10, description="Multiplier for task priority score")
    critical_completion_bonus: int = Field(default=500, description="Bonus for completing a CRITICAL priority task")
    clubbing_bonus_per_extra_dept: int = Field(default=350, description="Bonus per extra department sharing the same block window")
    block_usage_penalty_per_hour: int = Field(default=40, description="Penalty per hour of block closure activated")
    train_disruption_penalty_multiplier: int = Field(default=15, description="Penalty multiplier for train disruption")
    goods_traffic_penalty_multiplier: int = Field(default=10, description="Penalty multiplier for goods traffic disruption")
    unscheduled_critical_penalty: int = Field(default=800, description="Heavy penalty for leaving a CRITICAL task unscheduled")


class SolverSettings(BaseModel):
    """CP-SAT Solver settings."""
    time_limit_seconds: float = Field(
        default_factory=lambda: _env_number(ENV_SOLVER_TIME_LIMIT, DEFAULT_SOLVER_TIME_LIMIT_SECONDS, float),
        validate_default=True,
        gt=0.0,
        description=f"First-pass CP-SAT time limit. Env: {ENV_SOLVER_TIME_LIMIT}",
    )
    num_search_workers: int = Field(
        default_factory=lambda: _env_number(ENV_SOLVER_WORKERS, DEFAULT_SOLVER_WORKERS, int),
        validate_default=True,
        ge=1,
        description=f"CP-SAT parallel search workers. Env: {ENV_SOLVER_WORKERS}",
    )
    log_search_progress: bool = False
    random_seed: int = 42
    deterministic_search: bool = Field(
        default=False,
        description=(
            "Run CP-SAT's parallel workers in deterministic interleaved mode (interleave_search), "
            "so the same model and seed return the same solution on every run. Slower; used by "
            "the benchmark (app.benchmark). Reproducible only while the time limit is not reached."
        ),
    )


class PossessionPassSettings(BaseModel):
    """
    Lexicographic second CP-SAT pass that minimises possession (block) hours.

    Pass 1 maximises the weighted objective. Pass 2 keeps that objective at or above
    `objective_retention_ratio` of the pass-1 value, keeps at least as many critical
    tasks scheduled as pass 1, and minimises the total duration of the blocks used.
    """
    enabled: bool = Field(default=True, description="Run the possession-minimising second pass by default")
    objective_retention_ratio: float = Field(
        default=0.97, gt=0.0, le=1.0,
        description="Pass-2 floor on the pass-1 objective, as a fraction of the pass-1 value (0.97 = may give up at most 3%)",
    )
    time_limit_seconds: float = Field(
        default_factory=lambda: _env_number(ENV_POSSESSION_TIME_LIMIT, DEFAULT_POSSESSION_TIME_LIMIT_SECONDS, float),
        validate_default=True,
        gt=0.0,
        description=f"CP-SAT time limit for the second pass. Env: {ENV_POSSESSION_TIME_LIMIT}",
    )


BLOCK_TIMING_FIXED = "fixed"
BLOCK_TIMING_FLEXIBLE = "flexible"


class BlockTimingSettings(BaseModel):
    """
    How the optimiser treats block windows.

    - "flexible": each block window is an envelope. The solver chooses when the
      possession starts and how long it lasts (a run of `slot_minutes` slots, at least
      `min_block_minutes`, inside one traffic gap with no priority-1 train). Block-hour,
      train-disruption and goods penalties are charged on the chosen interval only.
    - "fixed": a used block is possessed for its whole window, and a window that
      overlaps a priority-1 train cannot be used (the behaviour before flexible timing).
    """
    mode: Literal["flexible", "fixed"] = Field(default=BLOCK_TIMING_FLEXIBLE, description="'flexible' or 'fixed'")
    slot_minutes: int = Field(default=15, ge=1, le=60, description="Grid step of chosen block starts and lengths")
    min_block_minutes: int = Field(default=60, ge=1, description="Shortest possession the solver may choose")


class AppConfig(BaseModel):
    priority_weights: PriorityScoringWeights = PriorityScoringWeights()
    priority_thresholds: PriorityThresholds = PriorityThresholds()
    objective_weights: OptimizationObjectiveWeights = OptimizationObjectiveWeights()
    # default_factory so every AppConfig() re-reads the solver env vars.
    solver_settings: SolverSettings = Field(default_factory=SolverSettings)
    possession_pass: PossessionPassSettings = Field(default_factory=PossessionPassSettings)
    block_timing: BlockTimingSettings = Field(default_factory=BlockTimingSettings)


# Global default configuration instance
settings = AppConfig()
