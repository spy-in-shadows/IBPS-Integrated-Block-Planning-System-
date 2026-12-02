"""
Tests for the three greedy baselines (P13): incompatible tasks, task order per strategy,
precedence waits, and the per-KPI strongest-baseline comparison.
"""

import random
from datetime import datetime, timedelta
from typing import Dict, List

import pytest

from app.core.clock import IST
from app.data.generator import generate_synthetic_scenario
from app.domain.enums import Department, Severity
from app.domain.models import BlockPlan, BlockWindow, MaintenanceTask
from app.metrics.evaluator import MetricsEvaluator
from app.optimization.baseline import (
    BASELINE_PRIORITY_FIRST,
    BASELINE_ROUND_ROBIN,
    BASELINE_SILOED,
    BASELINE_STRATEGIES,
    BaselineScheduler,
    solve_all_baselines,
)

BASE_T = datetime(2026, 9, 1, 0, 0, tzinfo=IST)
ALL_DEPTS = [Department.ENGINEERING, Department.S_AND_T, Department.TRD]


def _task(task_id: str, dept: Department, severity: Severity = Severity.MINOR, **kw) -> MaintenanceTask:
    fields = dict(
        task_id=task_id,
        department=dept,
        asset_id=f"AST-{task_id}",
        asset_type="RAIL",
        corridor_id="KYN-PUN",
        location="KM 10",
        defect_type="WEAR",
        severity=severity,
        criticality=50.0,
        safety_risk=50.0,
        estimated_duration_min=30,
        crew_required=1,
        earliest_start=BASE_T,
        deadline=BASE_T + timedelta(days=3),
    )
    fields.update(kw)
    return MaintenanceTask(**fields)


def _block(block_id: str, start_h: int, hours: int = 4, slots: int = 10, crew: int = 20) -> BlockWindow:
    return BlockWindow(
        block_id=block_id,
        corridor_id="KYN-PUN",
        start_time=BASE_T + timedelta(hours=start_h),
        end_time=BASE_T + timedelta(hours=start_h + hours),
        available_capacity=slots,
        resource_capacity=crew,
        permitted_departments=ALL_DEPTS,
        safety_constraints=["POWER_BLOCK_AVAILABLE"],  # lets TRD tasks in
    )


def _block_of(plan: BlockPlan) -> Dict[str, str]:
    return {st.task_id: st.block_id for st in plan.scheduled_tasks}


def _assert_no_incompatible_pair_shares_a_block(tasks: List[MaintenanceTask], plan: BlockPlan) -> None:
    where = _block_of(plan)
    for t in tasks:
        for other in t.incompatible_tasks:
            if t.task_id in where and other in where:
                assert where[t.task_id] != where[other], (
                    f"{plan.plan_id}: incompatible tasks {t.task_id} and {other} share block {where[t.task_id]}"
                )


# ---------------------------------------------------------------------------
# Incompatible tasks
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("strategy", BASELINE_STRATEGIES)
def test_baseline_keeps_incompatible_tasks_apart_listed_one_way(strategy):
    """Two tasks that would both fit the first block go to different blocks if one lists the other."""
    tasks = [
        _task("T-ENG", Department.ENGINEERING, incompatible_tasks=["T-TRD"]),
        _task("T-TRD", Department.TRD),  # does not list T-ENG: the rule must still apply
    ]
    blocks = [_block("B1", 1), _block("B2", 6)]
    plan = BaselineScheduler(tasks, blocks, [], [], strategy=strategy).solve()

    where = _block_of(plan)
    assert set(where) == {"T-ENG", "T-TRD"}, "both still fit, in separate blocks"
    assert where["T-ENG"] != where["T-TRD"]


@pytest.mark.parametrize("strategy", BASELINE_STRATEGIES)
def test_baseline_leaves_task_unscheduled_rather_than_share_with_incompatible(strategy):
    tasks = [
        _task("T-A", Department.ENGINEERING, incompatible_tasks=["T-B"]),
        _task("T-B", Department.S_AND_T),
    ]
    plan = BaselineScheduler(tasks, [_block("B1", 1)], [], [], strategy=strategy).solve()
    assert len(plan.scheduled_tasks) == 1
    assert len(plan.unscheduled_tasks) == 1


@pytest.mark.parametrize("strategy", BASELINE_STRATEGIES)
def test_baseline_never_puts_incompatible_tasks_in_the_same_block_on_the_demo_fixture(demo_fixture, strategy):
    tasks = demo_fixture["tasks"]
    plan = BaselineScheduler(tasks, demo_fixture["blocks"], demo_fixture["trains"], demo_fixture["goods"],
                             strategy=strategy).solve()
    assert any(t.incompatible_tasks for t in tasks), "fixture must contain an incompatible pair"
    _assert_no_incompatible_pair_shares_a_block(tasks, plan)


@pytest.mark.parametrize("seed", [1, 7, 42])
def test_baseline_never_puts_incompatible_tasks_in_the_same_block_on_random_pairs(seed):
    """Random incompatible pairs on synthetic scenarios: no baseline ever co-locates a pair."""
    tasks, blocks, trains, goods = generate_synthetic_scenario(seed, n_tasks=60, n_corridors=3)
    rng = random.Random(seed)
    by_corridor: Dict[str, List[MaintenanceTask]] = {}
    for t in tasks:
        by_corridor.setdefault(t.corridor_id, []).append(t)
    tasks = [t.model_copy(deep=True) for t in tasks]
    index = {t.task_id: t for t in tasks}
    pairs = 0
    for group in by_corridor.values():
        ids = [t.task_id for t in group]
        for _ in range(len(ids) // 2):
            a, b = rng.sample(ids, 2)
            index[a].incompatible_tasks.append(b)
            pairs += 1
    assert pairs > 10

    # Without the rule some pair would share a block: check the rule is doing work.
    unconstrained = BaselineScheduler(
        [t.model_copy(update={"incompatible_tasks": []}) for t in tasks], blocks, trains, goods
    ).solve()
    where = _block_of(unconstrained)
    assert any(
        a.task_id in where and b in where and where[a.task_id] == where[b]
        for a in tasks for b in a.incompatible_tasks
    )

    for plan in solve_all_baselines(tasks, blocks, trains, goods).values():
        _assert_no_incompatible_pair_shares_a_block(tasks, plan)


# ---------------------------------------------------------------------------
# Strategy order
# ---------------------------------------------------------------------------

def _mixed_tasks() -> List[MaintenanceTask]:
    # Input order deliberately mixes departments and priorities.
    return [
        _task("TRD-HI", Department.TRD, Severity.CRITICAL, criticality=95, safety_risk=95),
        _task("ENG-LO", Department.ENGINEERING, Severity.ROUTINE, criticality=10, safety_risk=10),
        _task("SNT-MID", Department.S_AND_T, Severity.MINOR),
        _task("ENG-HI", Department.ENGINEERING, Severity.MAJOR, criticality=80, safety_risk=80),
        _task("TRD-LO", Department.TRD, Severity.ROUTINE, criticality=5, safety_risk=5),
    ]


def test_siloed_order_is_department_by_department():
    order = BaselineScheduler(_mixed_tasks(), [_block("B1", 1)], [], []).task_order()
    depts = [t.department for t in order]
    assert depts == sorted(depts, key=ALL_DEPTS.index)
    assert [t.task_id for t in order][:2] == ["ENG-HI", "ENG-LO"]


def test_priority_first_order_is_global_priority():
    sched = BaselineScheduler(_mixed_tasks(), [_block("B1", 1)], [], [], strategy=BASELINE_PRIORITY_FIRST)
    scores = [t.priority_score for t in sched.task_order()]
    assert scores == sorted(scores, reverse=True)
    assert sched.task_order()[0].task_id == "TRD-HI"


def test_round_robin_order_alternates_departments():
    sched = BaselineScheduler(_mixed_tasks(), [_block("B1", 1)], [], [], strategy=BASELINE_ROUND_ROBIN)
    assert [t.task_id for t in sched.task_order()] == ["ENG-HI", "SNT-MID", "TRD-HI", "ENG-LO", "TRD-LO"]


def test_unknown_strategy_is_rejected():
    with pytest.raises(ValueError):
        BaselineScheduler([], [], [], [], strategy="random")


def test_plan_ids_name_the_strategy_and_keep_the_baseline_prefix():
    plans = solve_all_baselines(_mixed_tasks(), [_block("B1", 1)], [], [])
    assert list(plans) == list(BASELINE_STRATEGIES)
    assert all(p.plan_id.startswith("PLAN-BASELINE") for p in plans.values())
    assert plans[BASELINE_PRIORITY_FIRST].plan_id.startswith("PLAN-BASELINE-PRIORITY-")
    assert plans[BASELINE_ROUND_ROBIN].plan_id.startswith("PLAN-BASELINE-RR-")


@pytest.mark.parametrize("strategy", BASELINE_STRATEGIES)
def test_successor_waits_for_its_predecessor_instead_of_being_dropped(strategy):
    """A high-priority successor considered before its predecessor is still scheduled, after it."""
    tasks = [
        _task("SUCC", Department.ENGINEERING, Severity.CRITICAL, criticality=99, safety_risk=99,
              precedence=["PRED"]),
        _task("PRED", Department.TRD, Severity.ROUTINE, criticality=5, safety_risk=5),
    ]
    blocks = [_block("B1", 1), _block("B2", 6)]
    plan = BaselineScheduler(tasks, blocks, [], [], strategy=strategy).solve()
    where = _block_of(plan)
    assert where == {"PRED": "B1", "SUCC": "B2"}


def test_successor_of_an_unknown_predecessor_stays_unscheduled():
    tasks = [_task("SUCC", Department.ENGINEERING, precedence=["MISSING"])]
    plan = BaselineScheduler(tasks, [_block("B1", 1)], [], []).solve()
    assert plan.unscheduled_tasks == ["SUCC"]


# ---------------------------------------------------------------------------
# Strongest baseline per KPI
# ---------------------------------------------------------------------------

def test_compare_with_strongest_picks_the_best_baseline_per_kpi(demo_fixture):
    tasks, blocks = demo_fixture["tasks"], demo_fixture["blocks"]
    trains, goods = demo_fixture["trains"], demo_fixture["goods"]
    evaluator = MetricsEvaluator(tasks, blocks, trains, goods)
    plans = solve_all_baselines(tasks, blocks, trains, goods)
    for p in plans.values():
        evaluator.evaluate_plan(p)
    optimised = plans[BASELINE_SILOED]  # any evaluated plan works as the "optimised" side

    rows = evaluator.compare_with_strongest(plans, optimised)
    single = evaluator.compare_plans(plans[BASELINE_SILOED], optimised)
    assert [r.metric_name for r in rows] == [r.metric_name for r in single]
    for row in rows:
        assert set(row.baseline_values) == set(BASELINE_STRATEGIES)
        values = row.baseline_values
        best = max(values.values()) if row.higher_is_better else min(values.values())
        assert row.baseline_value == best
        assert values[row.baseline_name] == best
        # Ties go to the first strategy listed.
        first_best = next(n for n in BASELINE_STRATEGIES if values[n] == best)
        assert row.baseline_name == first_best
        assert row.delta == pytest.approx(round(row.optimized_value - best, 2))

    # On the fixture the strategies really differ on some KPI.
    assert any(len(set(r.baseline_values.values())) > 1 for r in rows)
