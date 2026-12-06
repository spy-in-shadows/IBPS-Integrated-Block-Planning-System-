"""
Diagnostic Service - Extracts and Formats Solver Diagnostic Reports for Explainability.
"""

from typing import Dict, List, Any
from app.schemas.diagnostics import DiagnosticsResponse
from app.config import BLOCK_TIMING_FIXED
from app.optimization.optimizer import BlockPlanOptimizer
from app.services.plan_service import _profile_settings
from app.services.state_service import get_state


class DiagnosticService:
    @staticmethod
    def get_diagnostics() -> DiagnosticsResponse:
        state = get_state()
        
        # Run a diagnostic optimization pass if not already performed. The report describes
        # the active plan, so a fixed-window plan (e.g. the demo fixture's) is re-solved with
        # the "fixed_windows" settings rather than the default flexible model.
        config, block_timing = None, None
        if state.optimized_plan and state.optimized_plan.block_timing == BLOCK_TIMING_FIXED:
            config, _, block_timing = _profile_settings("fixed_windows")
        optimizer = BlockPlanOptimizer(
            state.tasks, state.blocks, state.trains, state.goods, config=config, resources=state.resources
        )
        if not state.optimized_plan:
            plan = optimizer.solve(enable_objective=True)
            state.set_optimized_plan(plan)
        else:
            # Generate diagnostic report
            optimizer.solve(enable_objective=True, block_timing=block_timing)

        diag = optimizer.last_diagnostic_report
        if not diag:
            return DiagnosticsResponse(
                total_candidate_pairs=len(state.tasks) * len(state.blocks),
                feasible_pairs_count=0,
                rejected_pairs_count=0,
                rejected_reasons_tally={},
                objective_contributions={},
                blocks_used_count=0,
                department_combinations_by_block={},
                unscheduled_tasks_diagnostics={},
                solver_wall_time_seconds=0.0,
            )

        return DiagnosticsResponse(
            total_candidate_pairs=diag.total_candidate_pairs,
            feasible_pairs_count=diag.feasible_pairs_count,
            rejected_pairs_count=diag.rejected_pairs_count,
            rejected_reasons_tally=diag.rejected_reasons_tally,
            objective_contributions=diag.objective_contributions,
            blocks_used_count=len(diag.blocks_used),
            department_combinations_by_block=diag.department_combinations_by_block,
            unscheduled_tasks_diagnostics=diag.unscheduled_tasks_details,
            solver_wall_time_seconds=diag.solver_wall_time_seconds,
            solver_status=diag.solver_status,
            optimality_gap_pct=diag.optimality_gap_pct,
            wall_time_seconds=diag.wall_time_seconds,
            model_build_seconds=diag.model_build_seconds,
            objective_value=diag.objective_contributions.get("total_objective_value"),
            num_search_workers=diag.num_search_workers,
            time_limit_seconds=diag.time_limit_seconds,
        )
