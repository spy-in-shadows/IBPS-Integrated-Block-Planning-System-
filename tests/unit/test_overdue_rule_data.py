"""
P26a: every task in the demo fixture and in the committed datasets obeys the
overdue/deadline rule (MAX_DAYS_PAST_DUE in app.data.generator). Synthetic data.

A task `overdue_days` past its due date with a deadline D days into the horizon is
overdue_days + D days past due when it is finally done; that may not exceed the
severity's limit. The rule itself is tested in test_scenario_generators.py; this file
checks the data the app and the benchmark load.
"""

from datetime import timedelta

import pytest

from app.core.clock import ist_datetime
from app.data.generator import (
    generate_full_synthetic_dataset,
    get_demo_fixture_data,
    max_overdue_days,
    overdue_is_consistent,
)
from app.data.loader import load_demo_fixture, load_full_dataset

HORIZON_START = ist_datetime(2026, 9, 1)


def _horizon_start(blocks):
    """Midnight of the day the first block window starts."""
    first = min(b.start_time for b in blocks)
    return first.replace(hour=0, minute=0, second=0, microsecond=0)


def _violations(tasks, horizon_start):
    return [
        (t.task_id, t.severity.value, t.overdue_days, max_overdue_days(t.severity, t.deadline, horizon_start))
        for t in tasks
        if not overdue_is_consistent(t, horizon_start)
    ]


def _fixture_from_code():
    tasks, blocks, _, _, emergency = get_demo_fixture_data()
    return tasks + [emergency], blocks


def _fixture_from_file():
    tasks, blocks, _, _, emergency = load_demo_fixture()
    return tasks + [emergency], blocks


def _dataset_from_code():
    tasks, blocks, _, _ = generate_full_synthetic_dataset(seed=42)
    return tasks, blocks


def _dataset_from_file():
    tasks, blocks, _, _ = load_full_dataset()
    return tasks, blocks


@pytest.mark.parametrize(
    "load",
    [_fixture_from_code, _fixture_from_file, _dataset_from_code, _dataset_from_file],
    ids=["demo-fixture", "demo-fixture-json", "full-dataset", "full-dataset-json"],
)
def test_every_task_obeys_the_overdue_deadline_rule(load):
    tasks, blocks = load()
    horizon_start = _horizon_start(blocks)
    assert horizon_start == HORIZON_START
    assert tasks
    assert _violations(tasks, horizon_start) == []


def test_the_check_catches_a_fixture_task_that_breaks_the_rule():
    """Guard the guard: the P26 example (TASK-ENG-003A, critical, 8 days overdue, due at the
    end of day 4) would be reported."""
    tasks, blocks = _fixture_from_code()
    task = next(t for t in tasks if t.task_id == "TASK-ENG-003A")
    bad = task.model_copy(update={"overdue_days": 8})
    assert bad.deadline == HORIZON_START + timedelta(days=3, hours=23, minutes=59)
    assert _violations([bad], _horizon_start(blocks)) == [("TASK-ENG-003A", "CRITICAL", 8, 3)]
