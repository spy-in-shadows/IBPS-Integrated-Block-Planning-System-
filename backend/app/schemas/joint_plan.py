"""
Pydantic Schemas - Joint weekly plan of the Durg-Nagpur line.
"""

from typing import List, Optional

from pydantic import BaseModel, Field

from app.core.clock import ISTDatetime
from app.domain.enums import Department, Line, PlanStatus, SolverStatus


class DailyWindow(BaseModel):
    """The timetable's daily maintenance window of one line of a section."""
    line: Line
    start: str = Field(..., description="HH:MM, as printed in the timetable")
    end: str = Field(..., description="HH:MM; earlier than `start` when the window runs past midnight")
    minutes: int


class SectionResponse(BaseModel):
    section_id: str
    name: str
    windows: List[DailyWindow]
    both_lines_minutes: int = Field(
        ..., description="Longest time both lines can be closed together in a standard window; 0 = never for an hour",
    )


class JobResponse(BaseModel):
    """One pending job of a department."""
    job_id: str
    department: Department
    section_id: str
    section_name: str
    line: Line
    work: str = Field(..., description="Defect or work type code")
    urgent: bool = Field(..., description="Critical severity or critical priority band")
    priority_score: float
    overdue_days: int
    duration_min: int
    deadline: ISTDatetime


class PlannedJobResponse(JobResponse):
    start: ISTDatetime
    end: ISTDatetime


class JointBlockResponse(BaseModel):
    """A block the planner proposes: one section, one line (or both), one period."""
    block_id: str
    section_id: str
    line: Line
    start: ISTDatetime
    end: ISTDatetime
    window_start: ISTDatetime
    window_end: ISTDatetime
    departments: List[Department]
    jobs: List[PlannedJobResponse]


class UnplannedJobResponse(BaseModel):
    job: JobResponse
    reason_code: str
    reason: str
    next_step: str


class PlanTotals(BaseModel):
    jobs_planned: int
    urgent_planned: int
    blocks: int
    joint_blocks: int = Field(..., description="Blocks shared by two or more departments")
    line_hours: float = Field(..., description="Hours of closure; closing both lines for an hour counts as two")


class WeeklyPlan(BaseModel):
    plan_id: str
    status: PlanStatus
    solver_status: SolverStatus
    week_start: ISTDatetime
    week_end: ISTDatetime
    jobs_total: int
    urgent_total: int
    ibps: PlanTotals
    departments_alone: PlanTotals = Field(
        ..., description="The same jobs when departments plan one after another and only share a window by chance",
    )
    departments_never_share: PlanTotals = Field(
        ..., description="The same, but no two departments ever use the same block",
    )
    blocks: List[JointBlockResponse]
    unplanned: List[UnplannedJobResponse]


class JointPlanResponse(BaseModel):
    source: str
    source_url: str
    sections: List[SectionResponse]
    assumptions: List[str]
    plan: Optional[WeeklyPlan] = Field(
        default=None, description="The workspace's current plan; null until the Durg-Nagpur week is loaded",
    )
