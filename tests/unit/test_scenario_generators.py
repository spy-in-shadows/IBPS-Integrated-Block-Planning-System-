"""
P26: the capacity-tight scenario generator and the overdue/deadline rule (synthetic data).

generate_tight_scenario: 7 days, 4 corridors, night windows that vary by corridor, a few day
windows, requested crew-hours 1.3-1.6x what the windows offer, ready and complete-by days inside
the week, about 30% of tasks sharing a section with another department, a few precedence and
incompatible pairs. Every generator's overdue_days must agree with the deadline.
"""

import random
from datetime import timedelta

import pytest

from app.core.clock import ist_datetime
from app.data.generator import (
    MAX_DAYS_PAST_DUE,
    SYNTHETIC_CORRIDORS,
    crew_hours,
    crew_hours_capacity,
    demand_capacity_ratio,
    days_until,
    generate_full_synthetic_dataset,
    generate_synthetic_scenario,
    generate_tight_scenario,
    max_overdue_days,
    overdue_is_consistent,
)
from app.data.loader import serialize_model_list
from app.domain.enums import Department, Severity

HORIZON_START = ist_datetime(2026, 9, 1)
HORIZON_END = HORIZON_START + timedelta(days=7)
SEEDS = range(20)


@pytest.fixture(scope="module")
def tight_scenarios():
    return {seed: generate_tight_scenario(seed) for seed in SEEDS}


def _section_departments(tasks):
    out = {}
    for t in tasks:
        out.setdefault(t.section_id, set()).add(t.department)
    return out


# ---------------------------------------------------------------------------
# Overdue / deadline rule
# ---------------------------------------------------------------------------

def test_overdue_rule_rejects_a_long_overdue_task_with_a_near_deadline():
    deadline = HORIZON_START + timedelta(days=2)
    assert days_until(deadline, HORIZON_START) == 2
    # 15 days overdue + 2 days to the deadline = 17 days past due > 7 for a CRITICAL defect.
    assert max_overdue_days(Severity.CRITICAL, deadline, HORIZON_START) == MAX_DAYS_PAST_DUE[Severity.CRITICAL] - 2
    task = generate_synthetic_scenario(1, n_tasks=1, n_corridors=1)[0][0].model_copy(
        update={"severity": Severity.CRITICAL, "deadline": deadline, "overdue_days": 15}
    )
    assert not overdue_is_consistent(task, HORIZON_START)
    assert overdue_is_consistent(task.model_copy(update={"overdue_days": 5}), HORIZON_START)
    assert not overdue_is_consistent(task.model_copy(update={"overdue_days": 6}), HORIZON_START)
    # End of a day rounds up: a deadline at 23:59 on day 2 is 3 days ahead.
    assert days_until(HORIZON_START + timedelta(days=2, hours=23, minutes=59), HORIZON_START) == 3
    # The allowance never goes below zero.
    assert max_overdue_days(Severity.CRITICAL, HORIZON_START + timedelta(days=30), HORIZON_START) == 0


def test_rule_is_stricter_for_more_severe_defects():
    days = [MAX_DAYS_PAST_DUE[s] for s in (Severity.CRITICAL, Severity.MAJOR, Severity.MINOR, Severity.ROUTINE)]
    assert days == sorted(days)
    assert set(MAX_DAYS_PAST_DUE) == set(Severity)


@pytest.mark.parametrize("seed", SEEDS)
def test_loose_generator_overdue_agrees_with_deadline(seed):
    tasks = generate_synthetic_scenario(seed, n_tasks=60, n_corridors=6)[0]
    assert all(overdue_is_consistent(t, HORIZON_START) for t in tasks)


def test_full_dataset_overdue_agrees_with_deadline():
    tasks = generate_full_synthetic_dataset(seed=42)[0]
    assert all(overdue_is_consistent(t, HORIZON_START) for t in tasks)
    # The cap only lowers critical tasks' overdue days; some stay overdue.
    assert any(t.overdue_days > 0 for t in tasks if t.severity == Severity.CRITICAL)


def test_tight_generator_overdue_agrees_with_deadline(tight_scenarios):
    for tasks, *_ in tight_scenarios.values():
        assert all(overdue_is_consistent(t, HORIZON_START) for t in tasks)
        assert any(t.overdue_days > 0 for t in tasks)


# ---------------------------------------------------------------------------
# Tight generator
# ---------------------------------------------------------------------------

def test_tight_demand_is_1_3_to_1_6_times_crew_time_capacity(tight_scenarios):
    for seed, (tasks, blocks, _, _) in tight_scenarios.items():
        ratio = demand_capacity_ratio(tasks, blocks)
        assert 1.3 <= ratio <= 1.6, (seed, ratio)
        assert ratio == pytest.approx(crew_hours(tasks) / crew_hours_capacity(blocks))


def test_tight_horizon_corridors_and_windows(tight_scenarios):
    for tasks, blocks, trains, goods in tight_scenarios.values():
        corridors = SYNTHETIC_CORRIDORS[:4]
        assert {b.corridor_id for b in blocks} == set(corridors)
        assert {t.corridor_id for t in tasks} <= set(corridors)
        nights = [b for b in blocks if "NIGHT" in b.block_id]
        days = [b for b in blocks if "DAY" in b.block_id]
        assert len(nights) == 4 * 7
        assert 2 <= len(days) <= 4
        assert len(blocks) == len(nights) + len(days)
        for corridor in corridors:
            lengths = {b.duration_minutes for b in nights if b.corridor_id == corridor}
            assert len(lengths) == 1  # one night length per corridor
            assert 150 <= lengths.pop() <= 270  # 2.5 to 4.5 h
        for b in blocks:
            assert HORIZON_START <= b.start_time < b.end_time <= HORIZON_END
        for b in days:
            assert Department.TRD not in b.permitted_departments
            assert "POWER_BLOCK_AVAILABLE" not in b.safety_constraints
        # No premium train runs through any window (those windows would be unusable).
        for b in blocks:
            assert not any(
                tr.operational_priority == 1 and tr.corridor_id == b.corridor_id
                and max(tr.start_time, b.start_time) < min(tr.end_time, b.end_time)
                for tr in trains
            )
        assert goods


def test_tight_night_lengths_vary_across_corridors():
    lengths = set()
    for seed in SEEDS:
        _, blocks, _, _ = generate_tight_scenario(seed)
        lengths |= {b.duration_minutes for b in blocks if "NIGHT" in b.block_id}
    assert len(lengths) >= 3


def test_tight_tasks_are_ready_and_due_inside_the_week(tight_scenarios):
    for tasks, blocks, _, _ in tight_scenarios.values():
        night = {b.corridor_id: b.duration_minutes for b in blocks if "NIGHT" in b.block_id}
        assert any(t.earliest_start > HORIZON_START for t in tasks)
        for t in tasks:
            assert HORIZON_START <= t.earliest_start < t.deadline <= HORIZON_END
            # A job is planned to fit its corridor's night possession.
            assert t.estimated_duration_min <= night[t.corridor_id]
        # Critical work has narrower windows than routine work on average.
        def mean_window(sev):
            w = [(t.deadline - t.earliest_start).days for t in tasks if t.severity == sev]
            return sum(w) / len(w) if w else None
        crit, rout = mean_window(Severity.CRITICAL), mean_window(Severity.ROUTINE)
        if crit is not None and rout is not None:
            assert crit < rout


def test_about_30_percent_of_tight_tasks_share_a_section_with_another_department(tight_scenarios):
    shares = []
    for tasks, *_ in tight_scenarios.values():
        departments = _section_departments(tasks)
        shared = [t for t in tasks if len(departments[t.section_id]) > 1]
        shares.append(len(shared) / len(tasks))
        # A section holds one task, or 2-3 tasks from different departments.
        per_section = {}
        for t in tasks:
            per_section.setdefault(t.section_id, []).append(t)
        for group in per_section.values():
            assert len(group) <= 3
            assert len({t.department for t in group}) == len(group)
            if len(group) > 1:
                # All of them can be done on one common day.
                assert max(t.earliest_start for t in group) < min(t.deadline for t in group)
    assert 0.2 <= sum(shares) / len(shares) <= 0.4
    assert all(0.05 <= s <= 0.6 for s in shares)


def test_tight_precedence_and_incompatible_pairs(tight_scenarios):
    for tasks, *_ in tight_scenarios.values():
        by_id = {t.task_id: t for t in tasks}
        prec = [(p, t) for t in tasks for p in t.precedence]
        incomp = {tuple(sorted((t.task_id, o))) for t in tasks for o in t.incompatible_tasks}
        assert 2 <= len(prec) <= 4
        assert 2 <= len(incomp) <= 4
        for pred, task in prec:
            assert by_id[pred].section_id == task.section_id
            assert by_id[pred].earliest_start <= task.earliest_start
        for a, b in incomp:
            assert by_id[a].section_id == by_id[b].section_id
            assert b in by_id[a].incompatible_tasks and a in by_id[b].incompatible_tasks


def test_tight_generator_is_seeded_and_leaves_global_random_alone(tight_scenarios):
    random.seed(5)
    expected = random.random()
    random.seed(5)
    again = generate_tight_scenario(3)
    assert random.random() == expected
    for got, want in zip(again, tight_scenarios[3]):
        assert serialize_model_list(got) == serialize_model_list(want)
    assert serialize_model_list(generate_tight_scenario(4)[0]) != serialize_model_list(again[0])
