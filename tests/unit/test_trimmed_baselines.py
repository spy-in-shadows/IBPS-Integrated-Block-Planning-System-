"""
P27: greedy baselines with trimmed possessions (app.optimization.baseline.trim_possessions).

Flexible IBPS ends a possession when its work is done, so its possession saving is only
claimed against baselines that do the same. A trimmed baseline places exactly the same
tasks as the whole-window baseline; each used block is then possessed from its first task
start to its last task end, snapped out to the 15-minute grid, at least 1 h, inside a
traffic gap. No CP-SAT solve here. All data is synthetic.
"""

from datetime import datetime, timedelta

import pytest

from app.domain.lines import line_share

from app.benchmark import scenario_data, scenario_seeds
from app.config import BLOCK_TIMING_TRIMMED, BlockTimingSettings
from app.data.generator import generate_full_synthetic_dataset, get_demo_fixture_data
from app.core.clock import IST
from app.domain.enums import Department, Direction, Severity, TrainType
from app.domain.models import BlockWindow, MaintenanceTask, TrainMovement
from app.metrics.evaluator import MetricsEvaluator
from app.optimization.baseline import (
    BASELINE_STRATEGIES,
    BaselineScheduler,
    solve_all_baselines,
    trim_possessions,
    trimmed_interval,
)
from app.optimization.traffic_gaps import build_block_slot_grid, corridor_traffic_gaps

T0 = datetime(2026, 12, 1, 0, 0, tzinfo=IST)


def _datasets():
    tasks, blocks, trains, goods, _ = get_demo_fixture_data()
    yield "demo_fixture", (tasks, blocks, trains, goods)
    yield "full_dataset", tuple(generate_full_synthetic_dataset(seed=42)[:4])
    for family in ("loose", "tight"):
        for seed in scenario_seeds(42, 2):
            yield f"{family}_{seed}", scenario_data(family, seed)


DATASETS = dict(_datasets())


def _on_grid(dt: datetime, slot_minutes: int = 15) -> bool:
    return dt.second == 0 and dt.microsecond == 0 and (dt.hour * 60 + dt.minute) % slot_minutes == 0


@pytest.mark.parametrize("name", list(DATASETS))
def test_trimmed_possession_covers_its_tasks_lies_in_a_traffic_gap_and_is_never_longer_than_the_window(name):
    tasks, blocks, trains, goods = DATASETS[name]
    timing = BlockTimingSettings()
    block_map = {b.block_id: b for b in blocks}
    gaps = corridor_traffic_gaps(blocks, trains)
    for strategy, whole in solve_all_baselines(tasks, blocks, trains, goods).items():
        trimmed = trim_possessions(whole, blocks, trains, timing)
        assert trimmed.block_timing == BLOCK_TIMING_TRIMMED
        # Placement unchanged: same tasks, same blocks, same times.
        assert trimmed.scheduled_tasks == whole.scheduled_tasks
        assert trimmed.objective_breakdown["trimmed_fallback_blocks"] == 0, (name, strategy)
        used = {st.block_id for st in whole.scheduled_tasks}
        assert set(trimmed.block_windows) == used
        for block_id in used:
            block = block_map[block_id]
            chosen = trimmed.block_windows[block_id]
            in_block = [st for st in whole.scheduled_tasks if st.block_id == block_id]
            # Covers every task in the block.
            assert chosen.start_time <= min(st.scheduled_start for st in in_block), (name, strategy, block_id)
            assert chosen.end_time >= max(st.scheduled_end for st in in_block), (name, strategy, block_id)
            # Inside one traffic gap of the block (no premium train), so inside the window.
            grid = build_block_slot_grid(block, trains, [], gaps, timing.slot_minutes, timing.min_block_minutes)
            assert any(gs <= chosen.start_time and chosen.end_time <= ge for gs, ge in grid.gap_windows()), (
                name, strategy, block_id)
            assert block.start_time <= chosen.start_time < chosen.end_time <= block.end_time
            assert chosen.end_time - chosen.start_time <= block.end_time - block.start_time
            # 15-minute grid, at least 1 h.
            assert _on_grid(chosen.start_time) and _on_grid(chosen.end_time)
            assert chosen.end_time - chosen.start_time >= timedelta(minutes=timing.min_block_minutes)
            assert not any(
                t.corridor_id == block.corridor_id and t.operational_priority == 1
                and max(t.start_time, chosen.start_time) < min(t.end_time, chosen.end_time)
                for t in trains
            )


@pytest.mark.parametrize("name", ["demo_fixture", "full_dataset"])
def test_trimming_never_adds_possession_hours_or_train_conflicts(name):
    tasks, blocks, trains, goods = DATASETS[name]
    evaluator = MetricsEvaluator(tasks, blocks, trains, goods)
    for whole in solve_all_baselines(tasks, blocks, trains, goods).values():
        m_whole = evaluator.evaluate_plan(whole).model_copy()
        m_trim = evaluator.evaluate_plan(trim_possessions(whole, blocks, trains))
        assert m_trim.total_block_hours <= m_whole.total_block_hours
        assert m_trim.train_conflicts_count <= m_whole.train_conflicts_count
        assert m_trim.track_availability_pct >= m_whole.track_availability_pct
        # Work KPIs depend only on placement, which trimming does not change.
        assert m_trim.scheduled_tasks_count == m_whole.scheduled_tasks_count
        assert m_trim.critical_tasks_completed == m_whole.critical_tasks_completed
        assert m_trim.priority_score_completion_pct == m_whole.priority_score_completion_pct
        assert m_trim.multi_department_clubbed_blocks_count == m_whole.multi_department_clubbed_blocks_count
        assert m_trim.deferred_risk_pct == m_whole.deferred_risk_pct


def test_trimmed_block_hours_are_the_sum_of_the_trimmed_possessions():
    tasks, blocks, trains, goods = DATASETS["demo_fixture"]
    whole = BaselineScheduler(tasks, blocks, trains, goods).solve()
    trimmed = trim_possessions(whole, blocks, trains)
    metrics = MetricsEvaluator(tasks, blocks, trains, goods).evaluate_plan(trimmed)
    lines = {b.block_id: b.line for b in blocks}
    # Line-weighted (P29): a single-line possession counts half the corridor.
    # The evaluator rounds to 2 decimals (half a 15-min slot is 0.125 h).
    assert metrics.total_block_hours == round(
        sum(w.duration_hours * line_share(lines[b_id]) for b_id, w in trimmed.block_windows.items()), 2
    )


def _gap(h0, h1):
    return [(T0 + timedelta(hours=h0), T0 + timedelta(hours=h1))]


def test_trimmed_interval_snaps_out_to_the_grid():
    span = (T0 + timedelta(hours=1, minutes=7), T0 + timedelta(hours=2, minutes=31))
    assert trimmed_interval(span, _gap(0, 6), 60, 15) == (T0 + timedelta(hours=1), T0 + timedelta(hours=2, minutes=45))


def test_trimmed_interval_lengthens_a_short_span_to_one_hour():
    span = (T0 + timedelta(hours=2), T0 + timedelta(hours=2, minutes=20))
    assert trimmed_interval(span, _gap(0, 6), 60, 15) == (T0 + timedelta(hours=2), T0 + timedelta(hours=3))


def test_trimmed_interval_lengthens_backwards_at_the_end_of_a_gap():
    span = (T0 + timedelta(hours=5, minutes=30), T0 + timedelta(hours=5, minutes=50))
    assert trimmed_interval(span, _gap(0, 6), 60, 15) == (T0 + timedelta(hours=5), T0 + timedelta(hours=6))


def test_trimmed_interval_is_none_when_no_gap_holds_the_tasks():
    span = (T0 + timedelta(hours=2), T0 + timedelta(hours=4))
    gaps = _gap(0, 3) + _gap(3.5, 6)  # a premium train runs 03:00-03:30
    assert trimmed_interval(span, gaps, 60, 15) is None
    assert trimmed_interval(span, [], 60, 15) is None


def _block(block_id, start, end):
    return BlockWindow(
        block_id=block_id, corridor_id="KYN-PUN", start_time=start, end_time=end,
        available_capacity=4, resource_capacity=10, permitted_departments=[Department.ENGINEERING],
    )


def _task(task_id, minutes=30):
    return MaintenanceTask(
        task_id=task_id, department=Department.ENGINEERING, asset_id=f"AST-{task_id}", asset_type="RAIL",
        corridor_id="KYN-PUN", location="KM 10", defect_type="WEAR", severity=Severity.MINOR,
        criticality=50.0, safety_risk=50.0, estimated_duration_min=minutes, crew_required=1,
        earliest_start=T0, deadline=T0 + timedelta(days=3),
    )


def test_baseline_block_with_a_premium_train_outside_its_tasks_is_trimmed_around_the_train():
    # The greedy baseline cannot use a window with a premium train in it (fixed-mode candidate
    # check), so put the train just after the window: the gap still ends at the window end.
    block = _block("B1", T0 + timedelta(hours=1), T0 + timedelta(hours=5))
    train = TrainMovement(
        train_id="P1", corridor_id="KYN-PUN", train_type=TrainType.VANDE_BHARAT, direction=Direction.UP,
        start_time=T0 + timedelta(hours=5), end_time=T0 + timedelta(hours=6),
        operational_priority=1, disruption_penalty=100.0,
    )
    plan = BaselineScheduler([_task("T1", 20)], [block], [train], []).solve()
    assert [st.block_id for st in plan.scheduled_tasks] == ["B1"]
    chosen = trim_possessions(plan, [block], [train]).block_windows["B1"]
    assert (chosen.start_time, chosen.end_time) == (T0 + timedelta(hours=1), T0 + timedelta(hours=2))


def test_block_off_the_grid_or_shorter_than_an_hour_keeps_its_whole_window():
    # 40-minute window: no gap of at least 1 h, so no trimmed possession exists.
    short = _block("B1", T0 + timedelta(hours=1), T0 + timedelta(hours=1, minutes=40))
    plan = BaselineScheduler([_task("T1", 30)], [short], [], []).solve()
    assert len(plan.scheduled_tasks) == 1
    trimmed = trim_possessions(plan, [short], [])
    chosen = trimmed.block_windows["B1"]
    assert (chosen.start_time, chosen.end_time) == (short.start_time, short.end_time)
    assert trimmed.objective_breakdown["trimmed_fallback_blocks"] == 1


def test_trim_leaves_the_original_plan_alone():
    tasks, blocks, trains, goods = DATASETS["demo_fixture"]
    whole = BaselineScheduler(tasks, blocks, trains, goods).solve()
    before = whole.model_dump()
    trim_possessions(whole, blocks, trains)
    assert whole.model_dump() == before
    assert whole.block_windows == {}


@pytest.mark.parametrize("strategy", BASELINE_STRATEGIES)
def test_trimmed_plan_id_and_warning(strategy):
    tasks, blocks, trains, goods = DATASETS["demo_fixture"]
    whole = BaselineScheduler(tasks, blocks, trains, goods, strategy=strategy).solve()
    trimmed = trim_possessions(whole, blocks, trains)
    assert trimmed.plan_id == f"{whole.plan_id}-TRIM"
    assert any("trimmed" in w for w in trimmed.warnings)
