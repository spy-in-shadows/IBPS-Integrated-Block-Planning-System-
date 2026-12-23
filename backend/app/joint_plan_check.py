"""
Does the joint weekly plan do the same work with less closure than departments planning alone?

Repeats the Durg-Nagpur week with other made-up job lists (the real windows stay the same)
and compares IBPS with today's method on each. Two limits were set before the first run:

1. No urgent work is lost: IBPS plans at least as many critical jobs.
2. Same work, less closure: IBPS does at least as many jobs with at least 15% fewer block-hours.

"Today's method" is the siloed baseline with trimmed possessions: Engineering, S&T and TRD
plan one after another, each job goes into the first window where it fits, jobs that land in
the same window share the block, and a block ends when its last job ends.

Weeks are solved one at a time with the app's own solver settings. Do not run them side by
side: solves that share the CPU stop at the time limit with clearly worse plans.

Usage (from backend/): python -m app.joint_plan_check --seeds 20   (about a minute a week)
"""

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

from app.config import AppConfig
from app.data.durg_nagpur import JOB_COUNT, get_durg_nagpur_data
from app.metrics.evaluator import MetricsEvaluator
from app.optimization.baseline import BaselineScheduler, trim_possessions
from app.optimization.optimizer import BlockPlanOptimizer

RESULT_PATH = Path(__file__).resolve().parents[2] / "results" / "joint_plan_check.json"
MIN_HOURS_SAVED_PCT = 15.0


def check_seed(seed: int) -> Dict[str, Any]:
    """Plan one made-up week both ways."""
    jobs, blocks, resources = get_durg_nagpur_data(seed)
    evaluator = MetricsEvaluator(jobs, blocks, [], [])
    today = trim_possessions(BaselineScheduler(jobs, blocks, [], [], resources=resources).solve(), blocks, [])
    ibps = BlockPlanOptimizer(jobs, blocks, [], [], config=AppConfig(), resources=resources).solve()
    row: Dict[str, Any] = {"seed": seed, "jobs": len(jobs), "solver_status": ibps.solver_status.value,
                           "optimality_gap_pct": ibps.optimality_gap_pct}
    for name, plan in (("today", today), ("ibps", ibps)):
        metrics = evaluator.evaluate_plan(plan)
        row[name] = {
            "jobs_planned": metrics.scheduled_tasks_count,
            "critical_planned": metrics.critical_tasks_completed,
            "blocks": metrics.blocks_used_count,
            "joint_blocks": metrics.multi_department_clubbed_blocks_count,
            "block_hours": round(metrics.total_block_hours, 2),
        }
    row["critical_total"] = metrics.total_critical_tasks
    row["hours_saved_pct"] = round(100 * (1 - row["ibps"]["block_hours"] / row["today"]["block_hours"]), 1)
    row["no_urgent_work_lost"] = row["ibps"]["critical_planned"] >= row["today"]["critical_planned"]
    row["same_work_less_closure"] = (
        row["ibps"]["jobs_planned"] >= row["today"]["jobs_planned"] and row["hours_saved_pct"] >= MIN_HOURS_SAVED_PCT
    )
    return row


def summarise(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    saved = [r["hours_saved_pct"] for r in rows]
    return {
        "weeks": len(rows),
        "no_urgent_work_lost": sum(r["no_urgent_work_lost"] for r in rows),
        "same_work_less_closure": sum(r["same_work_less_closure"] for r in rows),
        "hours_saved_pct": {
            "mean": round(sum(saved) / len(saved), 1), "min": min(saved), "max": max(saved),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seeds", type=int, default=20, help="number of made-up weeks (seeds 1..N)")
    args = parser.parse_args()
    rows = []
    for seed in range(1, args.seeds + 1):
        rows.append(check_seed(seed))
        print(json.dumps(rows[-1]), flush=True)
    result = {
        "note": f"Real 2022-23 windows, {JOB_COUNT} made-up jobs per week. Limits set before the first run.",
        "min_hours_saved_pct": MIN_HOURS_SAVED_PCT,
        "summary": summarise(rows),
        "weeks": rows,
    }
    RESULT_PATH.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()
