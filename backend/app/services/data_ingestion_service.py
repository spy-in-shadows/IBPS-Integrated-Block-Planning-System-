"""
Data Ingestion, Cleaning, and Validation Engine for IBPS.
Parses CSV uploads from Railway Officials, normalizes field formats,
detects integrity errors / cycles, and generates a detailed audit report.
"""

from datetime import datetime, timedelta
import csv
import io
import re
from typing import List, Dict, Any, Tuple, Optional, Set

from app.core.clock import ist_datetime, to_ist
from app.domain.location import section_from_location
from app.domain.models import (
    BlockWindow,
    CrewPool,
    GoodsForecast,
    Machine,
    MaintenanceTask,
    ResourcePools,
    TrainMovement,
)
from app.optimization.resources import unknown_machine_errors
from app.domain.enums import (
    Department,
    Severity,
    TaskStatus,
    TrainType,
    Direction,
    Line,
    TrafficDensity,
)


class DataCleaningReport:
    """Detailed audit report of data cleaning and verification operations."""
    def __init__(self, entity_type: str = "tasks"):
        self.entity_type = entity_type
        self.total_rows: int = 0
        self.valid_rows: int = 0
        self.auto_corrected_count: int = 0
        self.warnings_count: int = 0
        self.rejected_count: int = 0
        self.corrections: List[Dict[str, Any]] = []
        self.warnings: List[Dict[str, Any]] = []
        self.rejected_rows: List[Dict[str, Any]] = []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entity_type": self.entity_type,
            "total_rows": self.total_rows,
            "valid_rows": self.valid_rows,
            "auto_corrected_count": self.auto_corrected_count,
            "warnings_count": self.warnings_count,
            "rejected_count": self.rejected_count,
            "corrections": self.corrections[:50],
            "warnings": self.warnings[:50],
            "rejected_rows": self.rejected_rows[:50],
        }


class DataIngestionService:
    """Service to parse, sanitize, clean, and validate Railway CSV datasets."""

    TASK_HEADER_ALIASES: Dict[str, List[str]] = {
        "task_id": ["task_id", "taskid", "task id", "id", "task_no", "work_id"],
        "department": ["department", "dept", "dept_code", "wing", "discipline"],
        "asset_id": ["asset_id", "assetid", "asset id", "asset", "track_id", "point_id", "ohe_mast"],
        "asset_type": ["asset_type", "assettype", "type", "equipment"],
        "corridor_id": ["corridor_id", "corridor", "section", "route", "corridor id"],
        "location": ["location", "km", "chainage", "yard", "station", "loc"],
        # "section" alone already means the corridor, so the track section needs a longer name.
        "section_id": ["section_id", "track_section", "track section", "km_section", "sub_section", "work_section"],
        # Line of the work (P29): UP, DN or BOTH; blank = not known (any block).
        "line": ["line", "track_line", "line_id", "work_line"],
        "defect_type": ["defect_type", "defect", "activity", "work_nature", "fault", "issue"],
        "severity": ["severity", "priority", "criticality_level", "urgency"],
        "criticality": ["criticality", "asset_criticality", "importance", "criticality_score"],
        "safety_risk": ["safety_risk", "safety", "risk", "hazard_rating", "risk_score"],
        "overdue_days": ["overdue_days", "overdue", "days_overdue", "delay_days"],
        "estimated_duration_min": ["estimated_duration_min", "duration_min", "duration", "duration_minutes", "duration (min)", "estimated_duration"],
        "crew_required": ["crew_required", "crew", "gang_size", "manpower", "staff_required"],
        "resource_requirements": ["resource_requirements", "machines", "machine_ids", "resources", "machinery", "equipment_needed"],
        "precedence": ["precedence", "prerequisite", "depends_on", "predecessor", "pred"],
        "incompatible_tasks": ["incompatible_tasks", "incompatible", "conflicts_with", "mutual_exclusion"],
        "earliest_start": ["earliest_start", "start_time", "valid_from", "from_time", "earliest start"],
        "deadline": ["deadline", "target_date", "valid_to", "to_time", "due_date"],
        "traffic_criticality": ["traffic_criticality", "traffic_impact", "line_importance"],
    }

    BLOCK_HEADER_ALIASES: Dict[str, List[str]] = {
        "block_id": ["block_id", "blockid", "block id", "id", "window_id", "slot_id"],
        "corridor_id": ["corridor_id", "corridor", "section", "route"],
        "section_ids": ["section_ids", "section_id", "track_sections", "track_section", "track sections", "km_sections"],
        # Line the block takes (P29): UP, DN or BOTH; blank = BOTH (corridor-level block).
        "line": ["line", "track_line", "line_id", "block_line"],
        "start_time": ["start_time", "start", "from", "window_start", "from_time"],
        "end_time": ["end_time", "end", "to", "window_end", "to_time"],
        "available_capacity": ["available_capacity", "capacity", "slots", "max_tasks", "task_capacity"],
        "resource_capacity": ["resource_capacity", "crew_capacity", "max_crew", "gang_capacity", "manpower_limit"],
        "safety_constraints": ["safety_constraints", "safety", "permissions", "possession_type", "block_type"],
        "permitted_departments": ["permitted_departments", "departments", "allowed_depts", "depts"],
        "traffic_density": ["traffic_density", "density", "traffic", "traffic_level"],
    }

    TRAIN_HEADER_ALIASES: Dict[str, List[str]] = {
        "train_id": ["train_id", "train_no", "train id", "train", "train_number", "id"],
        "corridor_id": ["corridor_id", "corridor", "section", "route"],
        "train_type": ["train_type", "type", "category", "service_type"],
        "direction": ["direction", "dir", "line", "movement"],
        "start_time": ["start_time", "start", "entry_time", "departure"],
        "end_time": ["end_time", "end", "exit_time", "arrival"],
        "operational_priority": ["operational_priority", "priority", "importance", "rank"],
        "disruption_penalty": ["disruption_penalty", "penalty", "disruption_cost", "delay_cost"],
    }

    # Crew pools and named machines (P28).
    CREW_POOL_HEADER_ALIASES: Dict[str, List[str]] = {
        "pool_id": ["pool_id", "pool", "pool id", "id"],
        "department": ["department", "dept", "wing", "discipline"],
        "depot": ["depot", "depot_name", "base", "home_depot"],
        "corridor_ids": ["corridor_ids", "corridors", "serves_corridors", "corridor", "routes"],
        "gangs": ["gangs", "gang_count", "number_of_gangs", "no_of_gangs"],
        "gang_size": ["gang_size", "staff_per_gang", "gang_strength", "men_per_gang"],
    }

    MACHINE_HEADER_ALIASES: Dict[str, List[str]] = {
        "machine_id": ["machine_id", "machine", "machine id", "id", "machine_no"],
        "machine_type": ["machine_type", "type", "kind", "category"],
        "department": ["department", "dept", "owner", "wing"],
        "home_corridor_id": ["home_corridor_id", "home_corridor", "home corridor", "base_corridor", "corridor"],
        "buffer_minutes": ["buffer_minutes", "buffer", "buffer (min)", "turnaround_min", "travel_buffer_min", "turnaround"],
    }

    @staticmethod
    def _fuzzy_map_headers(fieldnames: List[str], alias_map: Dict[str, List[str]]) -> Dict[str, str]:
        mapping: Dict[str, str] = {}
        for raw in fieldnames:
            normalized_raw = re.sub(r"[\s-]+", "_", raw.strip().lower())
            matched_attr = None
            for attr, aliases in alias_map.items():
                normalized_aliases = {re.sub(r"[\s-]+", "_", alias.strip().lower()) for alias in aliases}
                if normalized_raw in normalized_aliases:
                    matched_attr = attr
                    break
            if matched_attr:
                mapping[raw] = matched_attr
        return mapping

    @staticmethod
    def parse_datetime(raw_value: Any) -> Optional[datetime]:
        if not raw_value:
            return None
        if isinstance(raw_value, datetime):
            return to_ist(raw_value)

        val_str = str(raw_value).strip()
        formats = [
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%d/%m/%Y %H:%M:%S",
            "%d/%m/%Y %H:%M",
            "%d-%m-%Y %H:%M:%S",
            "%d-%m-%Y %H:%M",
            "%Y-%m-%d",
            "%d/%m/%Y",
            "%d-%m-%Y",
        ]
        for fmt in formats:
            try:
                return to_ist(datetime.strptime(val_str, fmt))
            except ValueError:
                continue
        try:
            return to_ist(datetime.fromisoformat(val_str))
        except Exception:
            return None

    @staticmethod
    def parse_department(val: Any) -> Department:
        s = str(val or "").strip().upper()
        if "ENG" in s or "CIVIL" in s or "P-WAY" in s or "PWAY" in s or "TRACK" in s or "BRIDGE" in s:
            return Department.ENGINEERING
        if "S&T" in s or "SIGNAL" in s or "TELECOM" in s or "ST" in s or "SIG" in s:
            return Department.S_AND_T
        if "TRD" in s or "OHE" in s or "TRACTION" in s or "ELECT" in s or "POWER" in s:
            return Department.TRD
        return Department.ENGINEERING

    @staticmethod
    def parse_severity(val: Any) -> Severity:
        s = str(val or "").strip().upper()
        if "CRIT" in s or s in ("1", "P1", "EMERGENCY", "VERY HIGH"):
            return Severity.CRITICAL
        if "MAJ" in s or s in ("2", "P2", "HIGH"):
            return Severity.MAJOR
        if "MIN" in s or s in ("3", "P3", "MEDIUM"):
            return Severity.MINOR
        return Severity.ROUTINE

    @staticmethod
    def parse_line(val: Any):
        """Line from a CSV cell: Line, None for a blank cell, False if not recognised."""
        raw = str(val or "").strip().upper()
        if not raw:
            return None
        aliases = {"UP": Line.UP, "DN": Line.DN, "DOWN": Line.DN, "BOTH": Line.BOTH, "UP+DN": Line.BOTH, "ALL": Line.BOTH}
        return aliases.get(raw, False)

    @staticmethod
    def parse_list(val: Any) -> List[str]:
        if not val:
            return []
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x).strip()]
        val_str = str(val).strip().strip("[]\"'")
        if not val_str:
            return []
        items = re.split(r"[,;|/]", val_str)
        return [i.strip() for i in items if i.strip()]

    def clean_and_parse_tasks(self, csv_content: str, default_base_time: Optional[datetime] = None) -> Tuple[List[MaintenanceTask], DataCleaningReport]:
        report = DataCleaningReport(entity_type="tasks")
        tasks: List[MaintenanceTask] = []
        base_t = to_ist(default_base_time) if default_base_time else ist_datetime(2026, 9, 1)

        reader = csv.DictReader(io.StringIO(csv_content))
        if not reader.fieldnames:
            report.rejected_rows.append({"row": 0, "reason": "Empty CSV or no header row found."})
            return [], report

        header_map = self._fuzzy_map_headers(reader.fieldnames, self.TASK_HEADER_ALIASES)
        seen_ids: Set[str] = set()

        for row_idx, raw_row in enumerate(reader, start=2):
            report.total_rows += 1
            row_data: Dict[str, Any] = {}
            for col_name, raw_val in raw_row.items():
                if col_name in header_map:
                    row_data[header_map[col_name]] = (raw_val or "").strip()

            task_id = row_data.get("task_id")
            if not task_id:
                task_id = f"TASK-GEN-{row_idx:03d}"
                report.auto_corrected_count += 1
                report.corrections.append({
                    "row": row_idx,
                    "field": "task_id",
                    "original": "",
                    "corrected": task_id,
                    "reason": "Missing task ID, auto-generated unique identifier."
                })

            if task_id in seen_ids:
                report.rejected_count += 1
                report.rejected_rows.append({
                    "row": row_idx,
                    "task_id": task_id,
                    "reason": f"Duplicate task ID '{task_id}'. Task IDs must be unique."
                })
                continue
            seen_ids.add(task_id)

            raw_dept = row_data.get("department")
            dept = self.parse_department(raw_dept)
            if raw_dept and raw_dept.upper() != dept.value:
                report.auto_corrected_count += 1
                report.corrections.append({
                    "row": row_idx,
                    "field": "department",
                    "original": raw_dept,
                    "corrected": dept.value,
                    "reason": "Standardized department naming."
                })

            raw_sev = row_data.get("severity")
            sev = self.parse_severity(raw_sev)

            corridor = row_data.get("corridor_id", "").strip().upper()
            if not corridor:
                corridor = "CSTM-KYN"
                report.warnings_count += 1
                report.warnings.append({
                    "row": row_idx,
                    "task_id": task_id,
                    "message": "Missing corridor_id, defaulted to 'CSTM-KYN'."
                })

            earliest_start = self.parse_datetime(row_data.get("earliest_start"))
            deadline = self.parse_datetime(row_data.get("deadline"))
            if not earliest_start:
                earliest_start = base_t
                report.auto_corrected_count += 1
                report.corrections.append({
                    "row": row_idx,
                    "field": "earliest_start",
                    "original": row_data.get("earliest_start", ""),
                    "corrected": earliest_start.isoformat(),
                    "reason": "Invalid or missing earliest_start; defaulted to horizon base."
                })
            if not deadline or deadline <= earliest_start:
                deadline = earliest_start + timedelta(days=3)
                report.auto_corrected_count += 1
                report.corrections.append({
                    "row": row_idx,
                    "field": "deadline",
                    "original": row_data.get("deadline", ""),
                    "corrected": deadline.isoformat(),
                    "reason": "Deadline was missing or earlier than start; adjusted to +3 days."
                })

            def parse_num(key: str, default: float, min_val: float, max_val: float) -> float:
                raw = row_data.get(key, "")
                cleaned = re.sub(r"[^\d.]", "", str(raw))
                try:
                    num = float(cleaned) if cleaned else default
                except ValueError:
                    num = default
                return max(min_val, min(max_val, num))

            criticality = parse_num("criticality", 60.0 if sev == Severity.CRITICAL else 40.0, 0.0, 100.0)
            safety_risk = parse_num("safety_risk", 75.0 if sev == Severity.CRITICAL else 35.0, 0.0, 100.0)
            overdue_days = int(parse_num("overdue_days", 0.0, 0.0, 365.0))
            duration = int(parse_num("estimated_duration_min", 120.0, 15.0, 720.0))
            crew = int(parse_num("crew_required", 4.0, 1.0, 50.0))
            traffic_crit = parse_num("traffic_criticality", 50.0, 0.0, 100.0)

            precedence = self.parse_list(row_data.get("precedence"))
            incompatible = self.parse_list(row_data.get("incompatible_tasks"))

            # Track section: used for clubbing (only work in the same section counts) and
            # for blocks limited to some sections. Taken from the column if given,
            # otherwise derived from the KM post in the location ("KM 62/14" -> KM060-070).
            raw_location = row_data.get("location") or ""
            section_id = (row_data.get("section_id") or "").strip().upper() or None
            if section_id is None:
                section_id = section_from_location(corridor, raw_location)
                if section_id:
                    report.auto_corrected_count += 1
                    report.corrections.append({
                        "row": row_idx,
                        "field": "section_id",
                        "original": "",
                        "corrected": section_id,
                        "reason": "Missing track section; derived from the KM post in the location."
                    })
                else:
                    report.warnings_count += 1
                    report.warnings.append({
                        "row": row_idx,
                        "task_id": task_id,
                        "message": "No track section and no KM post in the location; the task only clubs "
                                   "with other tasks of unknown location in the same block."
                    })

            task_line = self.parse_line(row_data.get("line"))
            if task_line is False:
                task_line = None
                report.warnings_count += 1
                report.warnings.append({
                    "row": row_idx,
                    "task_id": task_id,
                    "message": f"Line '{row_data.get('line')}' is not UP, DN or BOTH; the task can use any line's block.",
                })

            task = MaintenanceTask(
                task_id=task_id,
                department=dept,
                line=task_line,
                asset_id=row_data.get("asset_id") or f"AST-{corridor[:3]}-{row_idx:02d}",
                asset_type=row_data.get("asset_type") or "RAIL_ASSET",
                corridor_id=corridor,
                location=raw_location or "KM 0/0",
                section_id=section_id,
                defect_type=row_data.get("defect_type") or "ROUTINE_INSPECTION",
                severity=sev,
                criticality=criticality,
                safety_risk=safety_risk,
                overdue_days=overdue_days,
                estimated_duration_min=duration,
                crew_required=crew,
                resource_requirements=self.parse_list(row_data.get("resource_requirements")),
                precedence=precedence,
                incompatible_tasks=incompatible,
                earliest_start=earliest_start,
                deadline=deadline,
                status=TaskStatus.PENDING,
                traffic_criticality=traffic_crit,
            )
            tasks.append(task)
            report.valid_rows += 1

        task_id_set = {t.task_id for t in tasks}
        precedence_graph: Dict[str, List[str]] = {t.task_id: [] for t in tasks}
        for t in tasks:
            for pred in t.precedence:
                if pred not in task_id_set:
                    report.warnings_count += 1
                    report.warnings.append({
                        "task_id": t.task_id,
                        "message": f"Predecessor task '{pred}' does not exist in the task backlog; dependency ignored."
                    })
                else:
                    precedence_graph[t.task_id].append(pred)

        visited: Dict[str, int] = {}
        def has_cycle(node: str) -> bool:
            visited[node] = 1
            for neighbor in precedence_graph.get(node, []):
                if visited.get(neighbor) == 1:
                    return True
                if visited.get(neighbor, 0) == 0 and has_cycle(neighbor):
                    return True
            visited[node] = 2
            return False

        cyclic_tasks = set()
        for t_id in precedence_graph:
            if visited.get(t_id, 0) == 0:
                if has_cycle(t_id):
                    cyclic_tasks.add(t_id)

        if cyclic_tasks:
            report.warnings_count += len(cyclic_tasks)
            for ct in cyclic_tasks:
                report.warnings.append({
                    "task_id": ct,
                    "message": f"Cyclic dependency detected involving task '{ct}'. Dependency relaxed to prevent solver deadlock."
                })
                for t in tasks:
                    if t.task_id == ct:
                        t.precedence = []

        return tasks, report

    def clean_and_parse_blocks(self, csv_content: str, default_base_time: Optional[datetime] = None) -> Tuple[List[BlockWindow], DataCleaningReport]:
        report = DataCleaningReport(entity_type="blocks")
        blocks: List[BlockWindow] = []
        base_t = to_ist(default_base_time) if default_base_time else ist_datetime(2026, 9, 1)

        reader = csv.DictReader(io.StringIO(csv_content))
        if not reader.fieldnames:
            report.rejected_rows.append({"row": 0, "reason": "Empty CSV or no header row found."})
            return [], report

        header_map = self._fuzzy_map_headers(reader.fieldnames, self.BLOCK_HEADER_ALIASES)
        seen_ids: Set[str] = set()

        for row_idx, raw_row in enumerate(reader, start=2):
            report.total_rows += 1
            row_data: Dict[str, Any] = {}
            for col_name, raw_val in raw_row.items():
                if col_name in header_map:
                    row_data[header_map[col_name]] = (raw_val or "").strip()

            block_id = row_data.get("block_id") or f"BLK-GEN-{row_idx:03d}"
            if block_id in seen_ids:
                report.rejected_count += 1
                report.rejected_rows.append({
                    "row": row_idx,
                    "block_id": block_id,
                    "reason": f"Duplicate block ID '{block_id}'."
                })
                continue
            seen_ids.add(block_id)

            corridor = row_data.get("corridor_id", "").strip().upper() or "CSTM-KYN"
            start_time = self.parse_datetime(row_data.get("start_time")) or base_t + timedelta(hours=row_idx * 2)
            end_time = self.parse_datetime(row_data.get("end_time"))
            if not end_time or end_time <= start_time:
                end_time = start_time + timedelta(hours=3, minutes=30)
                report.auto_corrected_count += 1
                report.corrections.append({
                    "row": row_idx,
                    "field": "end_time",
                    "original": row_data.get("end_time", ""),
                    "corrected": end_time.isoformat(),
                    "reason": "Invalid or missing end_time; adjusted to start_time + 3.5 hrs."
                })

            def parse_int(key: str, default: int, min_val: int) -> int:
                raw = row_data.get(key, "")
                cleaned = re.sub(r"[^\d]", "", str(raw))
                try:
                    val = int(cleaned) if cleaned else default
                except ValueError:
                    val = default
                return max(min_val, val)

            avail_cap = parse_int("available_capacity", 3, 1)
            crew_cap = parse_int("resource_capacity", 10, 1)

            raw_depts = self.parse_list(row_data.get("permitted_departments"))
            permitted: List[Department] = []
            for rd in raw_depts:
                dept = self.parse_department(rd)
                if dept not in permitted:
                    permitted.append(dept)
            if not permitted:
                permitted = [Department.ENGINEERING, Department.S_AND_T, Department.TRD]

            raw_density = (row_data.get("traffic_density") or "MEDIUM").strip().upper()
            density = TrafficDensity.HIGH if "HIGH" in raw_density else TrafficDensity.LOW if "LOW" in raw_density else TrafficDensity.MEDIUM

            safety = self.parse_list(row_data.get("safety_constraints"))
            if not safety:
                safety = ["TRAFFIC_BLOCK_GRANTED"]
                if Department.TRD in permitted:
                    safety.append("POWER_BLOCK_AVAILABLE")

            section_ids = [sec.upper() for sec in self.parse_list(row_data.get("section_ids"))]

            block_line = self.parse_line(row_data.get("line"))
            if block_line is False or block_line is None:
                if block_line is False:
                    report.warnings_count += 1
                    report.warnings.append({
                        "row": row_idx,
                        "block_id": block_id,
                        "message": f"Line '{row_data.get('line')}' is not UP, DN or BOTH; the block takes BOTH lines.",
                    })
                block_line = Line.BOTH

            block = BlockWindow(
                block_id=block_id,
                corridor_id=corridor,
                section_ids=section_ids,
                line=block_line,
                start_time=start_time,
                end_time=end_time,
                available_capacity=avail_cap,
                resource_capacity=crew_cap,
                safety_constraints=safety,
                permitted_departments=permitted,
                traffic_density=density,
            )
            blocks.append(block)
            report.valid_rows += 1

        return blocks, report

    def clean_and_parse_trains(self, csv_content: str, default_base_time: Optional[datetime] = None) -> Tuple[List[TrainMovement], DataCleaningReport]:
        report = DataCleaningReport(entity_type="trains")
        trains: List[TrainMovement] = []
        base_t = to_ist(default_base_time) if default_base_time else ist_datetime(2026, 9, 1)

        reader = csv.DictReader(io.StringIO(csv_content))
        if not reader.fieldnames:
            report.rejected_rows.append({"row": 0, "reason": "Empty CSV or no header row found."})
            return [], report

        header_map = self._fuzzy_map_headers(reader.fieldnames, self.TRAIN_HEADER_ALIASES)
        seen_ids: Set[str] = set()

        for row_idx, raw_row in enumerate(reader, start=2):
            report.total_rows += 1
            row_data: Dict[str, Any] = {}
            for col_name, raw_val in raw_row.items():
                if col_name in header_map:
                    row_data[header_map[col_name]] = (raw_val or "").strip()

            train_id = row_data.get("train_id") or f"TRN-GEN-{row_idx:03d}"
            if train_id in seen_ids:
                report.rejected_count += 1
                report.rejected_rows.append({
                    "row": row_idx,
                    "train_id": train_id,
                    "reason": f"Duplicate train identifier '{train_id}'."
                })
                continue
            seen_ids.add(train_id)

            corridor = row_data.get("corridor_id", "").strip().upper() or "CSTM-KYN"
            start_time = self.parse_datetime(row_data.get("start_time")) or base_t + timedelta(hours=row_idx)
            end_time = self.parse_datetime(row_data.get("end_time"))
            if not end_time or end_time <= start_time:
                end_time = start_time + timedelta(hours=1, minutes=15)

            raw_type = (row_data.get("train_type") or "").strip().upper()
            if "VANDE" in raw_type or "VB" in raw_type:
                train_type = TrainType.VANDE_BHARAT
            elif "RAJ" in raw_type:
                train_type = TrainType.RAJDHANI_EXPRESS
            elif "GOODS" in raw_type or "FREIGHT" in raw_type:
                train_type = TrainType.FREIGHT
            elif "SUB" in raw_type or "EMU" in raw_type or "LOCAL" in raw_type:
                train_type = TrainType.PASSENGER
            else:
                train_type = TrainType.MAIL_EXPRESS

            raw_prio = re.sub(r"[^\d]", "", str(row_data.get("operational_priority", "")))
            prio = int(raw_prio) if raw_prio else (1 if train_type in (TrainType.VANDE_BHARAT, TrainType.RAJDHANI_EXPRESS) else 3)
            prio = max(1, min(5, prio))

            raw_pen = re.sub(r"[^\d.]", "", str(row_data.get("disruption_penalty", "")))
            penalty = float(raw_pen) if raw_pen else (100.0 if prio == 1 else 30.0)

            raw_dir = (row_data.get("direction") or "UP").strip().upper()
            direction = Direction.DOWN if "DN" in raw_dir or "DOWN" in raw_dir else Direction.BOTH if "BOTH" in raw_dir else Direction.UP

            trn = TrainMovement(
                train_id=train_id,
                corridor_id=corridor,
                train_type=train_type,
                direction=direction,
                start_time=start_time,
                end_time=end_time,
                operational_priority=prio,
                disruption_penalty=penalty,
            )
            trains.append(trn)
            report.valid_rows += 1

        return trains, report

    def _rows(self, csv_content: str, aliases: Dict[str, List[str]], report: DataCleaningReport):
        """(row number, mapped row) for each data row; nothing if there is no header."""
        reader = csv.DictReader(io.StringIO(csv_content))
        if not reader.fieldnames:
            report.rejected_rows.append({"row": 0, "reason": "Empty CSV or no header row found."})
            return
        header_map = self._fuzzy_map_headers(reader.fieldnames, aliases)
        for row_idx, raw_row in enumerate(reader, start=2):
            report.total_rows += 1
            yield row_idx, {
                header_map[col]: (val or "").strip() for col, val in raw_row.items() if col in header_map
            }

    @staticmethod
    def _positive_int(raw: Any) -> Optional[int]:
        cleaned = re.sub(r"[^\d]", "", str(raw or ""))
        return int(cleaned) if cleaned else None

    def clean_and_parse_crew_pools(self, csv_content: str) -> Tuple[List[CrewPool], DataCleaningReport]:
        """Department crew pools (P28): one row per depot and department.

        Columns: Pool ID, Department, Depot, Corridors (;-separated), Gangs, Gang Size.
        A row without a positive gang count or gang size, or without corridors, is rejected;
        nothing is guessed for them, since a guess would change what can be planned.
        """
        report = DataCleaningReport(entity_type="crew_pools")
        pools: List[CrewPool] = []
        seen: Set[str] = set()
        for row_idx, row in self._rows(csv_content, self.CREW_POOL_HEADER_ALIASES, report):
            dept = self.parse_department(row.get("department"))
            depot = (row.get("depot") or "").strip().upper()
            pool_id = (row.get("pool_id") or "").strip().upper() or f"{dept.value.replace('&', 'N')}-{depot or row_idx}"
            corridors = [c.upper() for c in self.parse_list(row.get("corridor_ids"))]
            gangs, size = self._positive_int(row.get("gangs")), self._positive_int(row.get("gang_size"))
            problems = []
            if pool_id in seen:
                problems.append(f"Duplicate pool ID '{pool_id}'.")
            if not corridors:
                problems.append("No corridors: list the corridors the depot serves, separated by ';'.")
            if not gangs:
                problems.append("Gangs must be a whole number of at least 1.")
            if not size:
                problems.append("Gang size must be a whole number of at least 1.")
            if problems:
                report.rejected_count += 1
                report.rejected_rows.append({"row": row_idx, "pool_id": pool_id, "reason": " ".join(problems)})
                continue
            seen.add(pool_id)
            pools.append(CrewPool(
                pool_id=pool_id, department=dept, depot=depot or pool_id, corridor_ids=corridors,
                gangs=gangs, gang_size=size,
            ))
            report.valid_rows += 1
        return pools, report

    def clean_and_parse_machines(self, csv_content: str) -> Tuple[List[Machine], DataCleaningReport]:
        """Named machines (P28): Machine ID, Machine Type, Department, Home Corridor, Buffer (min).

        Machine IDs are what the tasks' Machines column refers to. A row without an ID or
        a home corridor is rejected; a missing buffer is taken as 0 and logged.
        """
        report = DataCleaningReport(entity_type="machines")
        machines: List[Machine] = []
        seen: Set[str] = set()
        for row_idx, row in self._rows(csv_content, self.MACHINE_HEADER_ALIASES, report):
            machine_id = (row.get("machine_id") or "").strip()
            home = (row.get("home_corridor_id") or "").strip().upper()
            problems = []
            if not machine_id:
                problems.append("Missing machine ID.")
            elif machine_id in seen:
                problems.append(f"Duplicate machine ID '{machine_id}'.")
            if not home:
                problems.append("Missing home corridor.")
            if problems:
                report.rejected_count += 1
                report.rejected_rows.append({"row": row_idx, "machine_id": machine_id, "reason": " ".join(problems)})
                continue
            buffer = self._positive_int(row.get("buffer_minutes"))
            if buffer is None:
                buffer = 0
                report.auto_corrected_count += 1
                report.corrections.append({
                    "row": row_idx, "field": "buffer_minutes", "original": row.get("buffer_minutes", ""),
                    "corrected": "0", "reason": "Missing travel/turnaround buffer; taken as 0 minutes.",
                })
            raw_dept = row.get("department")
            seen.add(machine_id)
            machines.append(Machine(
                machine_id=machine_id,
                machine_type=(row.get("machine_type") or "MACHINE").strip().upper().replace(" ", "_"),
                department=self.parse_department(raw_dept) if raw_dept else None,
                home_corridor_id=home,
                buffer_minutes=buffer,
            ))
            report.valid_rows += 1
        return machines, report

    @staticmethod
    def task_machine_errors(tasks: List[MaintenanceTask], resources: Optional[ResourcePools]) -> List[str]:
        """One message per task that names a machine that is not in the machine list.

        Every entry of a task's Machines column must be the ID of a machine in the
        uploaded (or current) machine list; an unknown name fails the upload.
        """
        if resources is None:
            return [
                f"Task '{t.task_id}' needs machine(s) {', '.join(repr(m) for m in t.resource_requirements)}, "
                "but no machine list is loaded; upload a machines CSV"
                for t in tasks if t.resource_requirements
            ]
        return unknown_machine_errors(tasks, resources)

    @staticmethod
    def get_sample_csv_template(entity_type: str) -> str:
        if entity_type == "tasks":
            return (
                "Task ID,Department,Asset ID,Asset Type,Corridor,Location,Track Section,Defect Type,Severity,Criticality,Safety Risk,Overdue Days,Duration (min),Crew,Earliest Start,Deadline,Precedence,Machines\n"
                "TASK-ENG-101,ENGINEERING,TRK-KP-M01,TURNOUT,KYN-PUN,KM 62/14 (Kalyan Yard),KYN-PUN:KM060-070,Turnout Switch Rail Wear,CRITICAL,92,85,5,180,8,2026-09-01 01:00,2026-09-03 23:59,,\n"
                "TASK-SNT-102,S&T,SIG-KP-A04,AXLE_COUNTER,KYN-PUN,KM 62/18 (Kalyan Outer),KYN-PUN:KM060-070,Digital Axle Counter Reset Drift,MAJOR,78,80,3,90,3,2026-09-01 01:00,2026-09-03 23:59,,\n"
                "TASK-TRD-103,TRD,OHE-KP-C12,CONTACT_WIRE,KYN-PUN,KM 63/02,KYN-PUN:KM060-070,OHE Cantilever Insulator Flashover,CRITICAL,95,90,7,150,6,2026-09-01 01:00,2026-09-02 12:00,,\n"
                "TASK-ENG-104,ENGINEERING,TRK-KP-M02,MAINLINE_TRACK,KYN-PUN,KM 71/08,KYN-PUN:KM070-080,Track Geometry Twist Defect,MAJOR,70,65,2,120,5,2026-09-01 01:00,2026-09-04 18:00,TASK-ENG-101,\n"
                "TASK-SNT-105,S&T,SIG-CK-P09,POINT_MACHINE,CSTM-KYN,KM 22/04 (Kurla Yard),CSTM-KYN:KM020-030,Point Machine Overhaul,MAJOR,72,60,1,110,4,2026-09-01 00:30,2026-09-03 18:00,,\n"
                "TASK-TRD-106,TRD,OHE-CK-T08,AUTO_TENSIONER,CSTM-KYN,KM 28/10 (Thane Section),CSTM-KYN:KM020-030,Auto Tensioning Device Check,MINOR,45,40,0,90,3,2026-09-01 01:00,2026-09-04 23:59,,\n"
                "TASK-ENG-107,ENGINEERING,TRK-CK-R15,RAIL_JOINT,CSTM-KYN,KM 34/06 (Diva Junction),CSTM-KYN:KM030-040,Fishplate Bolt Tightening & Inspection,ROUTINE,30,25,0,60,2,2026-09-01 02:00,2026-09-05 23:59,,\n"
            )
        elif entity_type == "blocks":
            return (
                "Block ID,Corridor,Track Sections,Start Time,End Time,Available Capacity,Resource Capacity,Safety Constraints,Permitted Departments,Traffic Density\n"
                "BLK-KP-NIGHT-01,KYN-PUN,,2026-09-01 01:30,2026-09-01 05:00,4,14,POWER_BLOCK_AVAILABLE;TRAFFIC_BLOCK_GRANTED,ENGINEERING;S&T;TRD,LOW\n"
                "BLK-KP-ENG-EARLY,KYN-PUN,KYN-PUN:KM060-070,2026-09-01 05:30,2026-09-01 07:30,2,6,TRAFFIC_BLOCK_GRANTED,ENGINEERING,MEDIUM\n"
                "BLK-KP-NIGHT-02,KYN-PUN,,2026-09-02 01:30,2026-09-02 05:00,4,14,POWER_BLOCK_AVAILABLE;TRAFFIC_BLOCK_GRANTED,ENGINEERING;S&T;TRD,LOW\n"
                "BLK-CK-NIGHT-01,CSTM-KYN,,2026-09-01 01:15,2026-09-01 04:15,3,10,POWER_BLOCK_AVAILABLE;TRAFFIC_BLOCK_GRANTED,ENGINEERING;S&T;TRD,LOW\n"
                "BLK-CK-NIGHT-02,CSTM-KYN,,2026-09-02 01:15,2026-09-02 04:15,3,10,POWER_BLOCK_AVAILABLE;TRAFFIC_BLOCK_GRANTED,ENGINEERING;S&T;TRD,LOW\n"
            )
        elif entity_type == "crew_pools":
            return (
                "Pool ID,Department,Depot,Corridors,Gangs,Gang Size\n"
                "ENG-TNA,ENGINEERING,THANE,CSTM-KYN,3,6\n"
                "ENG-KYN,ENGINEERING,KALYAN,KYN-PUN,3,6\n"
                "SNT-KYN,S&T,KALYAN,CSTM-KYN;KYN-PUN,4,3\n"
                "TRD-KYN,TRD,KALYAN,CSTM-KYN;KYN-PUN,3,3\n"
            )
        elif entity_type == "machines":
            return (
                "Machine ID,Machine Type,Department,Home Corridor,Buffer (min)\n"
                "TW-TNA-01,TOWER_WAGON,TRD,CSTM-KYN,30\n"
                "TW-KYN-01,TOWER_WAGON,TRD,KYN-PUN,30\n"
                "TAMP-KYN-01,TAMPING_MACHINE,ENGINEERING,KYN-PUN,60\n"
                "CRANE-KYN-01,BREAKDOWN_CRANE,ENGINEERING,KYN-PUN,60\n"
                "BCM-CSTM-01,BALLAST_CLEANING_MACHINE,ENGINEERING,CSTM-KYN,60\n"
                "UTV-CSTM-01,UTV,ENGINEERING,CSTM-KYN,30\n"
            )
        elif entity_type == "trains":
            return (
                "Train ID,Corridor,Train Type,Direction,Start Time,End Time,Operational Priority,Disruption Penalty\n"
                "12123-DECCAN-QUEEN,KYN-PUN,EXPRESS,UP,2026-09-01 07:15,2026-09-01 08:30,2,45.0\n"
                "22221-VANDE-BHARAT,KYN-PUN,VANDE_BHARAT,DOWN,2026-09-01 11:30,2026-09-01 12:45,1,120.0\n"
                "BOXN-COAL-FREIGHT,KYN-PUN,GOODS,UP,2026-09-01 02:00,2026-09-01 04:30,4,20.0\n"
                "12051-JAN-SHATABDI,CSTM-KYN,EXPRESS,DOWN,2026-09-01 05:45,2026-09-01 06:40,2,50.0\n"
                "SUB-EMU-KYN-01,CSTM-KYN,SUBURBAN_EMU,UP,2026-09-01 04:30,2026-09-01 05:30,3,35.0\n"
            )
        return ""
