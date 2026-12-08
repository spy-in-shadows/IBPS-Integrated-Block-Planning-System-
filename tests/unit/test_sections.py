"""
P29: the real section timetable (data/sections/KYN-KJT.json) loads and validates, its
paths become TrainMovements on the line of their direction, power blocks take BOTH lines
where the section's OHE is common, and the demo fixture and the tight generator use
per-line blocks. The planning data around the timetable is synthetic.
"""

import copy
import json
from collections import Counter
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from app.core.clock import IST, ist_datetime
from app.data.gap_windows import timetable_gap_windows
from app.data.generator import FIXTURE_OHE_COMMON, generate_tight_scenario, get_demo_fixture_data
from app.data.sections import (
    MIN_TRAINS_PER_DIRECTION,
    SECTIONS_DIR,
    RailSection,
    load_section,
    power_block_line,
    power_block_line_errors,
)
from app.domain.enums import Department, Direction, Line
from app.domain.lines import block_covers

RAW = json.loads((SECTIONS_DIR / "KYN-KJT.json").read_text(encoding="utf-8"))


def test_section_file_loads_and_validates():
    section = load_section("KYN-KJT")
    assert section.corridor_id == "KYN-PUN"
    assert (section.from_station.code, section.to_station.code) == ("KYN", "KJT")
    assert section.ohe_common is True and "Assumption" in section.ohe_common_note
    assert section.source.retrieved == "2026-12-06" and section.source.urls
    assert section.approximations
    # Enough trains to show real gaps.
    for direction in ("UP", "DN"):
        assert section.trains_per_day(direction) >= MIN_TRAINS_PER_DIRECTION
    # Interpolated paths are marked; published paths have times at both ends.
    for t in section.trains:
        if t.timing == "published":
            assert set(t.published_times) == {"KYN", "KJT"}
            assert (t.published_times["KYN"], t.published_times["KJT"]) == (t.kyn_time, t.kjt_time)


def _invalid(mutate) -> None:
    data = copy.deepcopy(RAW)
    mutate(data)
    with pytest.raises(ValidationError):
        RailSection.model_validate(data)


def test_section_file_rejects_bad_data():
    _invalid(lambda d: d.update(trains=[t for t in d["trains"] if t["direction"] == "UP"]))  # too few DN
    _invalid(lambda d: d["trains"].append(dict(d["trains"][0])))  # duplicate train number
    _invalid(lambda d: d["trains"][0].update(source="https://example.org/elsewhere"))  # unknown source
    _invalid(lambda d: d["trains"][0].update(service="FREIGHT"))  # no priority class
    _invalid(lambda d: d["trains"][0].update(kyn_time="25:00"))  # not HH:MM
    _invalid(lambda d: d.update(lines=["UP"]))  # a double-line section
    _invalid(lambda d: d["to_station"].update(km=0.0))  # stations out of order
    _invalid(lambda d: d.update(approximations=[]))  # approximations must be stated
    published = next(i for i, t in enumerate(RAW["trains"]) if t["timing"] == "published")
    _invalid(lambda d: d["trains"][published].update(published_times={"KYN": "01:00"}))


def test_train_movements_run_on_the_line_of_their_direction():
    section = load_section("KYN-KJT")
    start = datetime(2026, 9, 1, tzinfo=IST)
    trains = section.train_movements(start, 2)
    assert len(trains) == 2 * len(section.trains)
    assert Counter(t.direction for t in trains) == {
        Direction.UP: 2 * section.trains_per_day("UP"), Direction.DOWN: 2 * section.trains_per_day("DN"),
    }
    by_id = {t.train_id: t for t in trains}
    for path in section.trains:
        movement = by_id[f"{path.train_no}-D1"]
        enter = path.kyn_time if path.direction == "DN" else path.kjt_time
        assert movement.start_time.strftime("%H:%M") == enter
        assert timedelta(0) < movement.end_time - movement.start_time < timedelta(hours=3)
        cls = section.priority_classes[path.service]
        assert (movement.operational_priority, movement.disruption_penalty) == (
            cls.operational_priority, cls.disruption_penalty,
        )
    # A path past midnight ends on the next day.
    late = next(p for p in section.trains if p.direction == "DN" and p.kjt_time < p.kyn_time)
    movement = by_id[f"{late.train_no}-D1"]
    assert movement.end_time.date() == (start + timedelta(days=1)).date()


def test_power_blocks_take_both_lines_where_the_ohe_is_common():
    assert power_block_line(Department.TRD, Line.UP, ohe_common=True) == Line.BOTH
    assert power_block_line(Department.TRD, Line.UP, ohe_common=False) == Line.UP
    assert power_block_line(Department.ENGINEERING, Line.DN, ohe_common=True) == Line.DN
    tasks, *_ = get_demo_fixture_data()
    ohe = {"KYN-PUN": load_section("KYN-KJT").ohe_common, **FIXTURE_OHE_COMMON}
    assert power_block_line_errors(tasks, ohe) == []
    trd = next(t for t in tasks if t.department == Department.TRD and t.corridor_id == "KYN-PUN")
    errors = power_block_line_errors([trd.model_copy(update={"line": Line.UP})], ohe)
    assert len(errors) == 1 and trd.task_id in errors[0] and "BOTH" in errors[0]


def test_demo_fixture_uses_per_line_blocks_and_the_real_timetable():
    tasks, blocks, trains, _, emergency = get_demo_fixture_data()
    section = load_section("KYN-KJT")
    # CSTM-KYN: an UP-line and a DN-line night block every night.
    lines = Counter((b.corridor_id, b.line) for b in blocks if "NIGHT" in b.block_id)
    assert lines == {("CSTM-KYN", Line.UP): 7, ("CSTM-KYN", Line.DN): 7}
    # KYN-PUN (P30): exactly the timetable-gap windows, nothing hand-made. The KYN-KJT
    # timetable never has both lines clear for an hour, so there is no BOTH window.
    gaps = timetable_gap_windows(section, ist_datetime(2026, 9, 1), 7)
    kp = sorted((b.line, b.start_time, b.end_time) for b in blocks if b.corridor_id == "KYN-PUN")
    assert kp == sorted((line, s, e) for line, ws in gaps.items() for s, e in ws)
    assert not gaps.get(Line.BOTH) and {line for line, *_ in kp} == {Line.UP, Line.DN}
    kp_trains = [t for t in trains if t.corridor_id == "KYN-PUN"]
    assert len(kp_trains) == 7 * len(section.trains)
    # Every task has a line, and a block on its corridor takes it, except KYN-PUN's power-block
    # work (BOTH lines, common OHE), which no window can take this week.
    uncovered = set()
    for task in tasks + [emergency]:
        assert task.line is not None
        if not any(b.corridor_id == task.corridor_id and block_covers(b.line, task.line) for b in blocks):
            uncovered.add(task.task_id)
            assert (task.corridor_id, task.line, task.department) == ("KYN-PUN", Line.BOTH, Department.TRD)
    assert uncovered == {t.task_id for t in tasks if t.corridor_id == "KYN-PUN" and t.department == Department.TRD}


@pytest.mark.parametrize("seed", [1, 7, 1234])
def test_tight_generator_uses_per_line_blocks_and_task_lines(seed):
    tasks, blocks, _, _ = generate_tight_scenario(seed)
    assert {b.line for b in blocks} == {Line.UP, Line.DN, Line.BOTH}
    assert all(t.line is not None for t in tasks)
    # TRD work on a BOTH line only where a power block needs it; no TRD task is left
    # without a covering block.
    for task in tasks:
        assert any(b.corridor_id == task.corridor_id and block_covers(b.line, task.line) for b in blocks)
    # Tasks of one work site share a line group, so they can share a possession.
    by_section = {}
    for task in tasks:
        by_section.setdefault((task.corridor_id, task.section_id), set()).add(task.line)
    for lines in by_section.values():
        assert not {Line.UP, Line.DN} <= lines
    # Deterministic.
    again, *_ = generate_tight_scenario(seed)
    assert [t.line for t in again] == [t.line for t in tasks]
