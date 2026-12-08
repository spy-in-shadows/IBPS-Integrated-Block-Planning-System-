"""
End-to-End Integration Test for IBPS Demo Fixture.
Verifies that all 12 SIH demo story elements function properly end-to-end.
"""

from app.domain.models import MaintenanceTask
from app.domain.enums import Department, Direction, Line, PriorityBand, Severity, SolverStatus
from app.domain.lines import block_covers, train_hits_block
from app.optimization.baseline import BASELINE_STRATEGIES, BaselineScheduler
from app.optimization.optimizer import BlockPlanOptimizer
from app.metrics.evaluator import MetricsEvaluator
import pytest

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial


def test_end_to_end_demo_story(demo_fixture):
    tasks = demo_fixture["tasks"]
    blocks = demo_fixture["blocks"]
    trains = demo_fixture["trains"]
    goods = demo_fixture["goods"]
    emergency = demo_fixture["emergency_task"]

    # 1, 2, 3, 4: Tasks across 3 depts on the fixture's two corridors
    depts = {t.department for t in tasks}
    corridors = {t.corridor_id for t in tasks}
    assert depts == {Department.ENGINEERING, Department.S_AND_T, Department.TRD}
    assert corridors == {"CSTM-KYN", "KYN-PUN"}

    # Instantiate Optimizer
    optimizer = BlockPlanOptimizer(tasks, blocks, trains, goods)
    opt_plan = optimizer.solve(enable_objective=True)

    assert opt_plan.solver_status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)

    evaluator = MetricsEvaluator(tasks, blocks, trains, goods)
    metrics = evaluator.evaluate_plan(opt_plan)

    scheduled_map = {st.task_id: st for st in opt_plan.scheduled_tasks}

    # 5. Cross-department clubbing occurred
    assert metrics.multi_department_clubbed_blocks_count >= 1

    # KYN-PUN's windows are its timetable's gaps (P30): the KYN-KJT timetable never has
    # both lines clear for an hour, so there is no full traffic block, and the power-block
    # work there (TRD on BOTH lines: the section's OHE is common) cannot be done this week
    # by any planner. Until P29, S&T and TRD shared a BOTH block at KM 100-110.
    kp_blocks = [b for b in blocks if b.corridor_id == "KYN-PUN"]
    assert kp_blocks and all(b.line != Line.BOTH for b in kp_blocks)
    assert optimizer.task_map["TASK-TRD-001"].line == Line.BOTH
    baseline_plans = [BaselineScheduler(tasks, blocks, trains, goods, strategy=s).solve() for s in BASELINE_STRATEGIES]
    for task_id in ("TASK-TRD-001", "TASK-TRD-002", "TASK-TRD-005", "TASK-TRD-008"):
        assert task_id not in scheduled_map
        assert all(task_id in p.unscheduled_tasks for p in baseline_plans), task_id
    # No KYN-PUN window has a train on its line (the rule keeps a 10-minute clearance).
    for b in kp_blocks:
        assert not any(train_hits_block(t, b) and t.start_time < b.end_time and t.end_time > b.start_time for t in trains), b.block_id

    # The narrow-window critical point machine: the siloed baseline gives night 4 to the
    # rail renewal and misses it; the optimiser does it on night 4.
    siloed = BaselineScheduler(tasks, blocks, trains, goods).solve()
    assert "TASK-SNT-009" in siloed.unscheduled_tasks
    assert scheduled_map["TASK-SNT-009"].block_id == "BLK-CK-NIGHT-04-UP"

    # 6. Safety-critical defects: every one that some window can hold is scheduled. The
    # rail fracture TASK-ENG-001 (150 min, UP line, first two days) and the weld TASK-ENG-011
    # (120 min, UP line) are longer than any KYN-PUN UP-line gap (at most 1.25 h), so no
    # planner can do them in this week (P30; before P30 IBPS scheduled TASK-ENG-001).
    candidates = optimizer.candidate_model
    for task in tasks:
        if task.priority_band == PriorityBand.CRITICAL:
            feasible = any(candidates.evaluate_pair(task, b).feasible for b in blocks)
            assert (task.task_id in scheduled_map) == feasible, task.task_id
    assert "TASK-ENG-001" not in scheduled_map and "TASK-ENG-011" not in scheduled_map

    # 7. Lines (P29): every task is in a block that takes its line, and a train counts
    # against a block only on the block's line (or BOTH).
    for st in opt_plan.scheduled_tasks:
        assert block_covers(optimizer.block_map[st.block_id].line, optimizer.task_map[st.task_id].line)
    up_trains = [t for t in trains if t.corridor_id == "KYN-PUN" and t.direction == Direction.UP]
    dn_block = next(b for b in kp_blocks if b.line == Line.DN)
    assert up_trains and not any(train_hits_block(t, dn_block) for t in up_trains)

    # 8. Resource bottleneck enforced in every used block: crew working at a time <= the
    # block's crew capacity. Tasks may run one after another, so check at every task start.
    for b_id in opt_plan.blocks_used:
        in_block = [st for st in opt_plan.scheduled_tasks if st.block_id == b_id]
        for st in in_block:
            working = [o for o in in_block if o.scheduled_start <= st.scheduled_start < o.scheduled_end]
            crew = sum(optimizer.task_map[o.task_id].crew_required for o in working)
            assert crew <= optimizer.block_map[b_id].resource_capacity, b_id

    # 9. Precedence preserved: TASK-ENG-004 depends on TASK-TRD-002
    if "TASK-ENG-004" in scheduled_map:
        assert "TASK-TRD-002" in scheduled_map
        st_a = scheduled_map["TASK-TRD-002"]
        st_b = scheduled_map["TASK-ENG-004"]
        block_a = optimizer.block_map[st_a.block_id]
        block_b = optimizer.block_map[st_b.block_id]
        assert block_a.end_time <= block_b.start_time

    # 10. Incompatible tasks mutual exclusion enforced
    if "TASK-ENG-HEAVY-009" in scheduled_map and "TASK-TRD-INCOMP-009" in scheduled_map:
        assert scheduled_map["TASK-ENG-HEAVY-009"].block_id != scheduled_map["TASK-TRD-INCOMP-009"].block_id

    # 11. What-If Emergency Task Re-planning
    tasks_with_emergency = tasks + [emergency]
    replan_optimizer = BlockPlanOptimizer(tasks_with_emergency, blocks, trains, goods)
    
    # Soft pinning current assignments
    pinned = {st.task_id: st.block_id for st in opt_plan.scheduled_tasks}
    replan = replan_optimizer.solve(enable_objective=True, pinned_assignments=pinned)

    assert replan.solver_status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)
    replan_scheduled = {st.task_id: st for st in replan.scheduled_tasks}
    # The fixture's emergency (a 120-minute rail repair on KYN-PUN by the end of day 1) is
    # longer than any KYN-PUN timetable gap (UP at most 1.25 h, DN 1.5 h), so since P30 the
    # re-plan cannot place it: it is reported unscheduled and nothing else is displaced.
    assert not any(replan_optimizer.candidate_model.evaluate_pair(emergency, b).feasible for b in blocks)
    assert emergency.task_id not in replan_scheduled
    assert emergency.task_id in replan.unscheduled_tasks

    # Verify structured replan diff output
    diff = replan_optimizer.compute_replan_diff(opt_plan, replan, emergency_task_id=emergency.task_id)
    assert not any(tc.task_id == emergency.task_id for tc in diff.tasks_added)
    assert diff.tasks_displaced == []
