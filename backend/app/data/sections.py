"""
Real railway sections with a public train timetable (P29).

`data/sections/<section>.json` holds one block section of a real corridor: its end
stations, lines, whether its OHE is common to both lines, and its daily train paths built
by hand from publicly published timings (see the file's `source` and `approximations`,
and tools/sections/build_kyn_kjt.py). This module validates such a file and turns its
daily paths into TrainMovement objects for a planning week.

A train occupies the section from its time at the entry station to its time at the exit
station (KYN then KJT for DN trains, KJT then KYN for UP trains), on the line of its
direction. A path past midnight (e.g. 23:58 -> 00:49) ends on the next day.
"""

import json
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.domain.enums import Department, Direction, Line, TrainType
from app.domain.models import MaintenanceTask, TrainMovement

SECTIONS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "data" / "sections"
MIN_TRAINS_PER_DIRECTION = 50


def _check_hhmm(value: str) -> str:
    hours, _, minutes = value.partition(":")
    if len(value) != 5 or not (hours.isdigit() and minutes.isdigit()) or int(hours) > 23 or int(minutes) > 59:
        raise ValueError(f"time {value!r} is not HH:MM")
    return value


class SectionStation(BaseModel):
    code: str
    name: str
    km: float = Field(..., ge=0, description="Approximate chainage in km")


class SectionSource(BaseModel):
    publisher: str
    urls: List[str] = Field(..., min_length=1)
    retrieved: str = Field(..., description="Date the timings were read (YYYY-MM-DD)")
    as_of: str
    method: str


class PriorityClass(BaseModel):
    train_type: TrainType
    operational_priority: int = Field(..., ge=1, le=5)
    disruption_penalty: float = Field(..., ge=0)


class SectionTrain(BaseModel):
    """One daily train path over the section."""
    train_no: str
    name: str
    direction: Literal["UP", "DN"]
    service: str
    kyn_time: str
    kjt_time: str
    timing: Literal["published", "interpolated"]
    published_times: Dict[str, str]
    source: str
    days: Literal["daily", "assumed_daily"]
    shares_path_with: List[str] = Field(default_factory=list)

    _hhmm = field_validator("kyn_time", "kjt_time")(classmethod(lambda cls, v: _check_hhmm(v)))


class RailSection(BaseModel):
    section_id: str
    name: str
    corridor_id: str = Field(..., description="Corridor of the planning data the section belongs to")
    from_station: SectionStation
    to_station: SectionStation
    lines: List[Literal["UP", "DN"]]
    up_means: str
    ohe_common: bool = Field(
        ..., description="True if the OHE of the UP and DN lines is common, so a power block needs both lines (BOTH)"
    )
    ohe_common_note: str
    source: SectionSource
    approximations: List[str] = Field(..., min_length=1)
    priority_classes: Dict[str, PriorityClass]
    trains: List[SectionTrain]
    excluded: List[Dict[str, str]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> "RailSection":
        if self.to_station.km <= self.from_station.km:
            raise ValueError("to_station must lie further from the origin than from_station")
        if sorted(self.lines) != ["DN", "UP"]:
            raise ValueError("a double-line section has exactly the lines UP and DN")
        numbers = [t.train_no for t in self.trains]
        if len(set(numbers)) != len(numbers):
            raise ValueError("train numbers must be unique (merged listings go in shares_path_with)")
        for t in self.trains:
            if t.service not in self.priority_classes:
                raise ValueError(f"train {t.train_no}: service {t.service!r} has no priority class")
            if t.source not in self.source.urls:
                raise ValueError(f"train {t.train_no}: source {t.source!r} is not one of the section's sources")
            if t.timing == "published":
                stops = {self.from_station.code, self.to_station.code}
                if set(t.published_times) != stops:
                    raise ValueError(f"train {t.train_no}: a published path has times at exactly {sorted(stops)}")
        for direction in ("UP", "DN"):
            count = sum(1 for t in self.trains if t.direction == direction)
            if count < MIN_TRAINS_PER_DIRECTION:
                raise ValueError(
                    f"{direction}: {count} train paths a day; at least {MIN_TRAINS_PER_DIRECTION} are needed"
                )
        return self

    def trains_per_day(self, direction: str) -> int:
        return sum(1 for t in self.trains if t.direction == direction)

    def train_movements(self, start_day: datetime, days: int, corridor_id: Optional[str] = None) -> List[TrainMovement]:
        """The section's daily paths on each of `days` days from `start_day` (midnight, IST).

        Each path occupies the section from the entry station to the exit station, on the
        line of its direction; train ids are '<train_no>-D<day>' (day 1 = start_day).
        """
        corridor = corridor_id or self.corridor_id
        out: List[TrainMovement] = []
        for day in range(days):
            midnight = start_day + timedelta(days=day)
            for t in self.trains:
                enter, leave = (t.kyn_time, t.kjt_time) if t.direction == "DN" else (t.kjt_time, t.kyn_time)
                start = midnight + _minutes(enter)
                end = midnight + _minutes(leave)
                if end <= start:
                    end += timedelta(days=1)
                cls = self.priority_classes[t.service]
                out.append(TrainMovement(
                    train_id=f"{t.train_no}-D{day + 1}",
                    corridor_id=corridor,
                    train_type=cls.train_type,
                    direction=Direction.UP if t.direction == "UP" else Direction.DOWN,
                    start_time=start,
                    end_time=end,
                    operational_priority=cls.operational_priority,
                    disruption_penalty=cls.disruption_penalty,
                ))
        return out


def _minutes(hhmm: str) -> timedelta:
    hours, minutes = hhmm.split(":")
    return timedelta(hours=int(hours), minutes=int(minutes))


@lru_cache(maxsize=None)
def load_section(section_id: str) -> RailSection:
    """Load and validate data/sections/<section_id>.json (cached)."""
    path = SECTIONS_DIR / f"{section_id}.json"
    with open(path, "r", encoding="utf-8") as f:
        return RailSection.model_validate(json.load(f))


def power_block_line(department: Department, work_line: Line, ohe_common: bool) -> Line:
    """Line a task's block must take: a TRD (OHE) power block needs BOTH lines where the
    section's OHE is common to both; any other work keeps its own line."""
    if department == Department.TRD and ohe_common:
        return Line.BOTH
    return work_line


def power_block_line_errors(tasks: List[MaintenanceTask], ohe_common_by_corridor: Dict[str, bool]) -> List[str]:
    """One message per TRD task on a corridor with common OHE whose line is not BOTH."""
    return [
        f"Task '{t.task_id}': TRD power block on {t.corridor_id}, whose OHE is common to both lines, "
        f"must take line BOTH (has {t.line.value if t.line else 'none'})"
        for t in tasks
        if t.department == Department.TRD and ohe_common_by_corridor.get(t.corridor_id) and t.line != Line.BOTH
    ]
