"""
Track location helpers: sections along a corridor.

A section is a fixed 10 km stretch of a corridor, identified by a string such as
``"KYN-PUN:KM100-110"``. Clubbing (several departments sharing one block) only
counts work in the same section, because work 50 km apart does not share a
possession, a work site or a protection setup even when it falls in the same
block window. Since P29 the work must also be on compatible lines (app.domain.lines):
UP-line and DN-line work in one section are not clubbed.

Sections are ``SECTION_LENGTH_KM`` long and start at KM 0, so KM 102 and KM 104
share a section while KM 55 and KM 60 do not. Because a section is shorter than
``SECTION_LENGTH_KM``, two tasks in the same section are always less than
``SECTION_LENGTH_KM`` apart: work 50 km apart is never clubbed, wherever it sits.
The cost is that work a few km apart across a section boundary (KM 59 and KM 61)
is not clubbed either; a planner who knows two such sites share a possession can
give both tasks the same ``section_id`` explicitly.
"""

import re
from typing import Iterable, Optional

SECTION_LENGTH_KM = 10

# "KM 104/2", "km104", "KM 62/14 (Kalyan Yard)", "KM 104/2-104/6" -> 104
_KM_PATTERN = re.compile(r"\bKM\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


def parse_km(location: Optional[str]) -> Optional[float]:
    """First kilometre post in a location string ("KM 104/2" -> 104.0); None if absent."""
    if not location:
        return None
    match = _KM_PATTERN.search(location)
    return float(match.group(1)) if match else None


def section_for_km(corridor_id: str, km: float, length_km: int = SECTION_LENGTH_KM) -> str:
    """Section id of the stretch of `corridor_id` that contains kilometre `km`."""
    lo = int(max(0.0, km) // length_km) * length_km
    return f"{corridor_id}:KM{lo:03d}-{lo + length_km:03d}"


def section_from_location(corridor_id: str, location: Optional[str]) -> Optional[str]:
    """Section id derived from a "KM x/y" location string, or None if it has no KM post."""
    km = parse_km(location)
    return section_for_km(corridor_id, km) if km is not None else None


def clubbing_key(section_id: Optional[str]) -> str:
    """Group key used to decide which tasks in one block are at the same place.

    Tasks without a section (old data whose location has no KM post) share one
    group per block, which keeps the earlier block-level clubbing for them.
    """
    return section_id or ""


def is_clubbed(dept_and_sections: Iterable[tuple]) -> bool:
    """True if two or more departments work in the same section on compatible lines.

    `dept_and_sections` holds (department, section_id) or (department, section_id, line)
    tuples for the tasks in one block. Work on the UP line and work on the DN line of the
    same section cannot share a possession, so they do not count as clubbed together; a
    task on BOTH lines or with no line is compatible with either (app.domain.lines).
    """
    from app.domain.lines import line_groups

    by_section: dict = {}
    for item in dept_and_sections:
        dept, section_id = item[0], item[1]
        line = item[2] if len(item) > 2 else None
        by_section.setdefault(clubbing_key(section_id), []).append((dept, line))
    return any(
        len(set(group)) >= 2
        for items in by_section.values()
        for group in line_groups(items)
    )
