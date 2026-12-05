"""
IBPS settings - the one configuration module for the backend.

- ``ServerSettings`` / ``server_settings``: host, port and CORS origins for the FastAPI
  server, read from environment variables by pydantic-settings.
- ``AppConfig`` / ``settings``: priority weights, solver parameters, scoring thresholds
  and block-timing settings. The CP-SAT time limits and worker count are read from
  environment variables each time an ``AppConfig`` is created.

Importing this module loads ``.env`` (repository root) and then ``backend/.env`` into the
process environment, without overriding variables that are already set. So the database
(``app.db.config``) and login (``app.auth.settings``) settings see the same values.
"""

import os
from contextvars import ContextVar
from pathlib import Path
from typing import Annotated, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
ENV_FILES = (REPO_ROOT / ".env", BACKEND_DIR / ".env")


def load_env_files() -> None:
    """Copy ``.env`` values into ``os.environ`` (the root file wins; real env vars win over both)."""
    from dotenv import load_dotenv

    for path in ENV_FILES:
        if path.is_file():
            load_dotenv(path, override=False)


load_env_files()


# ─── Server ───────────────────────────────────────────────────────────────────

APP_NAME = "IBPS — Integrated Block Planning System"
APP_VERSION = "1.0.0"
API_PREFIX = "/api"

DEFAULT_CORS_ORIGINS = (
    "http://localhost:3000,http://127.0.0.1:3000,"
    "http://localhost:5173,http://127.0.0.1:5173,"
    "http://localhost:8000,http://127.0.0.1:8000"
)


class ServerSettings(BaseSettings):
    """FastAPI server and CORS settings. Env: ``HOST``, ``PORT``, ``CORS_ORIGINS``."""

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)
    # Comma-separated in the environment (NoDecode: not parsed as JSON).
    cors_origins: Annotated[List[str], NoDecode] = Field(
        default_factory=lambda: ServerSettings._split_origins(DEFAULT_CORS_ORIGINS)
    )

    @staticmethod
    def _split_origins(raw: str) -> List[str]:
        return [origin.strip() for origin in raw.split(",") if origin.strip()]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_origins(cls, value):
        if isinstance(value, str):
            return cls._split_origins(value)
        return value

    # Kept on the settings object so callers have one place to look.
    @property
    def app_name(self) -> str:
        return APP_NAME

    @property
    def app_version(self) -> str:
        return APP_VERSION

    @property
    def api_prefix(self) -> str:
        return API_PREFIX


server_settings = ServerSettings()


# ─── Optimisation ─────────────────────────────────────────────────────────────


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
            "Run CP-SAT's parallel workers in interleaved mode (interleave_search). Slower; used by "
            "the benchmark (app.benchmark). A pass that proves optimality returns the same objective "
            "on every run; a pass stopped by the deterministic-time budget (or the time limit) can "
            "end at a slightly different point and return a slightly different plan between runs."
        ),
    )
    deterministic_time_limit: Optional[float] = Field(
        default=None,
        gt=0.0,
        description=(
            "Optional CP-SAT deterministic-time budget per pass (max_deterministic_time, in CP-SAT's "
            "deterministic time units, not seconds). Where a pass stops then does not depend on machine "
            "speed or load; with several search workers the stop point, and so a non-optimal (FEASIBLE) "
            "result, can still differ slightly between runs. Used by the benchmark; the API leaves it unset."
        ),
    )


class PossessionPassSettings(BaseModel):
    """
    Lexicographic second CP-SAT pass that minimises possession (block) hours.

    Pass 1 maximises the weighted objective. Pass 2 keeps that objective at or above
    `objective_retention_ratio` of the pass-1 value, keeps at least as many critical
    tasks scheduled as pass 1, and minimises the total duration of the blocks used.

    Planners see the same setting as "work slack": the work the planner may give up to
    save track time, (1 - objective_retention_ratio) x 100 % (see work_slack_pct and
    retention_ratio_for_slack). The default 1.0 (0 % slack) gives up nothing: pass 2 only
    picks, among the best pass-1 plans, the one with the fewest block-hours.
    """
    enabled: bool = Field(default=True, description="Run the possession-minimising second pass by default")
    objective_retention_ratio: float = Field(
        default=1.0, gt=0.0, le=1.0,
        description=(
            "Pass-2 floor on the pass-1 objective, as a fraction of the pass-1 value. 1.0 = give up nothing "
            "(default); 0.97 = may give up at most 3% (work slack 3%)"
        ),
    )
    time_limit_seconds: float = Field(
        default_factory=lambda: _env_number(ENV_POSSESSION_TIME_LIMIT, DEFAULT_POSSESSION_TIME_LIMIT_SECONDS, float),
        validate_default=True,
        gt=0.0,
        description=f"CP-SAT time limit for the second pass. Env: {ENV_POSSESSION_TIME_LIMIT}",
    )


# Work slack: "work the planner may give up to save track time", in percent of the pass-1
# objective. Planners choose it per plan (PlanGenerateRequest.work_slack_pct).
MAX_WORK_SLACK_PCT = 10.0
WORK_SLACK_CHOICES_PCT = (0.0, 1.0, 3.0, 5.0)


def retention_ratio_for_slack(work_slack_pct: float) -> float:
    """objective_retention_ratio for a work slack in percent: 0 -> 1.0, 3 -> 0.97."""
    if not 0.0 <= work_slack_pct <= MAX_WORK_SLACK_PCT:
        raise ValueError(f"work_slack_pct must be between 0 and {MAX_WORK_SLACK_PCT:g}, got {work_slack_pct}")
    return round(1.0 - work_slack_pct / 100.0, 6)


def work_slack_pct(objective_retention_ratio: float) -> float:
    """Work slack in percent for a retention ratio: (1 - ratio) x 100."""
    return round((1.0 - objective_retention_ratio) * 100.0, 6)


# Work floor (same-work mode, P25): a lower bound on the work a plan must do.
# "none" (default): no floor. "best_baseline": run the three greedy baselines first; the
# plan must do at least the best baseline's work (critical tasks done, integer-scaled
# priority fulfilled, and every critical task all three baselines schedule), and the
# possession pass then minimises block-hours with no objective floor
# (see app.optimization.work_floor).
WORK_FLOOR_NONE = "none"
WORK_FLOOR_BEST_BASELINE = "best_baseline"
WORK_FLOOR_CHOICES = (WORK_FLOOR_NONE, WORK_FLOOR_BEST_BASELINE)


BLOCK_TIMING_FIXED = "fixed"
BLOCK_TIMING_FLEXIBLE = "flexible"
# Baseline plans only (P27): the greedy baseline placed its tasks in whole windows, then each
# used block is possessed only from its first task start to its last task end, snapped out
# to the slot grid, at least the minimum length, inside a traffic gap (see
# app.optimization.baseline.trim_possessions).
BLOCK_TIMING_TRIMMED = "trimmed"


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


# Per-request CP-SAT time cap in seconds (None = no cap beyond the solver settings). Guest
# solves set it (app/api/workspace.py); the optimizer applies it to both passes together.
_solve_time_cap: ContextVar[Optional[float]] = ContextVar("ibps_solve_time_cap", default=None)


def solve_time_cap_seconds() -> Optional[float]:
    return _solve_time_cap.get()


def set_solve_time_cap(seconds: Optional[float]) -> None:
    """Cap the CP-SAT time of solves in the current context (one request)."""
    _solve_time_cap.set(seconds)
