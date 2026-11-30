"""
Pydantic Schemas - Plan Generation, Optimization Runs, and Comparisons.
"""

from datetime import datetime
from typing import List, Dict, Optional, Any
from pydantic import BaseModel, Field

from app.domain.enums import PlanHorizon, SolverStatus
from app.domain.models import ScheduledTask, PlanMetrics
from app.schemas.common import MetricDetail


class PlanGenerateRequest(BaseModel):
    """Payload to trigger an optimization or baseline planning run."""
    horizon: PlanHorizon = Field(default=PlanHorizon.WEEKLY, description="Planning time horizon")
    objective_profile: str = Field(
        default="balanced",
        description=(
            "Objective weighting profile: 'balanced', 'high_safety', 'high_traffic_penalty', 'pure_csp'. "
            "All profiles except 'pure_csp' run a second CP-SAT pass that minimises possession (block) hours "
            "while keeping the first-pass objective within the configured retention ratio."
        ),
    )


class PlanResponse(BaseModel):
    """Plan generation output payload."""
    plan_id: str
    plan_type: str = Field(..., description="'baseline' or 'optimized'")
    horizon: PlanHorizon
    generated_at: datetime
    solver_status: SolverStatus
    objective_value: Optional[float] = None
    blocks_used: List[str]
    scheduled_tasks_count: int
    unscheduled_tasks_count: int
    scheduled_tasks: List[ScheduledTask]
    unscheduled_tasks: List[str]
    metrics: PlanMetrics
    objective_breakdown: Optional[Dict[str, float]] = None
    warnings: List[str] = Field(default_factory=list)
    wall_time_seconds: Optional[float] = Field(
        default=None,
        description=(
            "End-to-end optimizer time in seconds (model build + all CP-SAT passes + solution extraction). "
            "None for the baseline plan."
        ),
    )
    model_build_seconds: Optional[float] = Field(
        default=None, description="Time spent building the CP-SAT model before the first solve, in seconds",
    )
    optimality_gap_pct: Optional[float] = Field(
        default=None,
        description=(
            "Relative gap between the best weighted objective (first pass) and CP-SAT's proven bound, in percent. "
            "0 means proven optimal. None for the baseline plan, the 'pure_csp' profile, or when no solution was found."
        ),
    )


class PlanRegistryItem(BaseModel):
    """Compact plan-version entry used by the operator registry view."""
    plan_id: str
    generated_at: datetime
    solver_status: SolverStatus
    scheduled_tasks_count: int
    unscheduled_tasks_count: int
    is_active: bool = False


class PlanComparisonResponse(BaseModel):
    """Side-by-side comparison between fragmented baseline and IBPS optimized plan."""
    baseline_plan_id: str
    optimized_plan_id: str
    baseline_metrics: PlanMetrics
    optimized_metrics: PlanMetrics
    comparisons: List[MetricDetail]
    possession_hours_saved: float = Field(
        ...,
        description="Baseline total block hours minus optimized total block hours (positive = IBPS uses fewer possession hours)",
    )
    human_in_the_loop_positioning: str = (
        "IBPS provides AI-assisted decision support for maintenance block planning. "
        "Final approval and override remain with authorized railway personnel."
    )
