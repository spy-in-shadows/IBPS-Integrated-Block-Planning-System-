"""
Plan Service - Generates baseline and CP-SAT optimized plans and comparative metrics.
"""

from typing import List, Optional, Dict, Any
from datetime import datetime

from app.domain.models import BlockPlan
from app.domain.enums import PlanHorizon
from app.config import BLOCK_TIMING_FIXED, BLOCK_TIMING_FLEXIBLE, AppConfig, OptimizationObjectiveWeights
from app.schemas.plans import (
    PlanGenerateRequest,
    PlanResponse,
    PlanComparisonResponse,
)
from app.schemas.common import MetricDetail
from app.optimization.baseline import BaselineScheduler
from app.optimization.optimizer import BlockPlanOptimizer
from app.services.state_service import get_state


class PlanService:
    @staticmethod
    def _to_plan_response(plan: BlockPlan, plan_type: str) -> PlanResponse:
        obj_val = plan.objective_breakdown.get("total_objective_value") if plan.objective_breakdown else None
        return PlanResponse(
            plan_id=plan.plan_id,
            plan_type=plan_type,
            horizon=plan.horizon,
            generated_at=plan.generated_at,
            solver_status=plan.solver_status,
            objective_value=obj_val,
            blocks_used=plan.blocks_used,
            scheduled_tasks_count=len(plan.scheduled_tasks),
            unscheduled_tasks_count=len(plan.unscheduled_tasks),
            scheduled_tasks=plan.scheduled_tasks,
            unscheduled_tasks=plan.unscheduled_tasks,
            metrics=plan.metrics,
            block_timing=plan.block_timing,
            block_windows=dict(plan.block_windows),
            objective_breakdown=plan.objective_breakdown,
            warnings=plan.warnings,
            wall_time_seconds=plan.wall_time_seconds,
            model_build_seconds=plan.model_build_seconds,
            optimality_gap_pct=plan.optimality_gap_pct,
            status=plan.status,
            approved_by=plan.approved_by,
            approved_at=plan.approved_at,
            status_note=plan.status_note,
            pinned_assignments=dict(plan.pinned_assignments),
            audit_log=list(plan.audit_log),
        )

    @staticmethod
    def generate_baseline_plan(horizon: PlanHorizon = PlanHorizon.WEEKLY) -> PlanResponse:
        state = get_state()
        scheduler = BaselineScheduler(state.tasks, state.blocks, state.trains, state.goods)
        plan = scheduler.solve(horizon=horizon)
        state.evaluator.evaluate_plan(plan)
        state.register_plan(plan, make_baseline=True)
        return PlanService._to_plan_response(plan, "baseline")

    @staticmethod
    def generate_optimized_plan(request: PlanGenerateRequest) -> PlanResponse:
        state = get_state()
        
        # Configure objective profile if requested
        cfg = AppConfig()
        if request.objective_profile == "high_safety":
            cfg.objective_weights = OptimizationObjectiveWeights(
                critical_completion_bonus=1000,
                unscheduled_critical_penalty=1500,
            )
        elif request.objective_profile == "high_traffic_penalty":
            cfg.objective_weights = OptimizationObjectiveWeights(
                train_disruption_penalty_multiplier=35,
                goods_traffic_penalty_multiplier=25,
            )
        
        # "pure_csp" is a feasibility-only solve: no objective, so no possession-minimising
        # second pass. Every weighted profile ("balanced", "high_safety",
        # "high_traffic_penalty", "fixed_windows") runs the lexicographic second pass.
        enable_obj = request.objective_profile != "pure_csp"
        # Block timing: the weighted profiles let the solver choose each block's start and
        # length inside the traffic gaps (flexible). "fixed_windows" keeps the old model
        # (balanced weights, each used block possessed for its whole window); "pure_csp"
        # has no objective to size blocks by, so it also uses whole windows.
        if request.objective_profile in ("fixed_windows", "pure_csp"):
            block_timing = BLOCK_TIMING_FIXED
        else:
            block_timing = BLOCK_TIMING_FLEXIBLE
        optimizer = BlockPlanOptimizer(state.tasks, state.blocks, state.trains, state.goods, config=cfg)
        plan = optimizer.solve(
            horizon=request.horizon,
            enable_objective=enable_obj,
            minimize_possession=enable_obj,
            block_timing=block_timing,
        )
        state.evaluator.evaluate_plan(plan)
        state.register_plan(plan, make_active=True)
        return PlanService._to_plan_response(plan, "optimized")

    @staticmethod
    def get_latest_plan(plan_type: str = "optimized") -> Optional[PlanResponse]:
        state = get_state()
        if plan_type == "baseline":
            if not state.baseline_plan:
                PlanService.generate_baseline_plan()
            return PlanService._to_plan_response(state.baseline_plan, "baseline")
        else:
            if not state.optimized_plan:
                PlanService.generate_optimized_plan(PlanGenerateRequest())
            return PlanService._to_plan_response(state.optimized_plan, "optimized")

    @staticmethod
    def get_plan_comparison() -> PlanComparisonResponse:
        state = get_state()
        if not state.baseline_plan:
            PlanService.generate_baseline_plan()
        if not state.optimized_plan:
            PlanService.generate_optimized_plan(PlanGenerateRequest())

        baseline = state.baseline_plan
        optimized = state.optimized_plan
        comparisons = state.evaluator.compare_plans(baseline, optimized)

        metric_details = []
        for c in comparisons:
            label = "No change" if c.delta == 0.0 else f"{'+' if c.improvement_pct > 0 else ''}{c.improvement_pct:.1f}%"
            metric_details.append(MetricDetail(
                metric_name=c.metric_name,
                display_name=c.display_name,
                baseline_value=c.baseline_value,
                optimized_value=c.optimized_value,
                delta=c.delta,
                percentage_change=c.improvement_pct,
                unit=c.unit,
                higher_is_better=c.higher_is_better,
                label=label,
                formula=c.formula,
            ))

        return PlanComparisonResponse(
            baseline_plan_id=baseline.plan_id,
            optimized_plan_id=optimized.plan_id,
            baseline_metrics=baseline.metrics,
            optimized_metrics=optimized.metrics,
            comparisons=metric_details,
            possession_hours_saved=round(
                baseline.metrics.total_block_hours - optimized.metrics.total_block_hours, 2
            ),
        )
