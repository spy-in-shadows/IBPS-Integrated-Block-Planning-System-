"""
Rolling horizon (task P12, issue #11).

- The planning horizon filters what is planned: WEEKLY = blocks wholly inside 7 days
  from the plan start, MONTHLY = 30 days; tasks that cannot start before the horizon
  ends are left out.
- A rolling re-plan of an APPROVED plan freezes the blocks starting in its first N
  days (same tasks, same task times, same possession; unused ones stay unused) and
  re-optimises the rest.

The dataset is the demo fixture's first two days (its blocks, trains and goods forecasts
starting on day 0-1; all of its tasks) plus copies of its blocks, trains and goods
forecasts shifted by +3 days ("-D3") and +10 days ("-D10"), task deadlines pushed out
by 20 days, and one extra task that can only start on day 9. Solver time limits are
cut to 1 s per pass to keep the tests quick; the assertions do not need optimality.
"""

from datetime import timedelta

import pytest

from app.data.generator import get_demo_fixture_data
from app.domain.enums import PlanHorizon, PlanStatus, PriorityBand, Severity
from app.domain.models import BlockWindow
from app.optimization.horizon import default_plan_start, scope_for_horizon
from app.schemas.plans import PlanGenerateRequest
from app.services.plan_review_service import PlanReviewError, PlanReviewService
from app.services.plan_service import PlanService, PlanServiceError
from app.services.state_service import StateService, bind_state

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial

LATE_TASK = "TASK-LATE-001"
NEW_TASK = "TASK-NEW-D3"


def _shift(items, days, suffix="", id_field=None):
    out = []
    for item in items:
        update = {"start_time": item.start_time + timedelta(days=days), "end_time": item.end_time + timedelta(days=days)}
        if id_field:
            update[id_field] = getattr(item, id_field) + suffix
        out.append(item.model_copy(update=update))
    return out


def _dataset():
    tasks, blocks, trains, goods, _ = get_demo_fixture_data()
    # Keep the fixture's first two days, so the +3-day copies start after them.
    first_day = min(b.start_time for b in blocks).replace(hour=0, minute=0, second=0, microsecond=0)
    two_days = first_day + timedelta(days=2)
    blocks = [b for b in blocks if b.start_time < two_days]
    trains = [t for t in trains if t.start_time < two_days]
    goods = [g for g in goods if g.start_time < two_days]
    tasks = [t.model_copy(update={"deadline": t.deadline + timedelta(days=20)}) for t in tasks]
    # The late task copies a job that fits a KYN-PUN timetable gap (P30: TASK-ENG-001, used
    # before, is longer than every gap).
    template = next(t for t in tasks if t.task_id == "TASK-SNT-010")
    tasks.append(template.model_copy(update={
        "task_id": LATE_TASK,
        "earliest_start": template.earliest_start + timedelta(days=9),
        "precedence": [],
        "incompatible_tasks": [],
    }))
    blocks = blocks + _shift(blocks, 3, "-D3", "block_id") + _shift(blocks, 10, "-D10", "block_id")
    trains = trains + _shift(trains, 3, "-D3", "train_id") + _shift(trains, 10, "-D10", "train_id")
    goods = goods + _shift(goods, 3) + _shift(goods, 10)
    return tasks, blocks, trains, goods


@pytest.fixture(scope="module")
def short_solves():
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("IBPS_SOLVER_TIME_LIMIT_SECONDS", "1")
        mp.setenv("IBPS_POSSESSION_TIME_LIMIT_SECONDS", "1")
        yield


def _make_state(monkeypatch, initial_plans: bool) -> StateService:
    st = StateService()
    if not initial_plans:
        # The initial plans are covered by test_initial_plans_cover_the_weekly_horizon;
        # skipping them elsewhere keeps the module fast.
        monkeypatch.setattr(StateService, "_generate_initial_plans", lambda self: None)
    st.set_user_dataset(*_dataset())
    return st


@pytest.fixture
def state(short_solves, monkeypatch):
    with bind_state(_make_state(monkeypatch, initial_plans=False)) as st:
        yield st


@pytest.fixture
def state_with_initial_plans(short_solves, monkeypatch):
    with bind_state(_make_state(monkeypatch, initial_plans=True)) as st:
        yield st


def _approve(plan_id: str) -> None:
    PlanReviewService.set_status(plan_id, PlanStatus.REVIEWED, "reviewer")
    PlanReviewService.set_status(plan_id, PlanStatus.APPROVED, "approver")


def _blocks_by_id(state):
    return {b.block_id: b for b in state.blocks}


def _frozen_content(plan, block_ids):
    """Per block: the tasks with their times, and the chosen possession (None = whole window)."""
    content = {}
    for b_id in block_ids:
        tasks = sorted(
            (st.task_id, st.scheduled_start, st.scheduled_end)
            for st in plan.scheduled_tasks if st.block_id == b_id
        )
        window = plan.block_windows.get(b_id)
        content[b_id] = (tasks, (window.start_time, window.end_time) if window else None)
    return content


# ------------------------------------------------------------------ horizon scope

def test_default_plan_start_is_midnight_of_first_block_day():
    _, blocks, _, _ = _dataset()
    start = default_plan_start(blocks)
    first = min(b.start_time for b in blocks)
    assert start == first.replace(hour=0, minute=0, second=0, microsecond=0)


def test_scope_keeps_only_blocks_wholly_inside_the_horizon():
    tasks, blocks, _, _ = _dataset()
    start = default_plan_start(blocks)
    edge = BlockWindow(
        block_id="BLK-EDGE", corridor_id="KYN-PUN",
        start_time=start + timedelta(days=6, hours=23), end_time=start + timedelta(days=7, hours=3),
    )
    weekly = scope_for_horizon(tasks, blocks + [edge], PlanHorizon.WEEKLY)
    assert weekly.start == start and weekly.end == start + timedelta(days=7)
    ids = {b.block_id for b in weekly.blocks}
    assert "BLK-EDGE" not in ids  # crosses the horizon end
    assert not any(i.endswith("-D10") for i in ids)
    assert any(i.endswith("-D3") for i in ids)
    assert LATE_TASK not in {t.task_id for t in weekly.tasks}

    monthly = scope_for_horizon(tasks, blocks + [edge], PlanHorizon.MONTHLY)
    assert monthly.end == start + timedelta(days=30)
    assert {b.block_id for b in monthly.blocks} == {b.block_id for b in blocks} | {"BLK-EDGE"}
    assert LATE_TASK in {t.task_id for t in monthly.tasks}


# ------------------------------------------------------------------ horizon filtering in plans

@pytest.mark.parametrize("profile", ["balanced", "fixed_windows"])
def test_weekly_plan_never_uses_a_block_outside_7_days(state, profile):
    plan = PlanService.generate_optimized_plan(PlanGenerateRequest(horizon="WEEKLY", objective_profile=profile))
    blocks = _blocks_by_id(state)
    assert plan.plan_start is not None
    assert plan.horizon_end == plan.plan_start + timedelta(days=7)
    assert plan.blocks_used
    for st in plan.scheduled_tasks:
        block = blocks[st.block_id]
        assert plan.plan_start <= block.start_time and block.end_time <= plan.horizon_end, st.block_id
        assert not st.block_id.endswith("-D10")
    # The day-9 task is outside the week: not planned at all (neither scheduled nor unscheduled).
    assert LATE_TASK not in {st.task_id for st in plan.scheduled_tasks}
    assert LATE_TASK not in plan.unscheduled_tasks
    assert plan.metrics.total_tasks == len(state.tasks) - 1


def test_weekly_baseline_never_uses_a_block_outside_7_days(state):
    plan = PlanService.generate_baseline_plan(PlanHorizon.WEEKLY)
    blocks = _blocks_by_id(state)
    assert plan.scheduled_tasks
    for st in plan.scheduled_tasks:
        assert blocks[st.block_id].end_time <= plan.horizon_end


def test_monthly_plan_reaches_day_10_blocks_and_late_task(state):
    plan = PlanService.generate_optimized_plan(PlanGenerateRequest(horizon="MONTHLY", objective_profile="fixed_windows"))
    assert plan.horizon_end == plan.plan_start + timedelta(days=30)
    assert plan.metrics.total_tasks == len(state.tasks)
    late = [st for st in plan.scheduled_tasks if st.task_id == LATE_TASK]
    assert late and late[0].block_id.endswith("-D10")


def test_initial_plans_cover_the_weekly_horizon(state_with_initial_plans):
    state = state_with_initial_plans
    for plan in (state.baseline_plan, state.optimized_plan):
        assert plan.horizon_end == plan.plan_start + timedelta(days=7)
        assert not any(b.endswith("-D10") for b in plan.blocks_used)


def test_custom_plan_start_moves_the_window(state):
    start = default_plan_start(state.blocks) + timedelta(days=3)
    plan = PlanService.generate_optimized_plan(
        PlanGenerateRequest(horizon="WEEKLY", plan_start=start, objective_profile="fixed_windows")
    )
    assert plan.plan_start == start
    assert plan.blocks_used
    assert all(b.endswith("-D3") or b.endswith("-D10") for b in plan.blocks_used)


# ------------------------------------------------------------------ rolling re-plan

@pytest.mark.parametrize("profile", ["balanced", "fixed_windows"])
def test_frozen_blocks_unchanged_after_rolling_replan(state, profile):
    approved = PlanService.generate_optimized_plan(PlanGenerateRequest(horizon="WEEKLY", objective_profile=profile))
    _approve(approved.plan_id)
    source = state.get_plan_by_id(approved.plan_id)

    # New urgent work arrives after approval; it can only start on day 2, after the frozen
    # period. It is CRITICAL so the possession pass (which may drop low-value work when the
    # planner allows work slack) cannot leave it out.
    template = next(t for t in state.tasks if t.task_id == "TASK-ENG-006")
    state.tasks.append(template.model_copy(update={
        "task_id": NEW_TASK,
        "earliest_start": approved.plan_start + timedelta(days=2, hours=12),
        "precedence": [], "incompatible_tasks": [],
        "severity": Severity.CRITICAL,
        "priority_band": PriorityBand.CRITICAL,
        "priority_score": 99.0,
    }))

    rolled = PlanService.generate_optimized_plan(
        PlanGenerateRequest(horizon="WEEKLY", objective_profile=profile, rolling=True)
    )
    assert rolled.plan_id == f"{approved.plan_id}-ROLL-01"
    assert rolled.status == PlanStatus.DRAFT
    assert rolled.rolled_from_plan_id == approved.plan_id
    assert rolled.plan_start == approved.plan_start
    assert rolled.frozen_until == approved.plan_start + timedelta(days=2)

    blocks = _blocks_by_id(state)
    expected_frozen = sorted(
        b.block_id for b in state.blocks
        if approved.plan_start <= b.start_time < rolled.frozen_until and b.end_time <= rolled.horizon_end
    )
    assert rolled.frozen_block_ids == expected_frozen
    assert expected_frozen and all(not b.endswith("-D3") for b in expected_frozen)

    # Frozen blocks: same tasks, same task times, same possession; unused ones still unused.
    stored = state.get_plan_by_id(rolled.plan_id)
    assert _frozen_content(stored, expected_frozen) == _frozen_content(source, expected_frozen)
    assert any(tasks for tasks, _ in _frozen_content(source, expected_frozen).values())

    # The rest was re-optimised: the new task is placed after the frozen period, in the week.
    placed = {st.task_id: st.block_id for st in rolled.scheduled_tasks}
    assert placed.get(NEW_TASK, "").endswith("-D3")
    for b_id in set(placed.values()) - set(expected_frozen):
        assert blocks[b_id].start_time >= rolled.frozen_until
        assert blocks[b_id].end_time <= rolled.horizon_end

    # It is the active plan; the approved plan is untouched apart from its audit log.
    assert state.optimized_plan.plan_id == rolled.plan_id
    assert source.status == PlanStatus.APPROVED
    assert source.audit_log[-1].action == "ROLLING_REPLAN"
    assert stored.audit_log[-1].action == "CREATED_BY_ROLLING_REPLAN"


def test_rolling_with_zero_freeze_days_freezes_nothing(state):
    approved = PlanService.generate_optimized_plan(PlanGenerateRequest(objective_profile="fixed_windows"))
    _approve(approved.plan_id)
    rolled = PlanService.generate_optimized_plan(
        PlanGenerateRequest(rolling=True, freeze_days=0, objective_profile="fixed_windows")
    )
    assert rolled.frozen_block_ids == []
    assert rolled.frozen_until == rolled.plan_start


def test_rolling_needs_an_approved_plan(state):
    with pytest.raises(PlanServiceError) as exc:
        PlanService.generate_optimized_plan(PlanGenerateRequest(rolling=True))
    assert exc.value.status_code == 409

    draft = PlanService.generate_optimized_plan(PlanGenerateRequest(objective_profile="fixed_windows"))
    with pytest.raises(PlanServiceError) as exc:
        PlanService.generate_optimized_plan(PlanGenerateRequest(rolling=True, source_plan_id=draft.plan_id))
    assert exc.value.status_code == 409

    with pytest.raises(PlanServiceError) as exc:
        PlanService.generate_optimized_plan(PlanGenerateRequest(rolling=True, source_plan_id="PLAN-NOPE"))
    assert exc.value.status_code == 404


def test_rolling_rejects_freeze_longer_than_horizon_and_moved_start(state):
    approved = PlanService.generate_optimized_plan(PlanGenerateRequest(objective_profile="fixed_windows"))
    _approve(approved.plan_id)
    with pytest.raises(PlanServiceError) as exc:
        PlanService.generate_optimized_plan(PlanGenerateRequest(rolling=True, freeze_days=8))
    assert exc.value.status_code == 422
    with pytest.raises(PlanServiceError) as exc:
        PlanService.generate_optimized_plan(PlanGenerateRequest(
            rolling=True, plan_start=approved.plan_start + timedelta(days=1),
        ))
    assert exc.value.status_code == 422


def test_review_edits_cannot_touch_frozen_blocks_or_leave_the_horizon(state):
    approved = PlanService.generate_optimized_plan(PlanGenerateRequest(objective_profile="fixed_windows"))
    _approve(approved.plan_id)
    rolled = PlanService.generate_optimized_plan(
        PlanGenerateRequest(objective_profile="fixed_windows", rolling=True)
    )
    frozen = set(rolled.frozen_block_ids)
    frozen_task = next(st for st in rolled.scheduled_tasks if st.block_id in frozen)
    movable = next((st for st in rolled.scheduled_tasks if st.block_id not in frozen), None)

    # A frozen task cannot leave its block.
    target = next(b for b in rolled.blocks_used if b not in frozen)
    with pytest.raises(PlanReviewError) as exc:
        PlanReviewService.move(rolled.plan_id, frozen_task.task_id, target, "planner")
    assert any(r.startswith("TASK_FROZEN") for r in exc.value.reasons)

    # Nothing can move into a frozen block, and nothing can go outside the week.
    if movable is not None:
        with pytest.raises(PlanReviewError) as exc:
            PlanReviewService.move(rolled.plan_id, movable.task_id, frozen_task.block_id, "planner")
        assert any(r.startswith("FROZEN_BLOCK") for r in exc.value.reasons)
        outside = movable.block_id.replace("-D3", "-D10")
        with pytest.raises(PlanReviewError) as exc:
            PlanReviewService.move(rolled.plan_id, movable.task_id, outside, "planner")
        assert any(r.startswith("OUTSIDE_HORIZON") for r in exc.value.reasons)


def test_reoptimising_a_rolling_plan_keeps_frozen_blocks(state):
    approved = PlanService.generate_optimized_plan(PlanGenerateRequest())
    _approve(approved.plan_id)
    rolled = PlanService.generate_optimized_plan(PlanGenerateRequest(rolling=True))
    reopt = PlanReviewService.reoptimize(rolled.plan_id, "planner")
    frozen = rolled.frozen_block_ids
    assert reopt.frozen_block_ids == frozen
    assert reopt.plan_start == rolled.plan_start and reopt.horizon_end == rolled.horizon_end
    assert _frozen_content(state.get_plan_by_id(reopt.plan_id), frozen) == _frozen_content(
        state.get_plan_by_id(approved.plan_id), frozen
    )
    assert not any(b.endswith("-D10") for b in reopt.blocks_used)
