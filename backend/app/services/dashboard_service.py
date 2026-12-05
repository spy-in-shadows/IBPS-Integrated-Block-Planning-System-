"""
Dashboard Service - Aggregates system metrics, task counts, block usage, and KPI deltas.
"""

from typing import List, Dict, Any
from datetime import datetime

from app.schemas.dashboard import (
    DashboardSummaryResponse,
    TaskDashboardSummary,
    BlockDashboardSummary,
)
from app.domain.enums import PriorityBand
from app.domain.models import is_critical
from app.optimization.baseline import BASELINE_SILOED
from app.services.plan_service import PlanService
from app.services.state_service import get_state


class DashboardService:
    @staticmethod
    def get_dashboard_summary() -> DashboardSummaryResponse:
        state = get_state()
        tasks = state.tasks
        blocks = state.blocks
        baseline = state.baseline_plan
        optimized = state.optimized_plan

        # Task breakdown
        total_tasks = len(tasks)
        # One definition of critical (CRITICAL band or CRITICAL severity, as in the KPIs and
        # deferred risk); the band counts leave critical tasks out, so no task is counted twice.
        critical_tasks = sum(1 for t in tasks if is_critical(t))
        high_tasks = sum(1 for t in tasks if not is_critical(t) and t.priority_band == PriorityBand.HIGH)
        medium_tasks = sum(1 for t in tasks if not is_critical(t) and t.priority_band == PriorityBand.MEDIUM)
        routine_tasks = sum(1 for t in tasks if not is_critical(t) and t.priority_band == PriorityBand.ROUTINE)

        scheduled_baseline = len(baseline.scheduled_tasks) if baseline else 0
        scheduled_optimized = len(optimized.scheduled_tasks) if optimized else 0
        unscheduled_optimized = len(optimized.unscheduled_tasks) if optimized else 0

        task_summary = TaskDashboardSummary(
            total=total_tasks,
            critical=critical_tasks,
            high=high_tasks,
            medium=medium_tasks,
            routine=routine_tasks,
            scheduled_baseline=scheduled_baseline,
            scheduled_optimized=scheduled_optimized,
            unscheduled_optimized=unscheduled_optimized,
        )

        # Same rule as the Comparison page and results/benchmark.md: each KPI against the
        # strongest of the three greedy baselines, named in baseline_name. Against a flexible
        # plan the baselines have trimmed possessions, so the stored baseline's possession
        # hours below are the trimmed ones too.
        metric_details = []
        baseline_hours = baseline.metrics.total_block_hours if baseline else 0.0
        if baseline and optimized:
            metric_details, compared = PlanService.strongest_baseline_comparison(state)
            baseline_hours = compared[BASELINE_SILOED].metrics.total_block_hours

        # Block breakdown
        block_summary = BlockDashboardSummary(
            available=len(blocks),
            used_baseline=len(baseline.blocks_used) if baseline else 0,
            used_optimized=len(optimized.blocks_used) if optimized else 0,
            total_possession_hours_baseline=baseline_hours,
            total_possession_hours_optimized=optimized.metrics.total_block_hours if optimized else 0.0,
        )

        departments = sorted(list({t.department.value for t in tasks}))
        corridors = sorted(list({t.corridor_id for t in tasks}))

        return DashboardSummaryResponse(
            active_dataset=state.active_dataset_type,
            tasks=task_summary,
            blocks=block_summary,
            metrics_summary=metric_details,
            departments=departments,
            corridors=corridors,
            last_plan_generated_at=optimized.generated_at if optimized else None,
        )
