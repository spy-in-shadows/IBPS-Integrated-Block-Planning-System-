"""
Pydantic Schemas - Dashboard & Overview Aggregates.
"""

from typing import List, Dict, Optional, Any
from pydantic import BaseModel, Field

from app.core.clock import ISTDatetime
from app.schemas.common import MetricDetail


class TaskDashboardSummary(BaseModel):
    """Aggregate statistics of maintenance tasks."""
    total: int = Field(..., description="Total maintenance tasks in active scope")
    critical: int = Field(..., description="Critical tasks: CRITICAL priority band or CRITICAL severity")
    high: int = Field(..., description="HIGH priority band tasks that are not critical")
    medium: int = Field(..., description="MEDIUM priority band tasks that are not critical")
    routine: int = Field(..., description="ROUTINE priority band tasks that are not critical")
    scheduled_baseline: int = Field(..., description="Tasks scheduled by siloed baseline")
    scheduled_optimized: int = Field(..., description="Tasks scheduled by CP-SAT optimizer")
    unscheduled_optimized: int = Field(..., description="Tasks left unscheduled by CP-SAT")


class BlockDashboardSummary(BaseModel):
    """Aggregate statistics of corridor block windows."""
    available: int = Field(..., description="Total available track possession windows")
    used_baseline: int = Field(..., description="Block windows activated by baseline")
    used_optimized: int = Field(..., description="Block windows activated by CP-SAT")
    total_possession_hours_baseline: float = Field(..., description="Total closure hours in the stored (siloed) baseline; trimmed to its tasks when the optimized plan has flexible block timing")
    total_possession_hours_optimized: float = Field(..., description="Total closure hours in CP-SAT")


class DashboardSummaryResponse(BaseModel):
    """Top-level dashboard summary payload for the frontend."""
    data_badge: str = Field(
        default="SYNTHETIC / DEMO DATA ONLY — ARCHITECTURAL PROTOTYPE",
        description="Persistent transparency badge"
    )
    positioning_statement: str = Field(
        default="IBPS provides AI-assisted decision support for maintenance block planning. Final approval and override remain with authorized railway personnel.",
        description="Decision-support disclaimer"
    )
    active_dataset: str = Field(..., description="Active dataset identifier (e.g. demo_fixture)")
    tasks: TaskDashboardSummary
    blocks: BlockDashboardSummary
    metrics_summary: List[MetricDetail]
    departments: List[str]
    corridors: List[str]
    last_plan_generated_at: Optional[ISTDatetime] = None
