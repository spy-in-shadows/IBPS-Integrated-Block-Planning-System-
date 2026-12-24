"""
Does the joint weekly plan do the same work with less closure than departments planning alone?

Repeats the Durg-Nagpur week with other made-up job lists (the real windows stay the same)
and compares IBPS with today's method on each. Two limits were set before the first run:

1. No urgent work is lost: IBPS plans at least as many critical jobs.
2. Same work, less closure: IBPS does at least as many jobs with at least 15% fewer block-hours.

"Today's method" is the siloed baseline with trimmed possessions: Engineering, S&T and TRD
plan one after another, each job goes into the first window where it fits, jobs that land in
the same window share the block, and a block ends when its last job ends.

That is generous to today's method: about 23% of its blocks are shared, while the national
auditor found 2.2% in 11 zones in March 2019 (CAG Report 22 of 2021, chapter 2, para
2.1.8.5). So each week is also compared with departments that never share a block. This
second comparison was added after the first one missed limit 2. Report both together.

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
    today, never_share = (
        trim_possessions(
            BaselineScheduler(jobs, blocks, [], [], resources=resources, share_between_departments=share).solve(),
            blocks, [],
        )
        for share in (True, False)
    )
    ibps = BlockPlanOptimizer(jobs, blocks, [], [], config=AppConfig(), resources=resources).solve()
    row: Dict[str, Any] = {"seed": seed, "jobs": len(jobs), "solver_status": ibps.solver_status.value,
                           "optimality_gap_pct": ibps.optimality_gap_pct}
    for name, plan in (("today", today), ("never_share", never_share), ("ibps", ibps)):
        metrics = evaluator.evaluate_plan(plan)
        row[name] = {
            "jobs_planned": metrics.scheduled_tasks_count,
            "critical_planned": metrics.critical_tasks_completed,
            "blocks": metrics.blocks_used_count,
            "joint_blocks": metrics.multi_department_clubbed_blocks_count,
            "block_hours": round(metrics.total_block_hours, 2),
        }
    row["critical_total"] = metrics.total_critical_tasks
    row["against_today"] = compare(row["ibps"], row["today"])
    row["against_never_share"] = compare(row["ibps"], row["never_share"])
    return row


def compare(ibps: Dict[str, Any], other: Dict[str, Any]) -> Dict[str, Any]:
    """The two limits of the module docstring, for one week against one version of today's method."""
    saved = round(100 * (1 - ibps["block_hours"] / other["block_hours"]), 1)
    return {
        "hours_saved_pct": saved,
        "no_urgent_work_lost": ibps["critical_planned"] >= other["critical_planned"],
        "same_work_less_closure": ibps["jobs_planned"] >= other["jobs_planned"] and saved >= MIN_HOURS_SAVED_PCT,
    }


def summarise(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Weeks that meet each limit and the spread of the saving, for one comparison."""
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
        "note": f"Real 2022-23 windows, {JOB_COUNT} made-up jobs per week. Limits set before the first run. "
                "The never-share comparison was added after the first run.",
        "min_hours_saved_pct": MIN_HOURS_SAVED_PCT,
        "summary": {key: summarise([r[key] for r in rows]) for key in ("against_today", "against_never_share")},
        "weeks": rows,
    }
    RESULT_PATH.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()
