"""
Joint Weekly Plan Service - the Durg-Nagpur week as one plan for three departments.

Loads the Durg-Nagpur dataset (`app.data.durg_nagpur`) into the visitor's workspace and
describes the workspace's current plan as proposed blocks: which section and line to close,
when, and which jobs of which departments to do in it. Jobs left out come with the reason.
The plan is the workspace's ordinary optimised plan, so review, approval and export work on
it as on any other plan.
"""

from typing import Dict, List, Set, Tuple

from app.data.durg_nagpur import (
    ASSUMPTIONS,
    DATASET_ID,
    SOURCE,
    SOURCE_URL,
    CorridorSection,
    load_sections,
    section_periods,
)
from app.domain.enums import Department, Line
from app.domain.models import BlockPlan, MaintenanceTask, is_critical
from app.optimization.baseline import BASELINE_SILOED
from app.optimization.resources import explain_plan_resource_blocking
from app.schemas.joint_plan import (
    DailyWindow,
    JobResponse,
    JointBlockResponse,
    JointPlanResponse,
    PlannedJobResponse,
    PlanTotals,
    SectionResponse,
    UnplannedJobResponse,
    WeeklyPlan,
)
from app.services.plan_service import PlanService
from app.services.state_service import StateService, get_state

SPECIAL_BLOCK = "Ask for a special block outside the standard windows."
DEPARTMENT_ORDER = list(Department)


def _longest_minutes(section: CorridorSection, line: Line) -> int:
    return max((int((end - start).total_seconds() // 60) for start, end in section_periods(section, line)), default=0)


def _section_response(section: CorridorSection) -> SectionResponse:
    return SectionResponse(
        section_id=section.section_id,
        name=section.name,
        windows=[DailyWindow(line=w.line, start=w.start, end=w.end, minutes=w.minutes) for w in section.windows],
        both_lines_minutes=_longest_minutes(section, Line.BOTH),
    )


def _job_fields(task: MaintenanceTask, sections: Dict[str, CorridorSection]) -> dict:
    return dict(
        job_id=task.task_id,
        department=task.department,
        section_id=task.corridor_id,
        section_name=sections[task.corridor_id].name if task.corridor_id in sections else task.corridor_id,
        line=task.line or Line.BOTH,
        work=task.defect_type,
        urgent=is_critical(task),
        priority_score=round(task.priority_score or 0.0, 1),
        overdue_days=task.overdue_days,
        duration_min=task.estimated_duration_min,
        deadline=task.deadline,
    )


def _why_unplanned(
    task: MaintenanceTask, sections: Dict[str, CorridorSection], gangs_busy: bool
) -> Tuple[str, str, str]:
    """(code, reason, next step) for a job the plan leaves out."""
    section = sections.get(task.corridor_id)
    if section is None:
        return "OTHER_LINE", "This job is not on the Durg–Nagpur line.", "Plan it with its own line."
    line = task.line or Line.BOTH
    need = task.estimated_duration_min
    longest = _longest_minutes(section, line)
    if line == Line.BOTH and longest == 0:
        return (
            "NO_BOTH_LINES_WINDOW",
            "The job needs both lines closed, but the two lines' windows here never overlap for an hour.",
            SPECIAL_BLOCK,
        )
    if need > longest:
        return "WINDOW_TOO_SHORT", f"The job takes {need} min and the longest window here is {longest} min.", SPECIAL_BLOCK
    in_time = any(
        task.earliest_start <= start and end <= task.deadline and (end - start).total_seconds() >= need * 60
        for start, end in section_periods(section, line)
    )
    if not in_time:
        return (
            "NO_WINDOW_IN_TIME",
            "No window here is long enough between the day the job can start and its deadline.",
            SPECIAL_BLOCK,
        )
    if gangs_busy:
        return (
            "GANGS_BUSY",
            "The gangs or the machine it needs are on other jobs in every window that suits it.",
            "Lend a gang or machine from another depot, or move the job to next week.",
        )
    return (
        "NO_ROOM",
        "It could not be fitted next to the other work in any window that suits it.",
        "Move another job, or move this one to next week.",
    )


class JointPlanService:
    @staticmethod
    def load() -> JointPlanResponse:
        """Replace the workspace's data with the Durg-Nagpur week and plan it."""
        get_state().load_dataset(DATASET_ID)
        return JointPlanService.current()

    @staticmethod
    def current() -> JointPlanResponse:
        state = get_state()
        plan = state.optimized_plan if state.active_dataset_type == DATASET_ID else None
        return JointPlanResponse(
            source=SOURCE,
            source_url=SOURCE_URL,
            sections=[_section_response(s) for s in load_sections()],
            assumptions=list(ASSUMPTIONS),
            plan=JointPlanService._weekly_plan(state, plan) if plan is not None else None,
        )

    @staticmethod
    def _totals(plan: BlockPlan, tasks: Dict[str, MaintenanceTask]) -> PlanTotals:
        departments: Dict[str, Set[Department]] = {}
        for st in plan.scheduled_tasks:
            departments.setdefault(st.block_id, set()).add(tasks[st.task_id].department)
        return PlanTotals(
            jobs_planned=plan.metrics.scheduled_tasks_count,
            urgent_planned=plan.metrics.critical_tasks_completed,
            blocks=plan.metrics.blocks_used_count,
            joint_blocks=sum(len(d) > 1 for d in departments.values()),
            # Block-hours count one line as half of a double line; a line-hour is one line for an hour.
            line_hours=round(2 * plan.metrics.total_block_hours, 2),
        )

    @staticmethod
    def _weekly_plan(state: StateService, plan: BlockPlan) -> WeeklyPlan:
        sections = {s.section_id: s for s in load_sections()}
        tasks = {t.task_id: t for t in state.get_tasks_for_plan(plan.plan_id)}
        windows = {b.block_id: b for b in state.blocks}
        _, baselines = PlanService.strongest_baseline_comparison(state)

        jobs_in: Dict[str, List[PlannedJobResponse]] = {}
        for st in sorted(plan.scheduled_tasks, key=lambda s: (s.scheduled_start, s.task_id)):
            jobs_in.setdefault(st.block_id, []).append(PlannedJobResponse(
                **_job_fields(tasks[st.task_id], sections), start=st.scheduled_start, end=st.scheduled_end,
            ))
        blocks = []
        for block_id, jobs in jobs_in.items():
            window = windows[block_id]
            possession = plan.block_windows.get(block_id) or window
            blocks.append(JointBlockResponse(
                block_id=block_id,
                section_id=window.corridor_id,
                line=window.line,
                start=possession.start_time,
                end=possession.end_time,
                window_start=window.start_time,
                window_end=window.end_time,
                departments=sorted({j.department for j in jobs}, key=DEPARTMENT_ORDER.index),
                jobs=jobs,
            ))

        left_out = sorted((tasks[t] for t in plan.unscheduled_tasks), key=lambda t: -(t.priority_score or 0.0))
        suitable = {
            t.task_id: [
                b.block_id for b in state.blocks
                if b.corridor_id == t.corridor_id and b.line in (t.line, Line.BOTH)
                and t.earliest_start <= b.start_time and b.end_time <= t.deadline
                and b.duration_minutes >= t.estimated_duration_min
            ]
            for t in left_out
        }
        gangs_busy = explain_plan_resource_blocking(plan, tasks.values(), state.blocks, state.resources, suitable)
        unplanned = []
        for task in left_out:
            code, reason, next_step = _why_unplanned(task, sections, task.task_id in gangs_busy)
            unplanned.append(UnplannedJobResponse(
                job=JobResponse(**_job_fields(task, sections)), reason_code=code, reason=reason, next_step=next_step,
            ))

        return WeeklyPlan(
            plan_id=plan.plan_id,
            status=plan.status,
            solver_status=plan.solver_status,
            week_start=plan.plan_start,
            week_end=plan.horizon_end,
            jobs_total=len(tasks),
            urgent_total=sum(1 for t in tasks.values() if is_critical(t)),
            ibps=JointPlanService._totals(plan, tasks),
            departments_alone=JointPlanService._totals(baselines[BASELINE_SILOED], tasks),
            departments_never_share=JointPlanService._totals(PlanService.departments_never_share_plan(state), tasks),
            blocks=sorted(blocks, key=lambda b: (b.start, b.block_id)),
            unplanned=unplanned,
        )
