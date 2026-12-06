"""
Metrics Evaluator & Baseline Comparison Engine.
Calculates all KPIs strictly from live schedule output and the input data.
No KPI is built from hand-picked weights: every value is a count, a sum of
hours/minutes, or a ratio of measured quantities.

Time-based KPIs:
- Track availability = (corridor-hours in the planning horizon - possession
  hours of the blocks used) / corridor-hours, per corridor and overall. The
  horizon of a corridor runs from its earliest block start to its latest block
  end (over all candidate blocks on that corridor, used or not).
- Time utilisation of a used block = sum of the estimated durations of the
  tasks placed in it / (block duration x available_capacity), capped at 100%.

When the optimiser chose the timing of a block (flexible plans, `plan.block_windows`),
"block duration" and the possession, train and goods figures use the chosen interval,
not the whole block window. The planning horizon still spans the whole windows.

Deferred maintenance risk (lower is better) stops track availability improving just by
skipping work: every task left unscheduled adds priority_score x days_at_risk, where
days_at_risk = max(1, days from max(task earliest start, horizon start) to horizon end)
+ overdue days, and horizon = earliest block start to latest block end over all
candidate blocks. deferred_risk_pct divides by the same sum over all tasks.
"""

from datetime import datetime
from typing import List, Dict, Optional, Set, Tuple, Iterable
from app.domain.models import (
    MaintenanceTask,
    BlockWindow,
    TrainMovement,
    GoodsForecast,
    BlockPlan,
    ScheduledTask,
    PlanMetrics,
    MetricComparison,
    is_critical,
)
from app.domain.enums import Department
from app.domain.enums import Line
from app.domain.lines import line_share, train_hits_block
from app.domain.location import is_clubbed


TRACK_AVAILABILITY_FORMULA = (
    "(corridor-hours in horizon - possession hours of blocks used) / corridor-hours x 100; "
    "horizon per corridor = earliest block start to latest block end"
)
TIME_UTILIZATION_FORMULA = (
    "mean over used blocks of min(100, sum of task durations / (block duration x available capacity) x 100)"
)
SLOT_UTILIZATION_FORMULA = (
    "mean over used blocks of min(100, tasks placed / available capacity x 100)"
)
GOODS_EXPOSURE_FORMULA = (
    "sum over goods forecasts overlapping a used block of expected trains x probability "
    "x (overlap hours / forecast window hours)"
)

DEFERRED_RISK_FORMULA = (
    "sum over unscheduled tasks of priority score x days at risk / same sum over all tasks x 100; "
    "days at risk = max(1, days from max(earliest start, horizon start) to horizon end) + overdue days; "
    "horizon = earliest block start to latest block end over all candidate blocks"
)

# Priority score used when a task has none (same fallback as priority score fulfilled).
DEFAULT_PRIORITY_SCORE = 50.0


def _merged_hours(intervals: Iterable[Tuple[datetime, datetime]]) -> float:
    """Length in hours of the union of [start, end) intervals (overlaps counted once)."""
    total = 0.0
    cur_start = cur_end = None
    for start, end in sorted(i for i in intervals if i[1] > i[0]):
        if cur_end is None or start > cur_end:
            if cur_end is not None:
                total += (cur_end - cur_start).total_seconds()
            cur_start, cur_end = start, end
        elif end > cur_end:
            cur_end = end
    if cur_end is not None:
        total += (cur_end - cur_start).total_seconds()
    return total / 3600.0


def planning_horizon(blocks: Iterable[BlockWindow]) -> Optional[Tuple[datetime, datetime]]:
    """(earliest block start, latest block end) over the given blocks, or None if there are none."""
    blocks = list(blocks)
    if not blocks:
        return None
    return min(b.start_time for b in blocks), max(b.end_time for b in blocks)


def task_days_at_risk(task: MaintenanceTask, horizon: Optional[Tuple[datetime, datetime]]) -> float:
    """max(1, days from max(task earliest start, horizon start) to horizon end) + overdue days."""
    days = 0.0
    if horizon is not None:
        h_start, h_end = horizon
        days = (h_end - max(task.earliest_start, h_start)).total_seconds() / 86400.0
    return max(1.0, days) + task.overdue_days


def compute_deferred_risk(
    tasks: Iterable[MaintenanceTask],
    scheduled_task_ids: Iterable[str],
    blocks: Iterable[BlockWindow],
) -> Tuple[float, float, int]:
    """
    Deferred maintenance risk left by a plan.

    Returns (deferred_risk, deferred_risk_pct, deferred_critical_tasks):
    - deferred_risk = sum over unscheduled tasks of priority_score x days_at_risk
    - deferred_risk_pct = deferred_risk / (same sum over all tasks) x 100
    - deferred_critical_tasks = unscheduled tasks with CRITICAL priority band or CRITICAL severity
    The horizon is the earliest block start to the latest block end over `blocks`.
    """
    horizon = planning_horizon(blocks)
    scheduled = set(scheduled_task_ids)
    total = deferred = 0.0
    critical = 0
    for t in tasks:
        score = t.priority_score if t.priority_score is not None else DEFAULT_PRIORITY_SCORE
        risk = score * task_days_at_risk(t, horizon)
        total += risk
        if t.task_id not in scheduled:
            deferred += risk
            if is_critical(t):
                critical += 1
    pct = deferred / total * 100.0 if total > 0 else 0.0
    return round(deferred, 2), round(pct, 2), critical


def compute_track_availability(
    blocks: Iterable[BlockWindow],
    used_block_ids: Iterable[str],
    possession_windows: Optional[Dict[str, Tuple[datetime, datetime]]] = None,
) -> Tuple[float, Dict[str, float], float, float]:
    """
    Track availability from block possession time.

    Returns (overall_pct, per_corridor_pct, total_corridor_hours, total_possession_hours).
    For each corridor the horizon is min(block start) .. max(block end) over all of
    its blocks; possession hours are the union of the used blocks' windows on it
    (a block in `possession_windows` counts with that interval instead of its window).
    Overall = (sum corridor-hours - sum possession hours) / sum corridor-hours.

    Lines (P29): the union is taken per line of the double-line corridor (a BOTH block
    takes both lines) and the two lines' unions are averaged, so a single-line block
    takes half the corridor (app.domain.lines.line_share). With every block on BOTH
    this is the plain union, as before.
    """
    used = set(used_block_ids)
    windows = possession_windows or {}
    by_corridor: Dict[str, List[BlockWindow]] = {}
    for b in blocks:
        by_corridor.setdefault(b.corridor_id, []).append(b)

    per_corridor: Dict[str, float] = {}
    total_horizon = 0.0
    total_possession = 0.0
    for corridor_id in sorted(by_corridor):
        corridor_blocks = by_corridor[corridor_id]
        start, end = planning_horizon(corridor_blocks)
        horizon_h = (end - start).total_seconds() / 3600.0
        per_line = [
            _merged_hours(
                windows.get(b.block_id, (b.start_time, b.end_time))
                for b in corridor_blocks
                if b.block_id in used and b.line in (line, Line.BOTH)
            )
            for line in (Line.UP, Line.DN)
        ]
        possession_h = (per_line[0] + per_line[1]) / 2.0
        total_horizon += horizon_h
        total_possession += possession_h
        per_corridor[corridor_id] = (
            round((horizon_h - possession_h) / horizon_h * 100.0, 2) if horizon_h > 0 else 100.0
        )

    overall = (
        (total_horizon - total_possession) / total_horizon * 100.0 if total_horizon > 0 else 100.0
    )
    return round(overall, 2), per_corridor, round(total_horizon, 2), round(total_possession, 2)


def compute_time_utilization(
    scheduled_tasks: Iterable[ScheduledTask],
    tasks: Dict[str, MaintenanceTask],
    blocks: Dict[str, BlockWindow],
    possession_windows: Optional[Dict[str, Tuple[datetime, datetime]]] = None,
) -> Tuple[Dict[str, float], float]:
    """
    Time utilisation per used block and its mean.

    Per block = sum(task.estimated_duration_min) / (block.duration_minutes x available_capacity),
    capped at 100%. A block in `possession_windows` uses the length of that interval.
    Returns (per_block_pct, average_pct).
    """
    windows = possession_windows or {}
    task_minutes: Dict[str, float] = {}
    for st in scheduled_tasks:
        if st.block_id in blocks and st.task_id in tasks:
            task_minutes[st.block_id] = (
                task_minutes.get(st.block_id, 0.0) + tasks[st.task_id].estimated_duration_min
            )

    per_block: Dict[str, float] = {}
    for block_id in sorted(task_minutes):
        block = blocks[block_id]
        if block_id in windows:
            w_start, w_end = windows[block_id]
            minutes = int((w_end - w_start).total_seconds() / 60)
        else:
            minutes = block.duration_minutes
        capacity_minutes = minutes * block.available_capacity
        pct = task_minutes[block_id] / capacity_minutes * 100.0 if capacity_minutes > 0 else 100.0
        per_block[block_id] = round(min(100.0, pct), 2)

    average = sum(per_block.values()) / len(per_block) if per_block else 0.0
    return per_block, round(average, 2)


class MetricsEvaluator:
    """Computes comprehensive plan KPIs and comparative metrics between Baseline and IBPS."""

    def __init__(
        self,
        tasks: List[MaintenanceTask],
        blocks: List[BlockWindow],
        trains: List[TrainMovement],
        goods: List[GoodsForecast],
    ):
        self.tasks = {t.task_id: t for t in tasks}
        self.blocks = {b.block_id: b for b in blocks}
        self.trains = trains
        self.goods = goods

    def possession_windows(self, plan: BlockPlan, block_ids: Iterable[str]) -> Dict[str, Tuple[datetime, datetime]]:
        """(start, end) possessed in each known block: the chosen interval when the plan has
        one for the block, else the whole block window."""
        result: Dict[str, Tuple[datetime, datetime]] = {}
        for b_id in block_ids:
            if b_id not in self.blocks:
                continue
            chosen = plan.block_windows.get(b_id)
            block = self.blocks[b_id]
            result[b_id] = (chosen.start_time, chosen.end_time) if chosen else (block.start_time, block.end_time)
        return result

    def evaluate_plan(self, plan: BlockPlan) -> PlanMetrics:
        """Computes all PlanMetrics for a given BlockPlan."""
        scheduled_tasks = plan.scheduled_tasks
        scheduled_task_ids = {st.task_id for st in scheduled_tasks}
        unscheduled_task_ids = [t_id for t_id in self.tasks if t_id not in scheduled_task_ids]

        total_tasks_count = len(self.tasks)
        scheduled_count = len(scheduled_tasks)
        unscheduled_count = len(unscheduled_task_ids)

        # Priority & Critical Tasks
        critical_tasks = [t for t in self.tasks.values() if is_critical(t)]
        total_critical_count = len(critical_tasks)
        critical_completed_count = sum(1 for t in critical_tasks if t.task_id in scheduled_task_ids)

        total_priority_score = sum((t.priority_score or 50.0) for t in self.tasks.values())
        completed_priority_score = sum(
            (self.tasks[st.task_id].priority_score or 50.0)
            for st in scheduled_tasks
            if st.task_id in self.tasks
        )
        priority_completion_pct = (
            (completed_priority_score / total_priority_score * 100.0)
            if total_priority_score > 0 else 0.0
        )

        # Blocks used & Block Hours. Each used block is possessed for its chosen interval
        # (flexible plans) or its whole window.
        blocks_used_ids = sorted(list({st.block_id for st in scheduled_tasks}))
        windows = self.possession_windows(plan, blocks_used_ids)
        total_block_hours = sum(
            (end - start).total_seconds() / 3600.0 * (line_share(self.blocks[b_id].line) if b_id in self.blocks else 1.0)
            for b_id, (start, end) in windows.items()
        )

        # Operational Train Disruption on Used Blocks
        train_conflicts_count = 0
        total_train_disruption_penalty = 0.0
        for b_id in blocks_used_ids:
            if b_id not in self.blocks:
                continue
            block = self.blocks[b_id]
            b_start, b_end = windows[b_id]
            for trn in self.trains:
                if train_hits_block(trn, block):
                    if max(b_start, trn.start_time) < min(b_end, trn.end_time):
                        train_conflicts_count += 1
                        total_train_disruption_penalty += trn.disruption_penalty

        # Goods traffic exposure: expected goods trains whose forecast window overlaps a
        # used block, pro-rated by the share of the forecast window that is blocked.
        goods_exposure = 0.0
        for b_id in blocks_used_ids:
            if b_id not in self.blocks:
                continue
            block = self.blocks[b_id]
            b_start, b_end = windows[b_id]
            for gf in self.goods:
                if gf.corridor_id != block.corridor_id:
                    continue
                overlap_s = (min(b_end, gf.end_time) - max(b_start, gf.start_time)).total_seconds()
                window_s = (gf.end_time - gf.start_time).total_seconds()
                if overlap_s > 0 and window_s > 0:
                    goods_exposure += gf.expected_goods_trains * gf.probability * (overlap_s / window_s)

        # Block Capacity Utilization & Clubbing
        # A block counts as clubbed when two or more departments work in the same track
        # section of it on compatible lines; departments in the same block but far apart,
        # or on the UP and the DN line of one section, do not count.
        block_dept_sections: Dict[str, List[tuple]] = {b_id: [] for b_id in blocks_used_ids}
        block_slots_map: Dict[str, int] = {b_id: 0 for b_id in blocks_used_ids}

        for st in scheduled_tasks:
            if st.block_id in block_dept_sections and st.task_id in self.tasks:
                task = self.tasks[st.task_id]
                block_dept_sections[st.block_id].append((task.department, task.section_id, task.line))
                block_slots_map[st.block_id] += 1

        multi_dept_clubbed_count = sum(1 for pairs in block_dept_sections.values() if is_clubbed(pairs))

        # Average Utilization (%) across used blocks
        utilization_percentages = []
        for b_id in blocks_used_ids:
            if b_id in self.blocks:
                cap = self.blocks[b_id].available_capacity
                slots = block_slots_map[b_id]
                utilization_percentages.append(min(100.0, (slots / cap) * 100.0))
        
        avg_utilization = (
            sum(utilization_percentages) / len(utilization_percentages)
            if utilization_percentages else 0.0
        )

        # Measured track availability and time-based block utilisation
        track_avail, track_avail_by_corridor, horizon_hours, possession_hours = compute_track_availability(
            self.blocks.values(), blocks_used_ids, windows
        )
        time_util_by_block, avg_time_util = compute_time_utilization(
            scheduled_tasks, self.tasks, self.blocks, windows
        )
        deferred_risk, deferred_risk_pct, deferred_critical = compute_deferred_risk(
            self.tasks.values(), scheduled_task_ids, self.blocks.values()
        )

        metrics = PlanMetrics(
            total_tasks=total_tasks_count,
            scheduled_tasks_count=scheduled_count,
            unscheduled_tasks_count=unscheduled_count,
            total_critical_tasks=total_critical_count,
            critical_tasks_completed=critical_completed_count,
            total_priority_score=round(total_priority_score, 2),
            completed_priority_score=round(completed_priority_score, 2),
            priority_score_completion_pct=round(priority_completion_pct, 2),
            blocks_used_count=len(blocks_used_ids),
            total_block_hours=round(total_block_hours, 2),
            train_conflicts_count=train_conflicts_count,
            total_train_disruption_penalty=round(total_train_disruption_penalty, 2),
            expected_goods_trains_affected=round(goods_exposure, 2),
            average_block_utilization_pct=round(avg_utilization, 2),
            multi_department_clubbed_blocks_count=multi_dept_clubbed_count,
            track_availability_pct=track_avail,
            track_availability_pct_by_corridor=track_avail_by_corridor,
            corridor_horizon_hours=horizon_hours,
            possession_hours_used=possession_hours,
            time_utilization_pct_by_block=time_util_by_block,
            average_time_utilization_pct=avg_time_util,
            deferred_risk=deferred_risk,
            deferred_risk_pct=deferred_risk_pct,
            deferred_critical_tasks=deferred_critical,
        )

        plan.metrics = metrics
        plan.blocks_used = blocks_used_ids
        plan.unscheduled_tasks = unscheduled_task_ids
        return metrics

    def compare_plans(self, baseline: BlockPlan, optimized: BlockPlan) -> List[MetricComparison]:
        """Produces side-by-side metric comparison table between Baseline and Optimized plans."""
        bm = baseline.metrics
        om = optimized.metrics

        def make_comp(
            name: str,
            display: str,
            b_val: float,
            o_val: float,
            unit: str,
            higher_is_better: bool,
            formula: str,
        ) -> MetricComparison:
            delta = o_val - b_val
            if b_val != 0:
                if higher_is_better:
                    pct = ((o_val - b_val) / abs(b_val)) * 100.0
                else:
                    pct = ((b_val - o_val) / abs(b_val)) * 100.0
            else:
                if o_val == 0:
                    pct = 0.0
                else:
                    pct = 100.0 if (o_val > 0 if higher_is_better else o_val < 0) else -100.0

            return MetricComparison(
                metric_name=name,
                display_name=display,
                baseline_value=round(b_val, 2),
                optimized_value=round(o_val, 2),
                delta=round(delta, 2),
                improvement_pct=round(pct, 2),
                unit=unit,
                higher_is_better=higher_is_better,
                formula=formula,
            )

        comparisons = [
            make_comp(
                "critical_tasks_completed",
                "Critical Safety Defects Cleared",
                float(bm.critical_tasks_completed),
                float(om.critical_tasks_completed),
                "tasks",
                True,
                "count of scheduled tasks with CRITICAL priority band or CRITICAL severity",
            ),
            make_comp(
                "priority_score_completion_pct",
                "Priority Score Fulfilled",
                bm.priority_score_completion_pct,
                om.priority_score_completion_pct,
                "%",
                True,
                "sum of scheduled task priority scores / sum of all task priority scores x 100",
            ),
            make_comp(
                "track_availability_pct",
                "Track Availability",
                bm.track_availability_pct,
                om.track_availability_pct,
                "%",
                True,
                TRACK_AVAILABILITY_FORMULA,
            ),
            make_comp(
                "deferred_risk_pct",
                "Deferred Maintenance Risk",
                bm.deferred_risk_pct,
                om.deferred_risk_pct,
                "%",
                False,
                DEFERRED_RISK_FORMULA,
            ),
            make_comp(
                "deferred_critical_tasks",
                "Critical Tasks Deferred",
                float(bm.deferred_critical_tasks),
                float(om.deferred_critical_tasks),
                "tasks",
                False,
                "count of unscheduled tasks with CRITICAL priority band or CRITICAL severity",
            ),
            make_comp(
                "total_block_hours",
                "Total Track Possession Hours Used",
                bm.total_block_hours,
                om.total_block_hours,
                "hrs",
                False,
                "sum of possessed hours of the blocks used (the chosen interval when the optimiser timed the block, else the whole window)",
            ),
            make_comp(
                "average_time_utilization_pct",
                "Average Block Time Utilization",
                bm.average_time_utilization_pct,
                om.average_time_utilization_pct,
                "%",
                True,
                TIME_UTILIZATION_FORMULA,
            ),
            make_comp(
                "average_block_utilization_pct",
                "Average Block Slot Utilization",
                bm.average_block_utilization_pct,
                om.average_block_utilization_pct,
                "%",
                True,
                SLOT_UTILIZATION_FORMULA,
            ),
            make_comp(
                "multi_department_clubbed_blocks_count",
                "Cross-Department Coordinated Blocks",
                float(bm.multi_department_clubbed_blocks_count),
                float(om.multi_department_clubbed_blocks_count),
                "blocks",
                True,
                "count of used blocks in which 2 or more departments work in the same track section",
            ),
            make_comp(
                "train_conflicts_count",
                "Train Conflicts / Disruptions",
                float(bm.train_conflicts_count),
                float(om.train_conflicts_count),
                "conflicts",
                False,
                "count of (used block, train) pairs on the same corridor with overlapping times",
            ),
        ]

        return comparisons

    def compare_with_strongest(
        self, baselines: Dict[str, BlockPlan], optimized: BlockPlan
    ) -> List[MetricComparison]:
        """Compare the optimised plan, metric by metric, against the strongest baseline.

        ``baselines`` maps a baseline name to its (evaluated) plan. For every metric the
        baseline with the best value (highest, or lowest when lower is better) is the
        reference; ties go to the earliest baseline in ``baselines``. Each comparison
        records that baseline's name and every baseline's value.
        """
        if not baselines:
            raise ValueError("compare_with_strongest needs at least one baseline plan")
        per_baseline = {name: self.compare_plans(plan, optimized) for name, plan in baselines.items()}
        names = list(per_baseline)
        result: List[MetricComparison] = []
        for i, first in enumerate(per_baseline[names[0]]):
            best_name = names[0]
            for name in names[1:]:
                v = per_baseline[name][i].baseline_value
                best_v = per_baseline[best_name][i].baseline_value
                if (v > best_v) if first.higher_is_better else (v < best_v):
                    best_name = name
            chosen = per_baseline[best_name][i].model_copy(update={
                "baseline_name": best_name,
                "baseline_values": {name: per_baseline[name][i].baseline_value for name in names},
            })
            result.append(chosen)
        return result
