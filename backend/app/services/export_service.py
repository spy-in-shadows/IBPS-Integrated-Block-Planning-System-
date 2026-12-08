"""
Export Service for IBPS.
Generates downloadable CSV and JSON files for railway block dispatch schedules,
contingency re-planning diffs, and data cleaning audit reports.
"""

import csv
import io
import json
from typing import List, Dict, Any, Optional
from datetime import datetime

from app.domain.enums import PlanStatus
from app.domain.models import BlockPlan, MaintenanceTask, BlockWindow, ScheduledTask
from app.services.pdf_writer import render_table_pdf


# Rolling Block Programme (RBP): one row per block and track section, the way a
# division circulates its block programme to the departments.
RBP_COLUMNS = [
    "S.No",
    "Section",
    "Date",
    "Block Time",
    "Duration (min)",
    "Corridor",
    "Block ID",
    "Departments",
    "Tasks",
    "Approver",
]


class ExportService:
    @staticmethod
    def rolling_block_programme_rows(
        plan: BlockPlan,
        tasks: List[MaintenanceTask],
        blocks: List[BlockWindow],
    ) -> List[Dict[str, str]]:
        """
        Rows of the Rolling Block Programme for one plan.

        One row per (used block, track section). Section is the task's ``section_id``;
        tasks without one fall back to the block's section list, else the corridor.
        Block time is the possession actually taken (the optimiser's chosen interval on
        flexible plans, otherwise the whole block window), in IST. Approver is the
        planner who approved the plan, or "Not approved (<status>)" before approval.
        Rows are sorted by block start, then section.
        """
        task_map = {t.task_id: t for t in tasks}
        block_map = {b.block_id: b for b in blocks}
        if plan.status == PlanStatus.APPROVED and plan.approved_by:
            approver = plan.approved_by
        else:
            approver = f"Not approved ({plan.status.value})"

        groups: Dict[tuple, List[ScheduledTask]] = {}
        for st in plan.scheduled_tasks:
            block = block_map.get(st.block_id)
            task = task_map.get(st.task_id)
            if task is not None and task.section_id:
                section = task.section_id
            elif block is not None and block.section_ids:
                section = ", ".join(block.section_ids)
            else:
                section = (block.corridor_id if block else (task.corridor_id if task else "")) or ""
            groups.setdefault((st.block_id, section), []).append(st)

        def possession(block_id: str):
            chosen = plan.block_windows.get(block_id)
            if chosen is not None:
                return chosen.start_time, chosen.end_time
            block = block_map.get(block_id)
            if block is not None:
                return block.start_time, block.end_time
            return None, None

        def sort_key(key: tuple):
            start, _ = possession(key[0])
            return (start.isoformat() if start else "", key[1], key[0])

        rows: List[Dict[str, str]] = []
        for index, key in enumerate(sorted(groups, key=sort_key), start=1):
            block_id, section = key
            start, end = possession(block_id)
            block = block_map.get(block_id)
            items = sorted(groups[key], key=lambda s: (s.scheduled_start, s.task_id))
            departments = sorted({task_map[s.task_id].department.value for s in items if s.task_id in task_map})
            task_labels = []
            for s in items:
                task = task_map.get(s.task_id)
                task_labels.append(f"{s.task_id} ({task.defect_type})" if task else s.task_id)
            rows.append({
                "S.No": str(index),
                "Section": section,
                "Date": start.strftime("%Y-%m-%d") if start else "",
                "Block Time": f"{start.strftime('%H:%M')}-{end.strftime('%H:%M')}" if start and end else "",
                "Duration (min)": str(int((end - start).total_seconds() // 60)) if start and end else "",
                "Corridor": block.corridor_id if block else "",
                "Block ID": block_id,
                "Departments": ", ".join(departments),
                "Tasks": "; ".join(task_labels),
                "Approver": approver,
            })
        return rows

    @staticmethod
    def _rbp_header(plan: BlockPlan) -> List[tuple]:
        return [
            ("Plan ID", plan.plan_id),
            ("Plan Status", plan.status.value),
            ("Approved By", plan.approved_by or ""),
            ("Approved At", plan.approved_at.strftime("%Y-%m-%d %H:%M IST") if plan.approved_at else ""),
            ("Horizon", plan.horizon.value),
            ("Generated At", plan.generated_at.strftime("%Y-%m-%d %H:%M IST")),
        ]

    @staticmethod
    def export_rolling_block_programme_csv(
        plan: BlockPlan,
        tasks: List[MaintenanceTask],
        blocks: List[BlockWindow],
    ) -> str:
        """Rolling Block Programme as CSV: '#' metadata lines, then one row per block and section."""
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["# IBPS ROLLING BLOCK PROGRAMME"])
        for label, value in ExportService._rbp_header(plan):
            writer.writerow([f"# {label}", value])
        writer.writerow([])
        writer.writerow(RBP_COLUMNS)
        for row in ExportService.rolling_block_programme_rows(plan, tasks, blocks):
            writer.writerow([row[col] for col in RBP_COLUMNS])
        return output.getvalue()

    @staticmethod
    def export_rolling_block_programme_pdf(
        plan: BlockPlan,
        tasks: List[MaintenanceTask],
        blocks: List[BlockWindow],
    ) -> bytes:
        """Rolling Block Programme as a landscape A4 PDF with the same columns as the CSV."""
        rows = ExportService.rolling_block_programme_rows(plan, tasks, blocks)
        subtitle = "   |   ".join(f"{label}: {value or '-'}" for label, value in ExportService._rbp_header(plan))
        return render_table_pdf(
            title="IBPS Rolling Block Programme",
            subtitle=subtitle,
            columns=RBP_COLUMNS,
            # Relative column widths; "Tasks" gets the most room. "Block ID" fits the longest
            # generated ID (BLK-KP-GAP-dd-HHMM-UP, P30) on one line.
            widths=[4, 13, 7, 7, 5, 7, 13, 10, 26, 9],
            rows=[[row[col] for col in RBP_COLUMNS] for row in rows],
            footer="Decision support only: final approval and block sanction remain with authorised railway personnel.",
        )
    @staticmethod
    def export_plan_json(plan: BlockPlan, tasks: List[MaintenanceTask], blocks: List[BlockWindow]) -> str:
        """Serialize a plan version with its dispatch context for audit/archive use."""
        payload = plan.model_dump(mode="json")
        payload["dispatch_context"] = {
            "tasks": [task.model_dump(mode="json") for task in tasks],
            "blocks": [block.model_dump(mode="json") for block in blocks],
        }
        return json.dumps(payload, indent=2)

    @staticmethod
    def export_schedule_csv(
        plan: BlockPlan,
        tasks: List[MaintenanceTask],
        blocks: List[BlockWindow],
    ) -> str:
        """
        Produces an official railway dispatch block schedule in CSV format.
        """
        task_map = {t.task_id: t for t in tasks}
        block_map = {b.block_id: b for b in blocks}

        output = io.StringIO()
        writer = csv.writer(output)

        # Header Comments / Metadata
        writer.writerow(["# IBPS OFFICIAL RAILWAY BLOCK DISPATCH SCHEDULE"])
        writer.writerow(["# Plan ID", plan.plan_id])
        writer.writerow(["# Generated At", plan.generated_at.isoformat()])
        writer.writerow(["# Horizon", plan.horizon.value])
        writer.writerow(["# Solver Status", plan.solver_status.value])
        writer.writerow(["# Plan Status", plan.status.value])
        writer.writerow(["# Approved By", plan.approved_by or ""])
        writer.writerow(["# Approved At", plan.approved_at.isoformat() if plan.approved_at else ""])
        writer.writerow(["# Status Note", plan.status_note or ""])
        writer.writerow(["# Pinned Tasks", len(plan.pinned_assignments)])
        writer.writerow(["# Total Tasks", plan.metrics.total_tasks])
        writer.writerow(["# Scheduled Tasks", plan.metrics.scheduled_tasks_count])
        writer.writerow(["# Unscheduled Tasks", plan.metrics.unscheduled_tasks_count])
        writer.writerow(["# Track Availability (%)", f"{plan.metrics.track_availability_pct:.1f}%"])
        writer.writerow(["# Average Block Time Utilization (%)", f"{plan.metrics.average_time_utilization_pct:.1f}%"])
        writer.writerow([])

        # Table 1: Scheduled Tasks
        writer.writerow([
            "Task ID",
            "Department",
            "Defect / Work Nature",
            "Severity",
            "Priority Score",
            "Corridor",
            "Location / Station",
            "Section",
            "Asset ID",
            "Assigned Block ID",
            "Block Window Start",
            "Block Window End",
            "Possession Start",
            "Possession End",
            "Task Start",
            "Task End",
            "Task Duration (min)",
            "Crew Allocated",
            "Status",
            "Assignment Explanation",
            "Pinned By Planner",
        ])

        for st in sorted(plan.scheduled_tasks, key=lambda x: (x.block_id, x.scheduled_start)):
            t = task_map.get(st.task_id)
            b = block_map.get(st.block_id)
            dept = t.department.value if t else ""
            defect = t.defect_type if t else ""
            sev = t.severity.value if t else ""
            prio = f"{t.priority_score:.1f}" if (t and t.priority_score is not None) else ""
            corridor = t.corridor_id if t else (b.corridor_id if b else "")
            loc = t.location if t else ""
            asset = t.asset_id if t else ""
            dur = t.estimated_duration_min if t else ""
            crew = t.crew_required if t else ""
            section = (t.section_id or "") if t else ""
            b_start = b.start_time.strftime("%Y-%m-%d %H:%M") if b else ""
            b_end = b.end_time.strftime("%Y-%m-%d %H:%M") if b else ""
            # Possession actually taken: the optimiser's chosen interval (flexible timing)
            # or the whole block window.
            chosen = plan.block_windows.get(st.block_id)
            p_start = chosen.start_time.strftime("%Y-%m-%d %H:%M") if chosen else b_start
            p_end = chosen.end_time.strftime("%Y-%m-%d %H:%M") if chosen else b_end
            t_start = st.scheduled_start.strftime("%Y-%m-%d %H:%M") if st.scheduled_start else ""
            t_end = st.scheduled_end.strftime("%Y-%m-%d %H:%M") if st.scheduled_end else ""

            writer.writerow([
                st.task_id,
                dept,
                defect,
                sev,
                prio,
                corridor,
                loc,
                section,
                asset,
                st.block_id,
                b_start,
                b_end,
                p_start,
                p_end,
                t_start,
                t_end,
                dur,
                crew,
                st.status.value,
                st.explanation,
                "YES" if plan.pinned_assignments.get(st.task_id) == st.block_id else "",
            ])

        writer.writerow([])
        # Table 2: Unscheduled Tasks Summary
        writer.writerow(["# UNSCHEDULED TASKS REQUIRING CONTINGENCY ATTENTION"])
        writer.writerow(["Task ID", "Department", "Defect Type", "Severity", "Priority Score", "Corridor", "Status"])
        for u_id in plan.unscheduled_tasks:
            t = task_map.get(u_id)
            if t:
                writer.writerow([
                    t.task_id,
                    t.department.value,
                    t.defect_type,
                    t.severity.value,
                    f"{t.priority_score:.1f}" if t.priority_score is not None else "",
                    t.corridor_id,
                    "UNSCHEDULED",
                ])

        return output.getvalue()

    @staticmethod
    def export_replan_diff_csv(diff_data: Dict[str, Any]) -> str:
        """
        Produces an emergency disruption diff report in CSV format.
        """
        output = io.StringIO()
        writer = csv.writer(output)

        writer.writerow(["# IBPS CONTINGENCY RE-PLANNING DISRUPTION DIFF REPORT"])
        writer.writerow(["# Base Plan ID", diff_data.get("previous_plan_id", "")])
        writer.writerow(["# Re-planned Plan ID", diff_data.get("new_plan_id", "")])
        writer.writerow(["# Emergency Incident Task ID", diff_data.get("emergency_task_id", "")])
        writer.writerow([])

        writer.writerow([
            "Task ID",
            "Action Category",
            "Previous Block Window",
            "Revised Block Window",
            "Operational Reason / Justification",
        ])

        for group_name, action_label in [
            ("tasks_added", "NEWLY_SCHEDULED"),
            ("tasks_moved", "RESCHEDULED"),
            ("tasks_displaced", "DISPLACED / POSTPONED"),
        ]:
            items = diff_data.get(group_name, [])
            for item in items:
                writer.writerow([
                    item.get("task_id", ""),
                    action_label,
                    item.get("previous_block_id") or "UNSCHEDULED",
                    item.get("new_block_id") or "UNSCHEDULED",
                    item.get("reason", ""),
                ])

        unchanged = diff_data.get("tasks_unchanged", [])
        for task_id in unchanged:
            writer.writerow([
                task_id,
                "UNCHANGED_COMMITMENT",
                "PRESERVED",
                "PRESERVED",
                "Soft pinning kept task in approved block window to minimize operational churn.",
            ])

        return output.getvalue()
