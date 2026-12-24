"""
Durg-Nagpur planning week: real maintenance windows, made-up jobs.

The windows are the "corridor blocks" that the Nagpur Division working time table 2022-23
(South East Central Railway) prints for each station-to-station section and direction,
nearly all of them three hours. They are read from
`data/corridor_windows/DURG-NGP-2022-23.csv`, a hand transcription of a third-party copy,
and repeated on every day of the week.

No public defect data exists for the line, so the pending work of the three departments is
invented here, from one fixed seed. The assumptions are listed in `ASSUMPTIONS`, which the
Joint Weekly Plan page shows next to the plan.

Nobody has asked for a block in this dataset. Each `BlockWindow` is only time in which the
timetable allows one; the planner decides which windows to use, for how long and for whom.

Modelling:
- Every section is a corridor of its own (`corridor_id == section_id`), because blocks in
  two sections are independent. Depots serve a run of consecutive sections.
- Trains towards Nagpur run on the DN line and trains towards Durg on the UP line (railway
  convention: UP is towards the zone's headquarters, here Bilaspur). The table itself only
  gives the direction of travel.
- Where the windows of the two lines overlap for at least `MIN_WINDOW_MINUTES`, that time is
  also a window with both lines closed.
"""

import csv
import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

from app.core.clock import ist_datetime
from app.data.generator import (
    _TASK_TYPES,
    SYNTHETIC_GANGS,
    SYNTHETIC_MACHINE_FOR_DEFECT,
    SYNTHETIC_MACHINES,
    max_overdue_days,
)
from app.domain.enums import Department, Line, Severity
from app.domain.models import BlockWindow, CrewPool, Machine, MaintenanceTask, ResourcePools
from app.optimization.traffic_gaps import ceil_to_grid, floor_to_grid

DATASET_ID = "durg_nagpur"
WINDOWS_CSV = (
    Path(__file__).resolve().parents[3] / "data" / "corridor_windows" / "DURG-NGP-2022-23.csv"
)
SOURCE = "South East Central Railway, Nagpur Division Working Time Table 2022-23, pages 13-14"
SOURCE_URL = "https://www.scribd.com/document/609406296/Nagpur-div-WTT-2022"

WEEK_START = ist_datetime(2026, 12, 28)  # a Monday
WEEK_DAYS = 7
JOB_COUNT = 90
JOB_SEED = 2026
SLOT_MINUTES = 15
MIN_WINDOW_MINUTES = 60
MAX_JOBS_PER_BLOCK = 4
MAX_CREW_PER_BLOCK = 12

STATIONS: Dict[str, str] = {
    "DURG": "Durg", "RSM": "Rasmara", "MUP": "Muripar", "PMS": "Parmalkasa", "RJN": "Rajnandgaon",
    "BAKL": "Bakal", "MUA": "Musra", "JTR": "Jatkanhar", "DGG": "Dongargarh", "PJB": "Paniajob",
    "BTL": "Bortalao", "DKS": "Darekasa", "SKS": "Salekasa", "AGN": "Amgaon", "GDM": "Gudma",
    "G": "Gondia", "GJ": "Gangajhari", "KWN": "Kachewani", "TRO": "Tirora", "MNU": "Mundikota",
    "TMR": "Tumsar Road", "KOKA": "Koka", "BRD": "Bhandara Road", "KHAT": "Khat", "RRL": "Rewral",
    "TAR": "Tarsa", "CHCR": "Chacher", "SAL": "Salwa", "KNHN": "Kanhan", "KP": "Kamptee",
    "KAV": "Kalamna", "NGP": "Nagpur",
}

# (depot, first section it serves); each serves up to the next depot's first section.
DEPOTS: Tuple[Tuple[str, str], ...] = (
    ("RJN", "DURG-RSM"), ("G", "DGG-PJB"), ("TMR", "G-GJ"), ("NGP", "BRD-KHAT"),
)

# Work that usually sits on a crossover between the two lines in this dataset, and how often.
BOTH_LINES_DEFECTS = ("POINT_CROSSING_TAMPING", "POINT_OVERHAUL")
BOTH_LINES_SHARE = 0.35

ASSUMPTIONS: Tuple[str, ...] = (
    f"All {JOB_COUNT} jobs are made up. No public defect data exists for this line.",
    "The windows come from the 2022-23 timetable, read from a third-party copy. Check them against a current one.",
    "The same windows apply every day of the week. Trains and goods traffic inside a window are not modelled yet.",
    "Traction power can be switched off on one line at a time, so overhead-wire jobs close one line.",
    "Gang numbers, machines and the four depots (Rajnandgaon, Gondia, Tumsar Road, Nagpur) are made up.",
    f"One block holds at most {MAX_JOBS_PER_BLOCK} jobs and {MAX_CREW_PER_BLOCK} staff working at a time.",
    f"Blocks start and end on quarter hours and last at least {MIN_WINDOW_MINUTES} minutes. "
    "Time to set up and hand back the line is not added.",
)


class CorridorWindow(NamedTuple):
    """One line of the timetable's table: the daily window of a section in one direction."""
    line: Line
    start: str
    end: str
    minutes: int


@dataclass(frozen=True)
class CorridorSection:
    """A station-to-station section, named from the Durg end, with its daily window per line."""
    section_id: str
    from_code: str
    to_code: str
    windows: Tuple[CorridorWindow, ...]

    @property
    def name(self) -> str:
        return f"{STATIONS[self.from_code]} – {STATIONS[self.to_code]}"

    def window(self, line: Line) -> CorridorWindow:
        return next(w for w in self.windows if w.line == line)


def _at(day: datetime, hhmm: str) -> datetime:
    hours, minutes = hhmm.split(":")
    return day + timedelta(hours=int(hours), minutes=int(minutes))


@lru_cache(maxsize=1)
def load_sections() -> Tuple[CorridorSection, ...]:
    """The line's sections in order from Durg, checked for completeness."""
    with open(WINDOWS_CSV, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(line for line in f if not line.startswith("#")))
    windows: Dict[Tuple[str, str], Dict[Line, CorridorWindow]] = {}
    for row in rows:
        a, b = row["section"].split("-")
        towards_nagpur = row["direction_of_travel"] == "Durg to Nagpur"
        key, line = ((a, b), Line.DN) if towards_nagpur else ((b, a), Line.UP)
        start, end = _at(WEEK_START, row["start"]), _at(WEEK_START, row["end"])
        length = int((end - start).total_seconds() // 60) % (24 * 60)
        if length != int(row["minutes"]):
            raise ValueError(f"{row['section']}: {row['start']}-{row['end']} is {length} min, not {row['minutes']}")
        windows.setdefault(key, {})[line] = CorridorWindow(line, row["start"], row["end"], length)
    codes = list(STATIONS)
    expected = list(zip(codes, codes[1:]))
    if list(windows) != expected or any(set(w) != {Line.UP, Line.DN} for w in windows.values()):
        raise ValueError(f"{WINDOWS_CSV.name} must hold one window per line for each section from Durg to Nagpur")
    return tuple(
        CorridorSection(f"{a}-{b}", a, b, (windows[a, b][Line.DN], windows[a, b][Line.UP])) for a, b in expected
    )


def _occurrences(window: CorridorWindow) -> List[Tuple[datetime, datetime]]:
    """The window on every day whose occurrence can touch the planning week."""
    out = []
    for day in range(-1, WEEK_DAYS):
        start = _at(WEEK_START + timedelta(days=day), window.start)
        out.append((start, start + timedelta(minutes=window.minutes)))
    return out


def _usable(start: datetime, end: datetime) -> Optional[Tuple[datetime, datetime]]:
    """The period on whole quarter hours, or None if it is too short or leaves the week."""
    start, end = ceil_to_grid(start, SLOT_MINUTES), floor_to_grid(end, SLOT_MINUTES)
    in_week = WEEK_START <= start and end <= WEEK_START + timedelta(days=WEEK_DAYS)
    return (start, end) if in_week and end - start >= timedelta(minutes=MIN_WINDOW_MINUTES) else None


def section_periods(section: CorridorSection, line: Line) -> List[Tuple[datetime, datetime]]:
    """Periods of the week in which `line` (or, for BOTH, both lines at once) may be closed."""
    if line != Line.BOTH:
        periods = _occurrences(section.window(line))
    else:
        periods = [
            (max(up[0], dn[0]), min(up[1], dn[1]))
            for up in _occurrences(section.window(Line.UP))
            for dn in _occurrences(section.window(Line.DN))
        ]
    return [p for p in (_usable(*period) for period in periods) if p is not None]


def week_blocks() -> List[BlockWindow]:
    """Every period of the week in which the timetable allows a block.

    An evening window that runs past Sunday midnight belongs to the next week's plan.
    """
    blocks = [
        BlockWindow(
            block_id=f"BLK-{section.section_id}-{start:%m%d}-{line.value}",
            corridor_id=section.section_id,
            section_ids=[section.section_id],
            line=line,
            start_time=start,
            end_time=end,
            available_capacity=MAX_JOBS_PER_BLOCK,
            resource_capacity=MAX_CREW_PER_BLOCK,
            safety_constraints=["POWER_BLOCK_AVAILABLE"],
        )
        for section in load_sections()
        for line in (Line.DN, Line.UP, Line.BOTH)
        for start, end in section_periods(section, line)
    ]
    return sorted(blocks, key=lambda b: (b.start_time, b.block_id))


def _depot_of() -> Dict[str, str]:
    """section_id -> code of the depot that serves it."""
    starts = {first: depot for depot, first in DEPOTS}
    out, depot = {}, ""
    for section in load_sections():
        depot = starts.get(section.section_id, depot)
        out[section.section_id] = depot
    return out


def corridor_resources() -> ResourcePools:
    """Gangs of each department and one machine of each kind per depot (synthetic sizes)."""
    served: Dict[str, List[str]] = {}
    for section_id, depot in _depot_of().items():
        served.setdefault(depot, []).append(section_id)
    codes = {Department.ENGINEERING: "ENG", Department.S_AND_T: "SNT", Department.TRD: "TRD"}
    return ResourcePools(
        crew_pools=[
            CrewPool(
                pool_id=f"{codes[dept]}-{depot}", department=dept, depot=STATIONS[depot],
                corridor_ids=sections, gangs=gangs, gang_size=size,
            )
            for depot, sections in served.items()
            for dept, (gangs, size) in SYNTHETIC_GANGS.items()
        ],
        machines=[
            Machine(
                machine_id=f"{prefix}-{depot}", machine_type=kind, department=dept,
                home_corridor_id=sections[0], buffer_minutes=buffer,
            )
            for depot, sections in served.items()
            for kind, (prefix, dept, buffer) in SYNTHETIC_MACHINES.items()
        ],
    )


# Severity -> (range of days from the week's start to the deadline, range of criticality and safety risk)
_SEVERITY_RULES: Dict[Severity, Tuple[Tuple[int, int], Tuple[int, int]]] = {
    Severity.CRITICAL: ((2, 4), (80, 99)),
    Severity.MAJOR: ((3, 7), (55, 88)),
    Severity.MINOR: ((5, 7), (30, 70)),
    Severity.ROUTINE: ((7, 7), (10, 45)),
}


def pending_jobs(seed: int = JOB_SEED, count: int = JOB_COUNT) -> List[MaintenanceTask]:
    """Made-up pending work of the three departments on the real sections."""
    rng = random.Random(f"{DATASET_ID}-{seed}")
    sections = load_sections()
    depot_of = _depot_of()
    # Some sections are in worse condition than others.
    weights = [rng.paretovariate(1.5) for _ in sections]
    prefixes = {Department.ENGINEERING: "ENG", Department.S_AND_T: "SNT", Department.TRD: "TRD"}
    numbers = dict.fromkeys(prefixes, 0)
    jobs = []
    for _ in range(count):
        section = rng.choices(sections, weights)[0]
        dept = rng.choices(list(prefixes), (5, 3, 3))[0]
        asset, defect, minutes, crew = rng.choice(_TASK_TYPES[dept])
        severity = rng.choices(list(_SEVERITY_RULES), (12, 30, 33, 25))[0]
        if defect == "RAIL_FRACTURE_REPAIR":
            severity = Severity.CRITICAL  # a broken rail cannot wait
        (first_due, last_due), risk = _SEVERITY_RULES[severity]
        due = rng.randint(first_due, last_due)
        ready = rng.choice((0, 0, 0, 1, 2)) if due > 4 else 0
        # Dates change at noon, so that a night window belongs to one day.
        deadline = WEEK_START + (timedelta(days=due) if due == WEEK_DAYS else timedelta(days=due, hours=-12))
        earliest_start = WEEK_START + (timedelta(days=ready, hours=-12) if ready else timedelta())
        on_crossover = defect in BOTH_LINES_DEFECTS and rng.random() < BOTH_LINES_SHARE
        line = Line.BOTH if on_crossover else rng.choice((Line.UP, Line.DN))
        machine = SYNTHETIC_MACHINE_FOR_DEFECT.get(defect)
        numbers[dept] += 1
        jobs.append(MaintenanceTask(
            task_id=f"{prefixes[dept]}-{numbers[dept]:03d}",
            department=dept,
            asset_id=f"{asset}-{section.section_id}-{numbers[dept]:03d}",
            asset_type=asset,
            corridor_id=section.section_id,
            section_id=section.section_id,
            location=f"Between {section.name.replace(' – ', ' and ')}",
            line=line,
            defect_type=defect,
            severity=severity,
            criticality=rng.randint(*risk),
            safety_risk=rng.randint(*risk),
            overdue_days=rng.randint(0, max_overdue_days(severity, deadline, WEEK_START)) if rng.random() < 0.5 else 0,
            estimated_duration_min=minutes // SLOT_MINUTES * SLOT_MINUTES + rng.choice((0, 0, SLOT_MINUTES)),
            crew_required=crew,
            resource_requirements=[f"{SYNTHETIC_MACHINES[machine][0]}-{depot_of[section.section_id]}"] if machine else [],
            earliest_start=earliest_start,
            deadline=deadline,
            traffic_criticality=rng.randint(40, 95),
        ))
    return jobs


def get_durg_nagpur_data(seed: int = JOB_SEED) -> Tuple[List[MaintenanceTask], List[BlockWindow], ResourcePools]:
    """(pending jobs, windows the timetable allows, gangs and machines) for the planning week."""
    return pending_jobs(seed), week_blocks(), corridor_resources()
