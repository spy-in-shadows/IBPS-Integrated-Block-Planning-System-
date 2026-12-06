"""
Pydantic Schemas - Corridor Block Windows & Utilization.
"""

from typing import List, Dict, Optional, Any
from pydantic import BaseModel, Field

from app.core.clock import ISTDatetime

from app.domain.enums import Department, Line, TrafficDensity, TrainType, Direction


class BlockTaskAssignmentSummary(BaseModel):
    """Summary of a maintenance task scheduled in a block window."""
    task_id: str
    department: Department
    defect_type: str
    asset_id: str
    priority_score: float
    priority_band: str
    crew_required: int
    estimated_duration_min: int
    section_id: Optional[str] = None
    line: Optional[Line] = Field(default=None, description="Line the work is on (UP, DN, BOTH); None = not known")
    scheduled_start: ISTDatetime = Field(..., description="Task start inside the block")
    scheduled_end: ISTDatetime = Field(..., description="Task end inside the block")
    explanation: str


class BlockTrainImpactSummary(BaseModel):
    """Timetabled train overlapping or conflicting with a block window."""
    train_id: str
    train_type: TrainType
    direction: Direction
    start_time: ISTDatetime
    end_time: ISTDatetime
    operational_priority: int
    disruption_penalty: float
    is_hard_conflict: bool


class BlockFreightImpactSummary(BaseModel):
    """Freight traffic forecast for the corridor during block window."""
    time_window: str
    expected_goods_trains: int
    probability: float
    traffic_density: TrafficDensity


class TimeWindowResponse(BaseModel):
    """A [start_time, end_time) period."""
    start_time: ISTDatetime
    end_time: ISTDatetime


class TrainPathResponse(BaseModel):
    """One timetabled train path on a corridor (for drawing blocks over train paths)."""
    train_id: str
    corridor_id: str
    train_type: TrainType
    direction: Direction
    start_time: ISTDatetime
    end_time: ISTDatetime
    operational_priority: int = Field(..., description="1 = premium (blocks may not overlap it)")
    disruption_penalty: float


class BlockItemResponse(BaseModel):
    """Summary representation of a block possession window."""
    block_id: str
    corridor_id: str
    start_time: ISTDatetime
    end_time: ISTDatetime
    duration_minutes: int
    duration_hours: float
    available_capacity: int
    resource_capacity: int
    safety_constraints: List[str]
    permitted_departments: List[Department]
    traffic_density: TrafficDensity
    section_ids: List[str] = Field(default_factory=list, description="Track sections the block covers; empty = whole corridor")
    line: Line = Field(default=Line.BOTH, description="Line the block takes: UP, DN or BOTH (full traffic block)")
    used_slots: int
    used_crew: int = Field(..., description="Peak crew working at the same time in the block")
    slot_utilization_pct: float
    crew_utilization_pct: float = Field(..., description="used_crew (peak) / resource_capacity x 100")
    assigned_departments: List[Department]
    is_multi_department_clubbed: bool = Field(..., description="Two or more departments work in the same track section")
    scheduled_tasks_count: int
    train_disruption_cost: float
    possession_start_time: Optional[ISTDatetime] = Field(
        default=None,
        description="Start of the possession the active optimized plan takes in this block "
        "(the chosen interval for flexible timing, the whole window for fixed); None when the block is unused",
    )
    possession_end_time: Optional[ISTDatetime] = Field(default=None, description="End of that possession")
    possession_hours: float = Field(default=0.0, description="Length of that possession in hours (0 when unused)")
    timing_chosen_by_solver: bool = Field(
        default=False, description="True when the optimiser chose the possession's start and length (flexible timing)"
    )
    traffic_gaps: List[TimeWindowResponse] = Field(
        default_factory=list,
        description="Periods inside the window, on the 15-min grid and at least the minimum block length, "
        "with no priority-1 train: where a flexible possession can go",
    )


class BlockDetailResponse(BaseModel):
    """Comprehensive detail for a single corridor block window."""
    block: BlockItemResponse
    assigned_tasks: List[BlockTaskAssignmentSummary]
    train_conflicts: List[BlockTrainImpactSummary]
    freight_forecasts: List[BlockFreightImpactSummary]
    clubbing_status_description: str
    safety_clearance_notes: List[str]
