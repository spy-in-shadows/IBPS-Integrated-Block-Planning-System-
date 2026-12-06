"""
Block Opportunity / Candidate Generation Model.
Evaluates feasibility for every (task, block) pair across physical, temporal,
departmental, safety, and operational constraints.
Provides structured reasons for feasibility or rejection to explain decisions.
"""

from typing import List, Dict, Tuple
from datetime import datetime

from app.domain.models import (
    MaintenanceTask,
    BlockWindow,
    TrainMovement,
    GoodsForecast,
    CandidateEvaluation,
)
from app.domain.enums import Department, Line, TrafficDensity
from app.domain.lines import block_covers, train_hits_block


class CandidateModel:
    """Evaluates task-to-block feasibility and generates structured candidate pairings."""

    def __init__(
        self,
        tasks: List[MaintenanceTask],
        blocks: List[BlockWindow],
        trains: List[TrainMovement],
        goods: List[GoodsForecast],
    ):
        self.tasks = {t.task_id: t for t in tasks}
        self.blocks = {b.block_id: b for b in blocks}
        self.trains = trains
        self.goods = goods
        # The hard-train-conflict check depends only on the block, but evaluate_pair runs
        # it for every (task, block) pair. Cache it per block window (keyed on the fields
        # it reads) so the train scan runs once per block instead of once per pair.
        self._train_conflict_cache: Dict[Tuple[str, str, Line, datetime, datetime], Tuple[bool, List[str]]] = {}

    def has_hard_train_conflict(self, block: BlockWindow) -> Tuple[bool, List[str]]:
        """
        Detects if block overlaps with a Priority-1 train (Vande Bharat / Rajdhani)
        which forbids heavy possession unless rerouted. Only trains on a line the block
        takes count (P29): an UP train does not conflict with a DN-only block.
        """
        cache_key = (block.block_id, block.corridor_id, block.line, block.start_time, block.end_time)
        cached = self._train_conflict_cache.get(cache_key)
        if cached is not None:
            return (cached[0], list(cached[1]))

        conflicts = []
        for trn in self.trains:
            if train_hits_block(trn, block):
                # Check time overlap
                if max(block.start_time, trn.start_time) < min(block.end_time, trn.end_time):
                    if trn.operational_priority == 1:
                        conflicts.append(
                            f"TRAIN_CONFLICT: Premium train {trn.train_id} ({trn.train_type.value}) operating {trn.start_time.strftime('%H:%M')}-{trn.end_time.strftime('%H:%M')}"
                        )
        self._train_conflict_cache[cache_key] = (len(conflicts) > 0, list(conflicts))
        return (len(conflicts) > 0, conflicts)

    def evaluate_pair(self, task: MaintenanceTask, block: BlockWindow) -> CandidateEvaluation:
        """Evaluates feasibility of assigning a specific task to a specific block."""
        reasons: List[str] = []
        is_feasible = True

        # 1. Corridor match
        if task.corridor_id != block.corridor_id:
            is_feasible = False
            reasons.append(f"CORRIDOR_MISMATCH: Task corridor '{task.corridor_id}' != Block corridor '{block.corridor_id}'")

        # 1b. Section match: a block limited to some sections only serves work in them.
        # Tasks with no known section are not rejected here.
        if block.section_ids and task.section_id and task.section_id not in block.section_ids:
            is_feasible = False
            reasons.append(
                f"SECTION_MISMATCH: Task section '{task.section_id}' is outside block sections {block.section_ids}"
            )

        # 1c. Line (P29): the block must take the line the work is on (BOTH covers both).
        if not block_covers(block.line, task.line):
            is_feasible = False
            reasons.append(
                f"LINE_MISMATCH: Task work is on line {task.line.value if task.line else 'any'}, "
                f"block '{block.block_id}' takes line {block.line.value}"
            )

        # 2. Department permission
        if task.department not in block.permitted_departments:
            is_feasible = False
            reasons.append(f"DEPARTMENT_NOT_PERMITTED: Department '{task.department.value}' not allowed in block '{block.block_id}'")

        # 3. Duration fit
        if task.estimated_duration_min > block.duration_minutes:
            is_feasible = False
            reasons.append(f"DURATION_EXCEEDED: Task requires {task.estimated_duration_min} min, block is {block.duration_minutes} min")

        # 4. Time bounds (Earliest start & Deadline)
        if block.start_time < task.earliest_start:
            is_feasible = False
            reasons.append(f"EARLY_START_VIOLATION: Block starts {block.start_time} before task earliest {task.earliest_start}")
        
        if block.end_time > task.deadline:
            is_feasible = False
            reasons.append(f"DEADLINE_EXCEEDED: Block ends {block.end_time} after task deadline {task.deadline}")

        # 5. Resource / Crew fit (individual task vs block capacity)
        if task.crew_required > block.resource_capacity:
            is_feasible = False
            reasons.append(f"INSUFFICIENT_CREW_CAPACITY: Task needs {task.crew_required} crew, block max is {block.resource_capacity}")

        # 6. Safety requirement check
        # TRD OHE work typically requires POWER_BLOCK_AVAILABLE
        if task.department == Department.TRD and "POWER_BLOCK_AVAILABLE" not in block.safety_constraints:
            is_feasible = False
            reasons.append("SAFETY_CONSTRAINT_MISSING: TRD task requires 'POWER_BLOCK_AVAILABLE'")

        # 7. Operational Train conflicts
        has_train_conflict, train_reasons = self.has_hard_train_conflict(block)
        if has_train_conflict:
            is_feasible = False
            reasons.extend(train_reasons)

        if is_feasible:
            reasons.append("FEASIBLE_CANDIDATE: All physical, temporal, safety and operational checks passed.")

        return CandidateEvaluation(
            task_id=task.task_id,
            block_id=block.block_id,
            feasible=is_feasible,
            reasons=reasons,
        )

    def evaluate_all(self) -> Dict[Tuple[str, str], CandidateEvaluation]:
        """Evaluates all (task, block) combinations."""
        candidates = {}
        for t_id, task in self.tasks.items():
            for b_id, block in self.blocks.items():
                candidates[(t_id, b_id)] = self.evaluate_pair(task, block)
        return candidates

    def get_feasible_blocks_for_task(self, task_id: str) -> List[str]:
        """Returns list of feasible block IDs for a given task."""
        task = self.tasks[task_id]
        feasible = []
        for b_id, block in self.blocks.items():
            eval_res = self.evaluate_pair(task, block)
            if eval_res.feasible:
                feasible.append(b_id)
        return feasible
