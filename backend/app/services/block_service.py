"""
Block Service - Querying and Detail Inspection for Corridor Block Windows.
"""

from typing import List, Optional, Dict, Any
from app.domain.lines import train_hits_block
from app.domain.location import is_clubbed
from app.domain.models import BlockWindow, MaintenanceTask, ScheduledTask
from app.domain.enums import Department
from app.config import settings
from app.domain.models import BlockPlan
from app.optimization.block_timing import crew_in_use
from app.optimization.traffic_gaps import build_block_slot_grid, corridor_traffic_gaps
from app.schemas.blocks import (
    BlockItemResponse,
    BlockDetailResponse,
    BlockTaskAssignmentSummary,
    BlockTrainImpactSummary,
    BlockFreightImpactSummary,
    TimeWindowResponse,
    TrainPathResponse,
)
from app.services.state_service import get_state


def _peak_crew(block: BlockWindow, b_tasks: List[ScheduledTask], tasks: Dict[str, MaintenanceTask]) -> int:
    """Most crew working at the same time in the block, from the tasks' own start/end times."""
    placed = [
        (
            int((st.scheduled_start - block.start_time).total_seconds() // 60),
            int((st.scheduled_end - block.start_time).total_seconds() // 60),
            tasks[st.task_id].crew_required,
        )
        for st in b_tasks if st.task_id in tasks
    ]
    if not placed:
        return 0
    return max(crew_in_use(placed, s, e) for s, e, _ in placed)


def _traffic_gaps(blocks: List[BlockWindow], trains) -> Dict[str, List[TimeWindowResponse]]:
    """Usable traffic gaps (no priority-1 train, on the slot grid, >= minimum length) per block."""
    timing = settings.block_timing
    corridor_gaps = corridor_traffic_gaps(blocks, trains)
    result: Dict[str, List[TimeWindowResponse]] = {}
    for block in blocks:
        grid = build_block_slot_grid(
            block, trains, [], corridor_gaps,
            slot_minutes=timing.slot_minutes, min_block_minutes=timing.min_block_minutes,
        )
        result[block.block_id] = [TimeWindowResponse(start_time=s, end_time=e) for s, e in grid.gap_windows()]
    return result


def _possession(plan: Optional[BlockPlan], block: BlockWindow, used: bool) -> Dict[str, Any]:
    """Possession fields of a block in the active plan."""
    if plan is None or not used:
        return {}
    chosen = plan.block_windows.get(block.block_id)
    start, end = (chosen.start_time, chosen.end_time) if chosen else (block.start_time, block.end_time)
    return {
        "possession_start_time": start,
        "possession_end_time": end,
        "possession_hours": round((end - start).total_seconds() / 3600.0, 2),
        "timing_chosen_by_solver": chosen is not None,
    }


def _is_clubbed(b_tasks: List[ScheduledTask], tasks: Dict[str, MaintenanceTask]) -> bool:
    return is_clubbed(
        (tasks[st.task_id].department, tasks[st.task_id].section_id, tasks[st.task_id].line)
        for st in b_tasks if st.task_id in tasks
    )


class BlockService:
    @staticmethod
    def get_train_paths(corridor: Optional[str] = None) -> List[TrainPathResponse]:
        """Timetabled train paths, optionally for one corridor, sorted by start time."""
        state = get_state()
        return [
            TrainPathResponse(
                train_id=t.train_id,
                corridor_id=t.corridor_id,
                train_type=t.train_type,
                direction=t.direction,
                start_time=t.start_time,
                end_time=t.end_time,
                operational_priority=t.operational_priority,
                disruption_penalty=t.disruption_penalty,
            )
            for t in sorted(state.trains, key=lambda t: (t.start_time, t.train_id))
            if not corridor or t.corridor_id.lower() == corridor.lower()
        ]

    @staticmethod
    def get_blocks(corridor: Optional[str] = None) -> List[BlockItemResponse]:
        state = get_state()
        blocks = state.blocks
        tasks = {t.task_id: t for t in state.tasks}
        trains = state.trains
        opt_plan = state.optimized_plan
        scheduled_tasks = opt_plan.scheduled_tasks if opt_plan else []

        gaps = _traffic_gaps(blocks, trains)
        results = []
        for block in blocks:
            if corridor and block.corridor_id.lower() != corridor.lower():
                continue

            b_tasks = [st for st in scheduled_tasks if st.block_id == block.block_id]
            used_slots = len(b_tasks)
            used_crew = _peak_crew(block, b_tasks, tasks)
            assigned_depts = sorted(list({tasks[st.task_id].department for st in b_tasks if st.task_id in tasks}))

            # Train disruption cost
            train_cost = 0.0
            for trn in trains:
                if train_hits_block(trn, block):
                    if max(block.start_time, trn.start_time) < min(block.end_time, trn.end_time):
                        train_cost += trn.disruption_penalty

            slot_util = (used_slots / block.available_capacity * 100.0) if block.available_capacity > 0 else 0.0
            crew_util = (used_crew / block.resource_capacity * 100.0) if block.resource_capacity > 0 else 0.0

            results.append(BlockItemResponse(
                block_id=block.block_id,
                corridor_id=block.corridor_id,
                start_time=block.start_time,
                end_time=block.end_time,
                duration_minutes=block.duration_minutes,
                duration_hours=block.duration_hours,
                available_capacity=block.available_capacity,
                resource_capacity=block.resource_capacity,
                safety_constraints=block.safety_constraints,
                permitted_departments=block.permitted_departments,
                traffic_density=block.traffic_density,
                section_ids=block.section_ids,
                line=block.line,
                used_slots=used_slots,
                used_crew=used_crew,
                slot_utilization_pct=round(slot_util, 1),
                crew_utilization_pct=round(crew_util, 1),
                assigned_departments=assigned_depts,
                is_multi_department_clubbed=_is_clubbed(b_tasks, tasks),
                scheduled_tasks_count=len(b_tasks),
                train_disruption_cost=round(train_cost, 1),
                traffic_gaps=gaps.get(block.block_id, []),
                **_possession(opt_plan, block, bool(b_tasks)),
            ))

        # Sort by start_time ascending
        results.sort(key=lambda b: b.start_time)
        return results

    @staticmethod
    def get_block_detail(block_id: str) -> Optional[BlockDetailResponse]:
        state = get_state()
        block = next((b for b in state.blocks if b.block_id == block_id), None)
        if not block:
            return None

        tasks = {t.task_id: t for t in state.tasks}
        if state.emergency_task:
            tasks[state.emergency_task.task_id] = state.emergency_task

        trains = state.trains
        goods = state.goods
        opt_plan = state.optimized_plan
        scheduled_tasks = opt_plan.scheduled_tasks if opt_plan else []

        b_tasks = [st for st in scheduled_tasks if st.block_id == block.block_id]
        used_slots = len(b_tasks)
        used_crew = _peak_crew(block, b_tasks, tasks)
        assigned_depts = sorted(list({tasks[st.task_id].department for st in b_tasks if st.task_id in tasks}))

        train_cost = 0.0
        train_impacts = []
        for trn in trains:
            if train_hits_block(trn, block):
                if max(block.start_time, trn.start_time) < min(block.end_time, trn.end_time):
                    train_cost += trn.disruption_penalty
                    train_impacts.append(BlockTrainImpactSummary(
                        train_id=trn.train_id,
                        train_type=trn.train_type,
                        direction=trn.direction,
                        start_time=trn.start_time,
                        end_time=trn.end_time,
                        operational_priority=trn.operational_priority,
                        disruption_penalty=trn.disruption_penalty,
                        is_hard_conflict=trn.operational_priority == 1,
                    ))

        freight_impacts = []
        for gf in goods:
            if gf.corridor_id == block.corridor_id:
                if max(block.start_time, gf.start_time) < min(block.end_time, gf.end_time):
                    freight_impacts.append(BlockFreightImpactSummary(
                        time_window=gf.time_window,
                        expected_goods_trains=gf.expected_goods_trains,
                        probability=gf.probability,
                        traffic_density=gf.traffic_density,
                    ))

        assigned_task_summaries = []
        for st in b_tasks:
            t = tasks.get(st.task_id)
            if t:
                assigned_task_summaries.append(BlockTaskAssignmentSummary(
                    task_id=t.task_id,
                    department=t.department,
                    defect_type=t.defect_type,
                    asset_id=t.asset_id,
                    priority_score=t.priority_score or 50.0,
                    priority_band=t.priority_band.value if t.priority_band else "ROUTINE",
                    crew_required=t.crew_required,
                    estimated_duration_min=t.estimated_duration_min,
                    section_id=t.section_id,
                    line=t.line,
                    scheduled_start=st.scheduled_start,
                    scheduled_end=st.scheduled_end,
                    explanation=st.explanation,
                ))

        slot_util = (used_slots / block.available_capacity * 100.0) if block.available_capacity > 0 else 0.0
        crew_util = (used_crew / block.resource_capacity * 100.0) if block.resource_capacity > 0 else 0.0

        clubbed = _is_clubbed(b_tasks, tasks)
        item = BlockItemResponse(
            block_id=block.block_id,
            corridor_id=block.corridor_id,
            start_time=block.start_time,
            end_time=block.end_time,
            duration_minutes=block.duration_minutes,
            duration_hours=block.duration_hours,
            available_capacity=block.available_capacity,
            resource_capacity=block.resource_capacity,
            safety_constraints=block.safety_constraints,
            permitted_departments=block.permitted_departments,
            traffic_density=block.traffic_density,
            section_ids=block.section_ids,
            line=block.line,
            used_slots=used_slots,
            used_crew=used_crew,
            slot_utilization_pct=round(slot_util, 1),
            crew_utilization_pct=round(crew_util, 1),
            assigned_departments=assigned_depts,
            is_multi_department_clubbed=clubbed,
            scheduled_tasks_count=len(b_tasks),
            train_disruption_cost=round(train_cost, 1),
            traffic_gaps=_traffic_gaps([block], trains).get(block.block_id, []),
            **_possession(opt_plan, block, bool(b_tasks)),
        )

        if clubbed:
            club_desc = f"Coordinated Multi-Department Block ({', '.join(d.value for d in assigned_depts)}) reducing total corridor closure."
        elif len(assigned_depts) >= 2:
            club_desc = (
                f"Multi-Department Block ({', '.join(d.value for d in assigned_depts)}), but the departments "
                "work in different track sections, so it does not count as clubbed."
            )
        elif len(assigned_depts) == 1:
            club_desc = f"Single Department Block ({assigned_depts[0].value})."
        else:
            club_desc = "Unused / Open Block Window."

        safety_notes = [f"Safety Class / Granted: {', '.join(block.safety_constraints)}"]
        if "POWER_BLOCK_AVAILABLE" in block.safety_constraints:
            safety_notes.append("OHE 25kV de-energized and earthed — safe for TRD and bridge girder work.")
        if train_impacts:
            safety_notes.append(f"Caution: {len(train_impacts)} timetabled train movements recorded during window.")

        return BlockDetailResponse(
            block=item,
            assigned_tasks=assigned_task_summaries,
            train_conflicts=train_impacts,
            freight_forecasts=freight_impacts,
            clubbing_status_description=club_desc,
            safety_clearance_notes=safety_notes,
        )
