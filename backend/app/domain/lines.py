"""
Lines of a double-line corridor and which trains, tasks and blocks share them (P29).

A block is granted on one line (UP or DN) or on both (BOTH, a full traffic block). On
Central Railway UP is towards Mumbai and DN away from it.

- A train runs on the line of its direction (UP -> UP, DOWN -> DN). A train whose
  direction is BIDIRECTIONAL (single-line working, or unknown) is taken to use both
  lines. A train conflicts only with blocks on its line or on BOTH; a block on BOTH
  conflicts with every train of the corridor (what a corridor-level block always did).
- A task names the line its work is on: UP, DN, or BOTH (work that needs both lines
  blocked, e.g. a crossover or, where the section's OHE is common, a power block). A
  task with no line (None, older data) can use any block. A block covers a task when
  the block is on BOTH or on the task's line; a BOTH task needs a BOTH block.
- Possession is weighted by the share of the corridor it takes (`line_share`): a
  single-line block takes half of a double-line corridor.
- Two pieces of work can share one possession only if their lines are compatible: the
  same line, or one of them on BOTH (or unknown). Work on the UP line and work on the
  DN line in the same section do not share a possession; clubbing does not count them.
"""

from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple, TypeVar

from app.domain.enums import Direction, Line

T = TypeVar("T")


def train_line(direction: Direction) -> Optional[Line]:
    """The line a train runs on; None = both lines (BIDIRECTIONAL)."""
    if direction == Direction.UP:
        return Line.UP
    if direction == Direction.DOWN:
        return Line.DN
    return None


def line_conflicts(train_direction: Direction, block_line: Line) -> bool:
    """True if a train running in `train_direction` uses a line that a block on `block_line` takes."""
    line = train_line(train_direction)
    return block_line == Line.BOTH or line is None or line == block_line


def train_hits_block(train, block) -> bool:
    """True if `train` runs on the block's corridor and on a line the block takes (time not checked)."""
    return train.corridor_id == block.corridor_id and line_conflicts(train.direction, block.line)


def block_covers(block_line: Line, task_line: Optional[Line]) -> bool:
    """True if a block on `block_line` takes the line the task's work needs."""
    if task_line is None or block_line == Line.BOTH:
        return True
    return task_line == block_line


def lines_compatible(a: Optional[Line], b: Optional[Line]) -> bool:
    """True if work on line `a` and work on line `b` can share one possession."""
    if a is None or b is None or a == Line.BOTH or b == Line.BOTH:
        return True
    return a == b


def line_groups(items: Sequence[Tuple[T, Optional[Line]]]) -> List[List[T]]:
    """Split the work of one section of one block into groups that can share a possession.

    `items` are (item, line) pairs. If no item is on UP or DN alone, everything is one
    group. Otherwise there is a group per single line present (UP, DN), each holding the
    items on that line plus every item on BOTH or with no line. Items of one group are
    pairwise compatible; an UP item and a DN item are never in one group.
    """
    has_up = any(line == Line.UP for _, line in items)
    has_dn = any(line == Line.DN for _, line in items)
    if not has_up and not has_dn:
        return [[item for item, _ in items]] if items else []
    groups = []
    for single in (Line.UP, Line.DN):
        if (single == Line.UP and has_up) or (single == Line.DN and has_dn):
            groups.append([item for item, line in items if line in (single, Line.BOTH, None)])
    return groups


def line_share(line: Line) -> float:
    """Share of a double-line corridor a block on `line` takes: BOTH = 1, one line = 0.5.

    Block-hours and track availability weight possession by it, so a 4 h UP-line block
    counts as 2 corridor-hours and an UP block plus a DN block at the same time count as
    one full closure. Corridor-level data (every block on BOTH) is unchanged.
    """
    return 1.0 if line == Line.BOTH else 0.5


def any_line_group(items: Iterable[Tuple[T, Optional[Line]]], predicate) -> bool:
    """True if `predicate` holds for some group of `line_groups(items)`."""
    return any(predicate(group) for group in line_groups(list(items)))


def track_clashes(blocks: Iterable) -> Dict[str, Set[str]]:
    """block_id -> the other blocks that would close the same track at the same time.

    Two block windows clash when they overlap in time and share a section and a line. A
    planner may use both only if their possessions do not overlap; otherwise one stretch
    of track is booked twice (e.g. an UP-line block and a both-lines block in one night).

    Only blocks that name their sections are compared. A block without `section_ids`
    stands for a whole corridor, where two overlapping blocks may be at different places,
    so nothing can be concluded about it.
    """
    by_section: Dict[Tuple[str, str], list] = {}
    for b in blocks:
        for section in b.section_ids:
            by_section.setdefault((b.corridor_id, section), []).append(b)
    clashes: Dict[str, Set[str]] = {}
    for group in by_section.values():
        group.sort(key=lambda b: b.start_time)
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                if b.start_time >= a.end_time:
                    break
                if lines_compatible(a.line, b.line):
                    clashes.setdefault(a.block_id, set()).add(b.block_id)
                    clashes.setdefault(b.block_id, set()).add(a.block_id)
    return clashes


def full_closures(blocks: Iterable, clashes: Dict[str, Set[str]]) -> Set[str]:
    """Both-lines blocks for which the same time is also on offer on one line only.

    Closing both lines there stops trains that could have run on the other line, so the
    planners use such a block only if a job in it needs both lines. Single-line jobs may
    then share it.
    """
    line_of = {b.block_id: b.line for b in blocks}
    return {
        b_id for b_id, others in clashes.items()
        if line_of[b_id] == Line.BOTH and any(line_of[other] != Line.BOTH for other in others)
    }


def is_single_line(line: Optional[Line]) -> bool:
    """True for work on the UP line or the DN line alone."""
    return line in (Line.UP, Line.DN)
