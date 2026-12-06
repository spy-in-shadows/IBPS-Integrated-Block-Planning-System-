"""
P28: department crew pools and named machines across blocks and corridors.

A depot's gangs and a machine (with its travel/turnaround buffer) cannot be in two places
at the same time. The rule binds IBPS (fixed and flexible block timing) and every greedy
baseline, trimmed variants included. All data is synthetic.
"""

from datetime import datetime, timedelta

import pytest

from app.core.clock import IST
from app.data.generator import (
    generate_full_synthetic_dataset,
    generate_full_synthetic_resources,
    generate_synthetic_scenario,
    generate_tight_scenario,
    generate_tight_scenario_resources,
    get_demo_fixture_data,
    get_demo_fixture_resources,
    synthetic_resources,
)
from app.domain.enums import Department, Severity, SolverStatus
from app.domain.models import (
    BlockPlan,
    BlockWindow,
    CrewPool,
    Machine,
    MaintenanceTask,
    ResourcePools,
    ScheduledTask,
)
from app.optimization.baseline import BASELINE_STRATEGIES, BaselineScheduler, solve_all_baselines, trim_possessions
from app.optimization.optimizer import BlockPlanOptimizer
from app.optimization.resources import (
    ResourceIndex,
    ResourceTimeline,
    UnknownMachineError,
    abs_minute,
    explain_plan_resource_blocking,
    plan_resource_clashes,
)

# serial: runs CP-SAT solves with wall-clock time limits (see tests/unit/test_optimizer_constraints.py).
pytestmark = pytest.mark.serial

BASE = datetime(2026, 9, 1, 0, 0, tzinfo=IST)
TRD, ENG = Department.TRD, Department.ENGINEERING


def _task(task_id, corridor, dept=TRD, minutes=120, crew=2, machines=(), severity=Severity.MAJOR, crit=80.0):
    return MaintenanceTask(
        task_id=task_id,
        department=dept,
        asset_id=f"AST-{task_id}",
        asset_type="OHE_WIRE",
        corridor_id=corridor,
        location="KM 10/0",
        section_id=f"{corridor}:KM010-020",
        defect_type="CONTACT_WIRE_ADJUSTMENT",
        severity=severity,
        criticality=crit,
        safety_risk=crit,
        estimated_duration_min=minutes,
        crew_required=crew,
        resource_requirements=list(machines),
        earliest_start=BASE,
        deadline=BASE + timedelta(days=2),
    )


def _block(block_id, corridor, start_h, end_h, slots=3, crew=10):
    return BlockWindow(
        block_id=block_id,
        corridor_id=corridor,
        start_time=BASE + timedelta(hours=start_h),
        end_time=BASE + timedelta(hours=end_h),
        available_capacity=slots,
        resource_capacity=crew,
        safety_constraints=["POWER_BLOCK_AVAILABLE", "TRAFFIC_BLOCK_GRANTED"],
        permitted_departments=[ENG, Department.S_AND_T, TRD],
    )


TOWER_WAGON = Machine(machine_id="TW-1", machine_type="TOWER_WAGON", department=TRD, home_corridor_id="KYN-PUN",
                      buffer_minutes=30)
ONE_WAGON = ResourcePools(machines=[TOWER_WAGON])

# Two blocks at the same time of night on different corridors; each has one TRD task that
# needs the same tower wagon for 2 h of the 2 h window.
TWO_CORRIDORS = (
    [_task("T-KP", "KYN-PUN", machines=["TW-1"]), _task("T-CK", "CSTM-KYN", machines=["TW-1"], crit=70.0)],
    [_block("B-KP", "KYN-PUN", 1, 3), _block("B-CK", "CSTM-KYN", 1, 3)],
)


def _ibps(tasks, blocks, resources, mode="fixed", **kw):
    optimizer = BlockPlanOptimizer(tasks, blocks, [], [], resources=resources, **kw)
    plan = optimizer.solve(block_timing=mode)
    assert plan.solver_status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)
    return plan, optimizer


def _all_baselines(tasks, blocks, resources):
    """Every greedy baseline and its trimmed variant."""
    plans = {}
    for name, plan in solve_all_baselines(tasks, blocks, [], [], resources=resources).items():
        plans[name] = plan
        plans[f"{name}-trimmed"] = trim_possessions(plan, blocks, [])
    return plans


# --------------------------------------------------------------------------- acceptance


@pytest.mark.parametrize("mode", ["fixed", "flexible"])
def test_two_overlapping_blocks_on_different_corridors_share_one_tower_wagon_ibps(mode):
    tasks, blocks = TWO_CORRIDORS
    plan, optimizer = _ibps(tasks, blocks, ONE_WAGON, mode)
    assert len(plan.scheduled_tasks) == 1
    assert plan.scheduled_tasks[0].task_id == "T-KP"  # the higher-priority one
    assert plan.unscheduled_tasks == ["T-CK"]
    assert plan_resource_clashes(plan, tasks, ONE_WAGON) == []
    # Without the shared machine both tasks are done (the rule is what keeps one out).
    free, _ = _ibps(tasks, blocks, None, mode)
    assert len(free.scheduled_tasks) == 2


@pytest.mark.parametrize("strategy", BASELINE_STRATEGIES)
def test_two_overlapping_blocks_on_different_corridors_share_one_tower_wagon_baselines(strategy):
    tasks, blocks = TWO_CORRIDORS
    plan = BaselineScheduler(tasks, blocks, [], [], strategy=strategy, resources=ONE_WAGON).solve()
    trimmed = trim_possessions(plan, blocks, [])
    for p in (plan, trimmed):
        assert len(p.scheduled_tasks) == 1, (strategy, p.plan_id)
        assert len(p.unscheduled_tasks) == 1
        assert plan_resource_clashes(p, tasks, ONE_WAGON) == []
    free = BaselineScheduler(tasks, blocks, [], [], strategy=strategy).solve()
    assert len(free.scheduled_tasks) == 2


def test_machine_buffer_separates_uses_in_back_to_back_blocks():
    """Blocks 01:00-02:00 and 02:15-03:15 on two corridors, a 60-min task in each: with a
    30-min turnaround the wagon is free at 02:30 and the second task would end at 03:30,
    after its window; with no buffer both fit."""
    tasks = [_task("A", "KYN-PUN", minutes=60, machines=["TW-1"]),
             _task("B", "CSTM-KYN", minutes=60, machines=["TW-1"], crit=70.0)]
    blocks = [_block("B1", "KYN-PUN", 1, 2), _block("B2", "CSTM-KYN", 2.25, 3.25)]
    no_buffer = ResourcePools(machines=[TOWER_WAGON.model_copy(update={"buffer_minutes": 0})])
    for resources, expected in ((ONE_WAGON, 1), (no_buffer, 2)):
        plan, _ = _ibps(tasks, blocks, resources)
        assert len(plan.scheduled_tasks) == expected
        for p in _all_baselines(tasks, blocks, resources).values():
            assert len(p.scheduled_tasks) == expected, p.plan_id
            assert plan_resource_clashes(p, tasks, resources) == []


def test_machine_used_twice_in_one_long_block_is_sequenced_with_its_buffer():
    tasks = [_task("A", "KYN-PUN", minutes=60, machines=["TW-1"]),
             _task("B", "KYN-PUN", minutes=60, machines=["TW-1"], crit=70.0)]
    blocks = [_block("B1", "KYN-PUN", 1, 4)]
    plan, _ = _ibps(tasks, blocks, ONE_WAGON)
    times = sorted((st.scheduled_start, st.scheduled_end) for st in plan.scheduled_tasks)
    assert len(times) == 2
    assert times[1][0] >= times[0][1] + timedelta(minutes=30)
    base = BaselineScheduler(tasks, blocks, [], [], resources=ONE_WAGON).solve()
    times = sorted((st.scheduled_start, st.scheduled_end) for st in base.scheduled_tasks)
    assert times[1][0] == times[0][1] + timedelta(minutes=30)


def _pool(gangs, size=6, corridors=("KYN-PUN", "CSTM-KYN")):
    return ResourcePools(crew_pools=[CrewPool(
        pool_id="ENG-KYN", department=ENG, depot="KALYAN", corridor_ids=list(corridors), gangs=gangs, gang_size=size,
    )])


@pytest.mark.parametrize("mode", ["fixed", "flexible"])
def test_department_crew_pool_is_shared_across_corridors(mode):
    tasks = [_task("E-KP", "KYN-PUN", dept=ENG, crew=4), _task("E-CK", "CSTM-KYN", dept=ENG, crew=4, crit=70.0)]
    blocks = [_block("B-KP", "KYN-PUN", 1, 3), _block("B-CK", "CSTM-KYN", 1, 3)]
    one_gang, two_gangs = _pool(1), _pool(2)
    plan, _ = _ibps(tasks, blocks, one_gang, mode)
    assert [st.task_id for st in plan.scheduled_tasks] == ["E-KP"]
    plan, _ = _ibps(tasks, blocks, two_gangs, mode)
    assert len(plan.scheduled_tasks) == 2
    for resources, expected in ((one_gang, 1), (two_gangs, 2)):
        for p in _all_baselines(tasks, blocks, resources).values():
            assert len(p.scheduled_tasks) == expected, p.plan_id
            assert plan_resource_clashes(p, tasks, resources) == []


def test_gangs_are_whole_and_a_task_bigger_than_its_depot_is_never_scheduled():
    pool = _pool(gangs=2, size=6).crew_pools[0]
    assert [pool.gangs_needed(c) for c in (1, 6, 7, 12, 13)] == [1, 1, 2, 2, 3]
    tasks = [_task("BIG", "KYN-PUN", dept=ENG, crew=13)]
    blocks = [_block("B1", "KYN-PUN", 1, 5, crew=20)]
    plan, optimizer = _ibps(tasks, blocks, _pool(2))
    assert plan.scheduled_tasks == []
    assert any("CREW_POOL_TOO_SMALL" in r for r in optimizer.last_diagnostic_report.unscheduled_tasks_details["BIG"])
    assert BaselineScheduler(tasks, blocks, [], [], resources=_pool(2)).solve().scheduled_tasks == []


def test_per_block_crew_cap_still_applies_with_a_large_pool():
    """Pools are on top of each block's own crew limit, not instead of it."""
    tasks = [_task("E1", "KYN-PUN", dept=ENG, crew=6), _task("E2", "KYN-PUN", dept=ENG, crew=6, crit=70.0)]
    blocks = [_block("B1", "KYN-PUN", 1, 3, crew=10)]
    plan, _ = _ibps(tasks, blocks, _pool(gangs=5))
    assert len(plan.scheduled_tasks) == 1
    assert BaselineScheduler(tasks, blocks, [], [], resources=_pool(5)).solve().scheduled_tasks.__len__() == 1


# --------------------------------------------------------------------------- diagnostics


def test_diagnostics_name_the_clashing_machine_and_the_task_holding_it():
    tasks, blocks = TWO_CORRIDORS
    _, optimizer = _ibps(tasks, blocks, ONE_WAGON)
    reasons = optimizer.last_diagnostic_report.unscheduled_tasks_details["T-CK"]
    clash = [r for r in reasons if "MACHINE_CLASH" in r]
    assert clash, reasons
    assert "TW-1" in clash[0] and "held by T-KP" in clash[0] and "B-CK" in clash[0]
    # The same explanation works for a baseline plan.
    base = BaselineScheduler(tasks, blocks, [], [], resources=ONE_WAGON).solve()
    expl = explain_plan_resource_blocking(base, tasks, blocks, ONE_WAGON, {"T-CK": ["B-CK"], "T-KP": ["B-KP"]})
    assert set(expl) == set(base.unscheduled_tasks)
    assert "TW-1" in expl[base.unscheduled_tasks[0]][0]


def test_diagnostics_name_the_crew_pool_and_the_task_holding_its_gangs():
    tasks = [_task("E-KP", "KYN-PUN", dept=ENG, crew=4), _task("E-CK", "CSTM-KYN", dept=ENG, crew=4, crit=70.0)]
    blocks = [_block("B-KP", "KYN-PUN", 1, 3), _block("B-CK", "CSTM-KYN", 1, 3)]
    _, optimizer = _ibps(tasks, blocks, _pool(1))
    reasons = optimizer.last_diagnostic_report.unscheduled_tasks_details["E-CK"]
    clash = [r for r in reasons if "CREW_POOL_CLASH" in r]
    assert clash, reasons
    assert "ENG-KYN" in clash[0] and "KALYAN" in clash[0] and "E-KP" in clash[0]


def test_a_task_left_out_for_other_reasons_gets_no_resource_reason():
    """Room in the block and the wagon free: no RESOURCE_CLASH is claimed."""
    tasks = [_task("A", "KYN-PUN", machines=["TW-1"])]
    blocks = [_block("B1", "KYN-PUN", 1, 3)]
    plan = BlockPlan.model_validate({
        "plan_id": "P", "horizon": "WEEKLY", "generated_at": BASE, "scheduled_tasks": [], "unscheduled_tasks": ["A"],
        "blocks_used": [], "solver_status": "FEASIBLE", "metrics": _empty_metrics(),
    })
    assert explain_plan_resource_blocking(plan, tasks, blocks, ONE_WAGON, {"A": ["B1"]}) == {}


def _empty_metrics():
    return {
        "total_tasks": 0, "scheduled_tasks_count": 0, "unscheduled_tasks_count": 0, "total_critical_tasks": 0,
        "critical_tasks_completed": 0, "total_priority_score": 0.0, "completed_priority_score": 0.0,
        "priority_score_completion_pct": 0.0, "blocks_used_count": 0, "total_block_hours": 0.0,
        "train_conflicts_count": 0, "total_train_disruption_penalty": 0.0, "average_block_utilization_pct": 0.0,
        "multi_department_clubbed_blocks_count": 0,
    }


# --------------------------------------------------------------------------- validation


def test_unknown_machine_is_rejected_by_optimiser_and_baselines():
    tasks = [_task("A", "KYN-PUN", machines=["TW-404"])]
    blocks = [_block("B1", "KYN-PUN", 1, 3)]
    with pytest.raises(UnknownMachineError, match="TW-404"):
        BlockPlanOptimizer(tasks, blocks, [], [], resources=ONE_WAGON)
    with pytest.raises(UnknownMachineError, match="TW-404"):
        BaselineScheduler(tasks, blocks, [], [], resources=ONE_WAGON)


def test_resource_pools_reject_duplicates_and_two_depots_for_one_corridor():
    with pytest.raises(ValueError, match="unique"):
        ResourcePools(machines=[TOWER_WAGON, TOWER_WAGON])
    with pytest.raises(ValueError, match="two crew pools"):
        ResourcePools(crew_pools=[_pool(1).crew_pools[0], _pool(1).crew_pools[0].model_copy(update={"pool_id": "X"})])


def test_frozen_work_keeps_its_machine_in_a_rolling_solve():
    """resource_bookings: a frozen task already holds the wagon at fixed times."""
    tasks = [_task("NEW", "CSTM-KYN", machines=["TW-1"])]
    blocks = [_block("B-CK", "CSTM-KYN", 1, 3)]
    frozen = _task("FROZEN", "KYN-PUN", machines=["TW-1"])
    booked = ScheduledTask(task_id="FROZEN", block_id="B-KP", scheduled_start=BASE + timedelta(hours=1),
                           scheduled_end=BASE + timedelta(hours=3))
    plan, _ = _ibps(tasks, blocks, ONE_WAGON, resource_bookings=[(frozen, booked)])
    assert plan.scheduled_tasks == []
    plan, _ = _ibps(tasks, blocks, ONE_WAGON)
    assert len(plan.scheduled_tasks) == 1


def test_timeline_release_points_include_the_buffer():
    tasks = [_task("A", "KYN-PUN", machines=["TW-1"]), _task("B", "KYN-PUN", machines=["TW-1"])]
    timeline = ResourceTimeline(ResourceIndex(ONE_WAGON, tasks))
    start = abs_minute(BASE)
    timeline.add("A", "B1", start, 60)
    assert timeline.release_points("B", start) == {start + 90}
    assert timeline.clashes("B", start + 89, 10)
    assert timeline.clashes("B", start + 90, 10) == []


# --------------------------------------------------------------------------- data


def test_fixture_and_generators_name_only_known_machines():
    tasks, *_ , emergency = get_demo_fixture_data()
    for ts, res in (
        (tasks + [emergency], get_demo_fixture_resources()),
        (generate_full_synthetic_dataset()[0], generate_full_synthetic_resources()),
        (generate_synthetic_scenario(7, n_tasks=60, n_corridors=6)[0], synthetic_resources(6)),
        (generate_tight_scenario(7)[0], generate_tight_scenario_resources()),
    ):
        ResourceIndex(res, ts)  # raises on an unknown machine
        assert all(res.pool_for(t) is not None for t in ts), "every task has a depot"
    assert sum(1 for t in tasks if t.resource_requirements) >= 5
    assert any(t.resource_requirements for t in generate_tight_scenario(7)[0])


def test_generated_machines_follow_task_type_and_depot_pair():
    """Machines come from the task type (no new random draws) and are stabled on the task's
    corridor pair, the same pair its depot serves."""
    tasks = generate_synthetic_scenario(42, n_tasks=60, n_corridors=6)[0]
    kinds = {t.defect_type for t in tasks if t.resource_requirements}
    assert kinds <= {"POINT_CROSSING_TAMPING", "BALLAST_CLEANING", "RAIL_RENEWAL",
                     "CONTACT_WIRE_ADJUSTMENT", "BRACKET_INSPECTION"}
    for t in tasks:
        if t.resource_requirements:
            home = t.resource_requirements[0].split("-", 1)[1]
            assert t.corridor_id in synthetic_resources(6).pool_for(t).corridor_ids
            assert home in synthetic_resources(6).pool_for(t).corridor_ids


@pytest.mark.parametrize("name,data,resources", [
    ("fixture", get_demo_fixture_data()[:4], get_demo_fixture_resources()),
    ("loose", generate_synthetic_scenario(1234, n_tasks=60, n_corridors=6), synthetic_resources(6)),
    ("tight", generate_tight_scenario(1234), generate_tight_scenario_resources()),
])
def test_no_plan_breaks_a_pool_or_machine(name, data, resources):
    tasks, blocks, trains, goods = data
    for strategy, plan in solve_all_baselines(tasks, blocks, trains, goods, resources=resources).items():
        assert plan_resource_clashes(plan, tasks, resources) == [], (name, strategy)
        trimmed = trim_possessions(plan, blocks, trains)
        assert plan_resource_clashes(trimmed, tasks, resources) == [], (name, strategy)
    if name != "tight":  # the tight family stops at its budget; covered by the benchmark run
        for mode in ("fixed", "flexible"):
            plan = BlockPlanOptimizer(tasks, blocks, trains, goods, resources=resources).solve(block_timing=mode)
            assert plan.solver_status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)
            assert plan_resource_clashes(plan, tasks, resources) == [], (name, mode)
            for st in plan.scheduled_tasks:
                window = plan.block_windows.get(st.block_id)
                block = next(b for b in blocks if b.block_id == st.block_id)
                lo, hi = (window.start_time, window.end_time) if window else (block.start_time, block.end_time)
                assert lo <= st.scheduled_start and st.scheduled_end <= hi, (name, mode, st.task_id)
