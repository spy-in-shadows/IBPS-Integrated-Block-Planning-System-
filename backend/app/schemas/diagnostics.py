"""
Pydantic Schemas - Solver Diagnostics & Candidate Audit.
"""

from typing import List, Dict, Optional, Any
from pydantic import BaseModel, Field

from app.domain.enums import SolverStatus


class DiagnosticsResponse(BaseModel):
    """Diagnostic audit payload for solver inspection and SIH judge explainability."""
    total_candidate_pairs: int
    feasible_pairs_count: int
    rejected_pairs_count: int
    rejected_reasons_tally: Dict[str, int]
    objective_contributions: Dict[str, float]
    blocks_used_count: int
    department_combinations_by_block: Dict[str, List[str]]
    unscheduled_tasks_diagnostics: Dict[str, List[str]]
    solver_wall_time_seconds: float = Field(..., description="CP-SAT time across all passes, in seconds")
    solver_status: Optional[SolverStatus] = Field(default=None, description="Final CP-SAT status of the diagnostic run")
    optimality_gap_pct: Optional[float] = Field(
        default=None, description="Gap between best weighted objective and proven bound, in percent (0 = proven optimal)",
    )
    wall_time_seconds: Optional[float] = Field(
        default=None, description="End-to-end optimizer time: model build + all CP-SAT passes + extraction",
    )
    model_build_seconds: Optional[float] = Field(default=None, description="CP-SAT model build time, in seconds")
    objective_value: Optional[float] = Field(default=None, description="Weighted objective value of the diagnostic run")
    num_search_workers: Optional[int] = Field(default=None, description="CP-SAT worker threads used")
    time_limit_seconds: Optional[float] = Field(default=None, description="CP-SAT first-pass time limit, in seconds")
    human_in_the_loop_positioning: str = (
        "IBPS provides AI-assisted decision support for maintenance block planning. "
        "Final approval and override remain with authorized railway personnel."
    )
