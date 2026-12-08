"""
IBPS benchmark: the single source of every headline number in README.md.

Run from backend/:

    python -m app.benchmark --scenarios 100 --seed 42 [--update-readme]
    python -m app.benchmark --family tight --scenarios 100 --seed 42 [--update-readme]

Two scenario families (P26). The default "loose" family uses
app.data.generator.generate_synthetic_scenario (3 days, every task ready at the start, room
for most of the work) and writes results/benchmark.json and results/tradeoff.json. The
"tight" family uses generate_tight_scenario (7 days, 4 corridors, 1.4-1.6x more requested
crew-hours than the windows offer, ready and complete-by days inside the week, about 30% of
tasks sharing a section with another department) and writes results/benchmark_tight.json.
results/benchmark.md is always rendered from every family's JSON file that exists, and each
family's section ends with where the demo fixture sits among that family's scenarios.

For each family it generates N seeded synthetic scenarios,
runs the three greedy baselines (siloed departments, global priority-first, department
round-robin; see app.optimization.baseline) and the CP-SAT optimiser (both passes) on each,
and writes

    results/benchmark.json  - settings, per-scenario KPIs and summary statistics
    results/benchmark.md    - the markdown tables that README.md's Key Results section embeds
    results/tradeoff.json   - the work-slack trade-off points (GET /api/benchmark/tradeoff serves it)

Same work, less track (P25): IBPS also runs once per scenario in same-work mode
(work_floor="best_baseline", app.optimization.work_floor): at least the best baseline's
critical tasks, integer-scaled priority fulfilled and the critical tasks all three baselines
schedule, with the fewest block-hours. "Same work, less track" reports the hours it frees
against the strongest baseline's block-hours; the work changes are >= 0 by construction and
run_benchmark asserts it.

Work-slack trade-off: IBPS runs once per work slack in --slack (default 0,1,3,5 %). Work
slack is the share of the pass-1 objective the possession-hour pass may give up to free
track time (objective_retention_ratio = 1 - slack/100). The 0 % run is the default IBPS
that the "IBPS vs strongest baseline" tables report; the others only feed the trade-off
table. Every slack level solves the same scenarios (same seeds).

The optimiser is compared with the *strongest* baseline per KPI: in every scenario, for every
KPI, the "baseline" value is the best of the three baselines' values on that KPI (highest, or
lowest when lower is better). That is a stricter reference than any single baseline, because
the best value on one KPI and on another may come from different baselines. For every KPI it
reports the mean, the median and a 95% interval (2.5th to 97.5th percentile across scenarios)
for each baseline, the strongest baseline, the optimiser and the paired difference
(optimiser - strongest baseline), plus one "illustrative scenario" table for the hand-built
demo fixture.

Reproducibility: scenario seeds are drawn from --seed, and CP-SAT runs in deterministic
interleaved mode (SolverSettings.deterministic_search) with a time limit far above the
observed solve times, so two runs with the same arguments on the same OR-Tools version give
identical numbers. Only the timing fields (TIMING_KEYS) differ between runs.

Flexible timing against trimmed baselines (P27): --block-timing flexible runs IBPS with
block_timing="flexible" (the API default: the solver picks each possession's start and
length inside the traffic gaps) at 0 % work slack, against the same three greedy baselines
with trimmed possessions (app.optimization.baseline.trim_possessions: each used block is
possessed from its first task start to its last task end, snapped out to the 15-minute grid,
at least 1 h, inside a traffic gap; the tasks they place do not change). A baseline that
keeps every block for its whole window cannot end a possession early, so a flexible saving
measured against it would mostly be the saving from ending a block when its work is done.
Flexible passes stop at the deterministic-time budget, so the result also records solver
status counts, how each pass stopped and the optimality gaps. It writes
results/benchmark_flexible.json (FLEXIBLE_RESULT_FILES) and leaves the fixed-window
results alone; benchmark.md shows it in its "Flexible timing (trimmed baselines)" section.

--update-readme replaces the text between README_START and README_END in README.md with
results/benchmark.md, so README and benchmark output cannot drift apart
(tests/unit/test_benchmark.py checks that they match).
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import random
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from app.config import (
    BLOCK_TIMING_FIXED,
    BLOCK_TIMING_FLEXIBLE,
    MAX_WORK_SLACK_PCT,
    WORK_FLOOR_BEST_BASELINE,
    WORK_FLOOR_NONE,
    WORK_SLACK_CHOICES_PCT,
    AppConfig,
    BlockTimingSettings,
    PossessionPassSettings,
    SolverSettings,
    retention_ratio_for_slack,
)
from app.domain.lines import lines_compatible
from app.data.generator import (
    SYNTHETIC_CORRIDORS,
    demand_capacity_ratio,
    generate_synthetic_scenario,
    generate_tight_scenario,
    generate_tight_scenario_resources,
    get_demo_fixture_data,
    get_demo_fixture_resources,
    synthetic_resources,
)
from app.domain.models import BlockPlan, PlanMetrics, ResourcePools
from app.metrics.evaluator import MetricsEvaluator
from app.optimization.baseline import BASELINE_STRATEGIES, BaselineScheduler, trim_possessions
from app.optimization.optimizer import BlockPlanOptimizer
from app.optimization.work_floor import scheduled_work
from app.scoring.priority_engine import PriorityEngine

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "results"
README_PATH = REPO_ROOT / "README.md"
README_START = "<!-- BENCHMARK:START (generated by `python -m app.benchmark`; do not edit by hand) -->"
README_END = "<!-- BENCHMARK:END -->"

DEFAULT_SCENARIOS = 100
DEFAULT_SEED = 42
DEFAULT_TASKS = 60
DEFAULT_CORRIDORS = 6
DEFAULT_WORKERS = 8
DEFAULT_TIME_LIMIT_SECONDS = 120.0
# CP-SAT deterministic-time budget per pass (P26). It makes where a pass stops independent of
# machine speed and load, but with several search workers the stop point (and so a FEASIBLE
# result) can still differ slightly between runs (P26a measured this). Loose-family passes
# prove optimality at about 5-10 units; capacity-tight passes often reach the budget (about
# 25 s of wall time per pass with 8 workers).
DEFAULT_DETERMINISTIC_BUDGET = 100.0
DEFAULT_SLACKS: Tuple[float, ...] = WORK_SLACK_CHOICES_PCT
TRADEOFF_FILE = "tradeoff.json"

# Scenario families (P26). "loose": generate_synthetic_scenario (3 days, --tasks tasks on
# --corridors corridors, every task ready at the start). "tight": generate_tight_scenario
# (7 days, 4 corridors, more requested crew-hours than the windows offer, ready and
# complete-by days inside the week). Each family has its own JSON file; benchmark.md and
# the README block show every family whose file exists, LEAD_FAMILY first.
FAMILY_LOOSE = "loose"
FAMILY_TIGHT = "tight"
FAMILIES: Tuple[str, ...] = (FAMILY_LOOSE, FAMILY_TIGHT)
RESULT_FILES: Dict[str, str] = {FAMILY_LOOSE: "benchmark.json", FAMILY_TIGHT: "benchmark_tight.json"}
# --block-timing flexible (P27): IBPS flexible vs trimmed baselines, one file per family.
BLOCK_TIMING_CHOICES: Tuple[str, ...] = (BLOCK_TIMING_FIXED, BLOCK_TIMING_FLEXIBLE)
FLEXIBLE_RESULT_FILES: Dict[str, str] = {
    FAMILY_LOOSE: "benchmark_flexible.json", FAMILY_TIGHT: "benchmark_flexible_tight.json",
}
FLEXIBLE_SECTION_TITLE = "Flexible timing (trimmed baselines)"
# A pass whose deterministic time reaches this share of the budget stopped at the budget
# (CP-SAT checks the limit between work units, so it can end a hair below or above it).
BUDGET_REACHED_SHARE = 0.99
PASS_STOPS: Tuple[str, ...] = ("optimal", "budget", "time limit")
# Loose leads: every loose run is proven OPTIMAL, while tight runs stop at the deterministic
# budget (FEASIBLE), and loose was the published family before the tight results existed.
LEAD_FAMILY = FAMILY_LOOSE
SAME_WORK_LABEL = "IBPS, same work as best baseline"

# Keys whose values are wall-clock measurements and therefore differ between runs.
TIMING_KEYS = frozenset({"solve_time_s", "total_runtime_s"})

BASELINE_NAMES: Dict[str, str] = {
    "siloed": "Siloed departments",
    "priority_first": "Global priority-first",
    "round_robin": "Department round-robin",
}


@dataclass(frozen=True)
class Kpi:
    key: str
    label: str
    unit: str
    higher_is_better: bool
    decimals: int
    extract: Callable[[PlanMetrics], float]
    timing: bool = False
    count: bool = False  # whole numbers per scenario (shown without decimals for a single scenario)


# solve_time_s is filled in from a wall-clock measurement, not from PlanMetrics.
KPIS: Tuple[Kpi, ...] = (
    Kpi("critical_tasks_done", "Critical tasks done", "tasks", True, 1,
        lambda m: m.critical_tasks_completed, count=True),
    Kpi("clubbed_blocks", "Cross-department clubbed blocks", "blocks", True, 1,
        lambda m: m.multi_department_clubbed_blocks_count, count=True),
    Kpi("block_hours", "Block-hours (track possession)", "h", False, 1,
        lambda m: m.total_block_hours),
    Kpi("track_availability_pct", "Track availability", "%", True, 2,
        lambda m: m.track_availability_pct),
    Kpi("deferred_risk_pct", "Deferred maintenance risk", "%", False, 1,
        lambda m: m.deferred_risk_pct),
    Kpi("time_utilisation_pct", "Block time utilisation", "%", True, 1,
        lambda m: m.average_time_utilization_pct),
    Kpi("priority_fulfilled_pct", "Priority score fulfilled", "%", True, 1,
        lambda m: m.priority_score_completion_pct),
    Kpi("solve_time_s", "Solve time", "s", False, 3, lambda m: 0.0, timing=True),
)
KPI_BY_KEY = {k.key: k for k in KPIS}


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

def percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolation percentile (same as numpy's default), q in [0, 1]."""
    if not values:
        raise ValueError("percentile of an empty sequence")
    data = sorted(values)
    pos = (len(data) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return data[lo] + (data[hi] - data[lo]) * (pos - lo)


def summarise(values: Sequence[float]) -> Dict[str, float]:
    """Mean, median and 95% interval (2.5th-97.5th percentile) of a sample, rounded to 4 dp."""
    return {
        "mean": round(sum(values) / len(values), 4),
        "median": round(percentile(values, 0.5), 4),
        "p2_5": round(percentile(values, 0.025), 4),
        "p97_5": round(percentile(values, 0.975), 4),
    }


def strip_timings(obj: Any) -> Any:
    """Copy of a benchmark result with every timing field removed (for reproducibility checks)."""
    if isinstance(obj, dict):
        return {k: strip_timings(v) for k, v in obj.items() if k not in TIMING_KEYS}
    if isinstance(obj, list):
        return [strip_timings(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------
# Running one scenario
# ---------------------------------------------------------------------------

def benchmark_config(
    workers: int, time_limit_seconds: float, deterministic_budget: Optional[float] = DEFAULT_DETERMINISTIC_BUDGET,
    block_timing: str = BLOCK_TIMING_FIXED,
) -> AppConfig:
    """Optimiser config used by the benchmark. Explicit values, so IBPS_* env vars do not apply.

    The main tables run the fixed-window model (each used block possessed for its whole
    window). With flexible block timing the possession-hour pass on these 60-task
    scenarios does not reach a proven optimum within the per-pass limit, so it stops at
    the deterministic budget; --block-timing flexible reports those runs separately
    against trimmed baselines.
    """
    return AppConfig(
        block_timing=BlockTimingSettings(mode=block_timing),
        solver_settings=SolverSettings(
            num_search_workers=workers,
            time_limit_seconds=time_limit_seconds,
            deterministic_search=True,
            deterministic_time_limit=deterministic_budget,
        ),
        possession_pass=PossessionPassSettings(time_limit_seconds=time_limit_seconds),
    )


def _kpi_values(metrics: PlanMetrics, solve_time_s: float) -> Dict[str, float]:
    values = {k.key: round(float(k.extract(metrics)), 4) for k in KPIS if not k.timing}
    values["solve_time_s"] = round(solve_time_s, 4)
    return values


def strongest(kpi: Kpi, values: Dict[str, float]) -> Tuple[str, float]:
    """(name, value) of the best baseline on one KPI; ties go to the earliest in BASELINE_STRATEGIES."""
    best_name = None
    for name in BASELINE_STRATEGIES:
        v = values[name]
        if best_name is None or ((v > values[best_name]) if kpi.higher_is_better else (v < values[best_name])):
            best_name = name
    return best_name, values[best_name]


def slack_key(slack_pct: float) -> str:
    """JSON key of a work slack level: 0 -> '0', 2.5 -> '2.5'."""
    return f"{slack_pct:g}"


def normalise_slacks(slacks: Iterable[float]) -> Tuple[float, ...]:
    """Sorted, de-duplicated slack levels, always including the 0 % default."""
    values = sorted({float(v) for v in slacks} | {0.0})
    for v in values:
        if not 0.0 <= v <= MAX_WORK_SLACK_PCT:
            raise ValueError(f"work slack must be between 0 and {MAX_WORK_SLACK_PCT:g} %, got {v:g}")
    return tuple(values)


def _priority_points(scored, plan: BlockPlan, config: AppConfig) -> int:
    """Integer-scaled priority fulfilled (the objective's priority units) of a plan."""
    task_map = {t.task_id: t for t in scored}
    ids = [st.task_id for st in plan.scheduled_tasks]
    return scheduled_work(task_map, ids, config.objective_weights.priority_completion_multiplier)[1]


def _optimiser_run(
    scored, blocks, trains, goods, evaluator, config: AppConfig, slack_pct: float,
    work_floor: str = WORK_FLOOR_NONE, resources: Optional[ResourcePools] = None,
) -> Dict[str, Any]:
    started = time.perf_counter()
    plan: BlockPlan = BlockPlanOptimizer(scored, blocks, trains, goods, config=config, resources=resources).solve(
        objective_retention_ratio=retention_ratio_for_slack(slack_pct),
        work_floor=work_floor,
    )
    elapsed = time.perf_counter() - started
    m = evaluator.evaluate_plan(plan)
    return {
        **_kpi_values(m, elapsed),
        "tasks_scheduled": m.scheduled_tasks_count,
        "train_conflicts": m.train_conflicts_count,
        "blocks_used": m.blocks_used_count,
        "priority_points": _priority_points(scored, plan, config),
        "solver_status": plan.solver_status.value,
        "optimality_gap_pct": plan.optimality_gap_pct,
    }


SOLVED = ("OPTIMAL", "FEASIBLE")


def run_scenario(
    tasks, blocks, trains, goods, config: AppConfig, slacks: Sequence[float] = (0.0,), same_work: bool = True,
    resources: Optional[ResourcePools] = None,
) -> Dict[str, Any]:
    """Run the three baselines and the optimiser on one scenario and return their KPIs.

    "baseline" holds, per KPI, the strongest of the three baselines' values and
    "strongest_baseline" names which baseline that was. "optimiser" is IBPS at 0 % work
    slack (the default); "ibps_slack" holds IBPS at every level in `slacks` (0 included).
    "ibps_same_work" (when `same_work`) is IBPS in same-work mode, with its changes against
    the strongest baseline under "same_work_change". `resources` (crew pools and machines,
    P28) bind the baselines and IBPS alike.
    """
    scored = [t.model_copy(deep=True) for t in tasks]
    PriorityEngine(weights=config.priority_weights, thresholds=config.priority_thresholds).score_all(scored)
    evaluator = MetricsEvaluator(scored, blocks, trains, goods)

    baselines: Dict[str, Dict[str, Any]] = {}
    for strategy in BASELINE_STRATEGIES:
        started = time.perf_counter()
        plan: BlockPlan = BaselineScheduler(
            scored, blocks, trains, goods, strategy=strategy, resources=resources
        ).solve()
        elapsed = time.perf_counter() - started
        m = evaluator.evaluate_plan(plan)
        baselines[strategy] = {
            **_kpi_values(m, elapsed),
            "tasks_scheduled": m.scheduled_tasks_count,
            "train_conflicts": m.train_conflicts_count,
            "blocks_used": m.blocks_used_count,
            "priority_points": _priority_points(scored, plan, config),
        }

    by_slack = {
        slack_key(slack): _optimiser_run(
            scored, blocks, trains, goods, evaluator, config, slack, resources=resources
        )
        for slack in normalise_slacks(slacks)
    }
    default_run = by_slack[slack_key(0.0)]

    best: Dict[str, float] = {}
    best_by: Dict[str, str] = {}
    for kpi in KPIS:
        name, value = strongest(kpi, {n: b[kpi.key] for n, b in baselines.items()})
        best[kpi.key] = value
        if not kpi.timing:
            best_by[kpi.key] = name
    result = {
        "tasks": len(tasks),
        "blocks": len(blocks),
        "critical_tasks_total": m.total_critical_tasks,  # same for every plan of this scenario
        "baselines": baselines,
        "baseline": best,
        "strongest_baseline": best_by,
        "optimiser": default_run,
        "ibps_slack": by_slack,
    }
    if same_work:
        run = _optimiser_run(
            scored, blocks, trains, goods, evaluator, config, 0.0, WORK_FLOOR_BEST_BASELINE, resources=resources
        )
        result["ibps_same_work"] = run
        result["same_work_change"] = same_work_change(baselines, best, run)
    return result


def same_work_change(
    baselines: Dict[str, Dict[str, Any]], best: Dict[str, float], run: Dict[str, Any]
) -> Dict[str, Any]:
    """Same-work run against the strongest baseline: hours freed and the work changes.

    "feasible" is False when CP-SAT found no plan meeting the floors (then the other
    fields are None). Work changes are this run minus the best baseline on that measure.
    """
    if run["solver_status"] not in SOLVED:
        return {"feasible": False, "hours_freed": None, "critical_change": None,
                "priority_change_pts": None, "priority_points_change": None, "tasks_change": None}
    return {
        "feasible": True,
        "hours_freed": round(best["block_hours"] - run["block_hours"], 4),
        "critical_change": round(run["critical_tasks_done"] - best["critical_tasks_done"], 4),
        "priority_change_pts": round(run["priority_fulfilled_pct"] - best["priority_fulfilled_pct"], 4),
        "priority_points_change": run["priority_points"] - max(b["priority_points"] for b in baselines.values()),
        # Not floored: same-work mode may do fewer, higher-priority tasks.
        "tasks_change": run["tasks_scheduled"] - max(b["tasks_scheduled"] for b in baselines.values()),
    }


def scenario_seeds(master_seed: int, n: int) -> List[int]:
    """Per-scenario seeds drawn from the master seed. A shorter run uses a prefix of a longer one."""
    rng = random.Random(master_seed)
    return [rng.randrange(2**31) for _ in range(n)]


# ---------------------------------------------------------------------------
# Full benchmark
# ---------------------------------------------------------------------------

def _compare(kpi: Kpi, baseline: float, optimiser: float) -> str:
    if optimiser == baseline:
        return "equal"
    return "better" if (optimiser > baseline) == kpi.higher_is_better else "worse"


def run_benchmark(
    scenarios: int = DEFAULT_SCENARIOS,
    seed: int = DEFAULT_SEED,
    n_tasks: int = DEFAULT_TASKS,
    n_corridors: int = DEFAULT_CORRIDORS,
    workers: int = DEFAULT_WORKERS,
    time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS,
    progress: Optional[Callable[[str], None]] = None,
    slacks: Sequence[float] = DEFAULT_SLACKS,
    family: str = FAMILY_LOOSE,
    deterministic_budget: float = DEFAULT_DETERMINISTIC_BUDGET,
) -> Dict[str, Any]:
    """Run the whole benchmark on one scenario family and return the result dict that its
    JSON file (RESULT_FILES[family]) stores. n_tasks and n_corridors apply to the loose
    family only; the tight family's size comes from its generator."""
    if scenarios < 1:
        raise ValueError(f"scenarios must be at least 1, got {scenarios}")
    if family not in FAMILIES:
        raise ValueError(f"family must be one of {FAMILIES}, got {family!r}")
    slacks = normalise_slacks(slacks)
    run_started = time.perf_counter()
    config = benchmark_config(workers, time_limit_seconds, deterministic_budget)

    per_scenario: List[Dict[str, Any]] = []
    for i, scenario_seed in enumerate(scenario_seeds(seed, scenarios), start=1):
        data = scenario_data(family, scenario_seed, n_tasks, n_corridors)
        result = {
            "index": i,
            "seed": scenario_seed,
            **scenario_shape(data[0], data[1]),
            **run_scenario(
                *data, config=config, slacks=slacks, resources=scenario_resources(family, n_corridors)
            ),
        }
        per_scenario.append(result)
        if progress:
            o = result["optimiser"]
            by_slack = ", ".join(
                f"{key}%: {run['block_hours']:g} h" for key, run in result["ibps_slack"].items()
            )
            progress(
                f"[{i}/{scenarios}] seed {scenario_seed}: {o['solver_status']}, "
                f"{o['solve_time_s']:.2f}s, block-hours {result['baseline']['block_hours']:g} -> {o['block_hours']:g} "
                f"(IBPS by work slack {by_slack})"
            )

    summary = summarise_kpis(per_scenario)

    if progress:
        progress("Illustrative scenario: demo fixture")
    fixture_tasks, fixture_blocks, fixture_trains, fixture_goods, _emergency = get_demo_fixture_data()
    illustrative = {
        "name": "demo fixture (app.data.generator.get_demo_fixture_data)",
        **run_scenario(
            fixture_tasks, fixture_blocks, fixture_trains, fixture_goods, config=config,
            resources=get_demo_fixture_resources(),
        ),
    }

    statuses = Counter(s["optimiser"]["solver_status"] for s in per_scenario)
    if family == FAMILY_TIGHT:
        n_tasks, n_corridors = None, TIGHT_CORRIDORS
    return {
        "command": _command_line(
            scenarios, seed, n_tasks, n_corridors, workers, time_limit_seconds, slacks, family, deterministic_budget
        ),
        "family": family,
        "settings": {
            "family": family,
            "scenarios": scenarios,
            "seed": seed,
            "tasks_per_scenario": n_tasks,
            "corridors_per_scenario": n_corridors,
            "corridors": SYNTHETIC_CORRIDORS[:n_corridors],
            "solver_workers": workers,
            "deterministic_search": True,
            "time_limit_seconds_per_pass": time_limit_seconds,
            "deterministic_time_budget_per_pass": deterministic_budget,
            "work_slack_pct": list(slacks),
            "resources": scenario_resources(family, n_corridors or DEFAULT_CORRIDORS).model_dump(mode="json"),
            "interval": "95% interval = 2.5th to 97.5th percentile across scenarios (linear interpolation)",
            "ortools_version": _ortools_version(),
            "python_version": platform.python_version(),
        },
        "optimiser_status_counts": dict(sorted(statuses.items())),
        "scenario_shape": summarise_shapes(per_scenario),
        "gap_summary": gap_summary(per_scenario),
        "summary": summary,
        "fixture_position": fixture_position(per_scenario, illustrative),
        "same_work": summarise_same_work(per_scenario, illustrative),
        "tradeoff": summarise_tradeoff(per_scenario, slacks),
        "illustrative_scenario": illustrative,
        "scenarios": per_scenario,
        "total_runtime_s": round(time.perf_counter() - run_started, 2),
    }


def summarise_kpis(per_scenario: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Per KPI: each baseline's, the strongest baseline's and IBPS's statistics, the paired
    difference, IBPS better / equal / worse counts and which baseline was strongest."""
    summary: Dict[str, Any] = {}
    for kpi in KPIS:
        b = [s["baseline"][kpi.key] for s in per_scenario]
        o = [s["optimiser"][kpi.key] for s in per_scenario]
        d = [ov - bv for bv, ov in zip(b, o)]
        entry: Dict[str, Any] = {
            "label": kpi.label,
            "unit": kpi.unit,
            "higher_is_better": kpi.higher_is_better,
            "baselines": {
                name: summarise([s["baselines"][name][kpi.key] for s in per_scenario])
                for name in BASELINE_STRATEGIES
            },
            "baseline": summarise(b),
            "optimiser": summarise(o),
            "difference": summarise(d),
        }
        if not kpi.timing:
            entry["optimiser_vs_baseline"] = dict(
                sorted(Counter(_compare(kpi, bv, ov) for bv, ov in zip(b, o)).items())
            )
            picked = Counter(s["strongest_baseline"][kpi.key] for s in per_scenario)
            entry["strongest_baseline_counts"] = {name: picked.get(name, 0) for name in BASELINE_STRATEGIES}
        summary[kpi.key] = entry
    return summary


# ---------------------------------------------------------------------------
# Flexible timing against trimmed baselines (P27)
# ---------------------------------------------------------------------------

def pass_stop(optimal: bool, deterministic_time: Optional[float], budget: Optional[float]) -> str:
    """How one CP-SAT pass ended: "optimal" (proven), "budget" (used its whole
    deterministic-time budget) or "time limit" (stopped by the wall clock)."""
    if optimal:
        return "optimal"
    if deterministic_time is not None and budget is not None and deterministic_time >= BUDGET_REACHED_SHARE * budget:
        return "budget"
    return "time limit"


def run_flexible_scenario(
    tasks, blocks, trains, goods, config: AppConfig, resources: Optional[ResourcePools] = None,
) -> Dict[str, Any]:
    """IBPS with flexible block timing against the three baselines with trimmed possessions.

    Each baseline places its tasks exactly as in run_scenario; trim_possessions then
    possesses each used block only around its tasks. "baselines" holds the trimmed KPIs
    (plus the whole-window block-hours, for reference), "baseline" the strongest trimmed
    value per KPI and "optimiser" IBPS flexible with its pass stops and gaps.
    """
    scored = [t.model_copy(deep=True) for t in tasks]
    PriorityEngine(weights=config.priority_weights, thresholds=config.priority_thresholds).score_all(scored)
    evaluator = MetricsEvaluator(scored, blocks, trains, goods)

    baselines: Dict[str, Dict[str, Any]] = {}
    for strategy in BASELINE_STRATEGIES:
        started = time.perf_counter()
        whole = BaselineScheduler(scored, blocks, trains, goods, strategy=strategy, resources=resources).solve()
        trimmed = trim_possessions(whole, blocks, trains, config.block_timing)
        elapsed = time.perf_counter() - started
        whole_hours = evaluator.evaluate_plan(whole).total_block_hours
        m = evaluator.evaluate_plan(trimmed)
        baselines[strategy] = {
            **_kpi_values(m, elapsed),
            "tasks_scheduled": m.scheduled_tasks_count,
            "train_conflicts": m.train_conflicts_count,
            "blocks_used": m.blocks_used_count,
            "priority_points": _priority_points(scored, trimmed, config),
            "whole_window_block_hours": round(whole_hours, 4),
            "trimmed_fallback_blocks": int(trimmed.objective_breakdown["trimmed_fallback_blocks"]),
        }

    budget = config.solver_settings.deterministic_time_limit
    started = time.perf_counter()
    plan: BlockPlan = BlockPlanOptimizer(scored, blocks, trains, goods, config=config, resources=resources).solve(
        objective_retention_ratio=retention_ratio_for_slack(0.0),
    )
    elapsed = time.perf_counter() - started
    m = evaluator.evaluate_plan(plan)
    breakdown = plan.objective_breakdown or {}
    gap1, gap2 = breakdown.get("primary_pass_gap_pct"), breakdown.get("possession_pass_gap_pct")
    lengths = [w.duration_hours for w in plan.block_windows.values()]
    optimiser = {
        **_kpi_values(m, elapsed),
        "tasks_scheduled": m.scheduled_tasks_count,
        "train_conflicts": m.train_conflicts_count,
        "blocks_used": m.blocks_used_count,
        "priority_points": _priority_points(scored, plan, config),
        "solver_status": plan.solver_status.value,
        "optimality_gap_pct": plan.optimality_gap_pct,
        "primary_pass_gap_pct": gap1,
        "possession_pass_gap_pct": gap2,
        "primary_pass_stop": pass_stop(gap1 == 0.0, breakdown.get("primary_pass_deterministic_time"), budget),
        "possession_pass_stop": (
            pass_stop(gap2 == 0.0, breakdown.get("possession_pass_deterministic_time"), budget)
            if breakdown.get("possession_pass_applied") else None
        ),
        "possession_hours_min": round(min(lengths), 4) if lengths else None,
        "possession_hours_max": round(max(lengths), 4) if lengths else None,
    }

    best: Dict[str, float] = {}
    best_by: Dict[str, str] = {}
    for kpi in KPIS:
        name, value = strongest(kpi, {n: b[kpi.key] for n, b in baselines.items()})
        best[kpi.key] = value
        if not kpi.timing:
            best_by[kpi.key] = name
    return {
        "tasks": len(tasks),
        "blocks": len(blocks),
        "critical_tasks_total": m.total_critical_tasks,
        "baselines": baselines,
        "baseline": best,
        "strongest_baseline": best_by,
        "optimiser": optimiser,
    }


def _gap_stats(values: List[Optional[float]]) -> Optional[Dict[str, Any]]:
    values = [v for v in values if v is not None]
    if not values:
        return None
    return {"runs": len(values), "mean": round(sum(values) / len(values), 4), "max": round(max(values), 4)}


def flexible_solver_summary(per_scenario: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Status counts, how each pass stopped, and the optimality gaps of the flexible IBPS runs."""
    runs = [s["optimiser"] for s in per_scenario]
    return {
        "status_counts": dict(sorted(Counter(r["solver_status"] for r in runs).items())),
        "primary_pass_stops": {k: sum(1 for r in runs if r["primary_pass_stop"] == k) for k in PASS_STOPS},
        "possession_pass_stops": {k: sum(1 for r in runs if r["possession_pass_stop"] == k) for k in PASS_STOPS},
        "possession_pass_not_applied": sum(1 for r in runs if r["possession_pass_stop"] is None),
        # Over every run (proven optimal runs count with 0 %).
        "primary_pass_gap_pct": _gap_stats([r["primary_pass_gap_pct"] for r in runs]),
        "possession_pass_gap_pct": _gap_stats([r["possession_pass_gap_pct"] for r in runs]),
    }


def summarise_trimming(per_scenario: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Mean block-hours of each baseline with whole windows and trimmed, and IBPS flexible."""
    return {
        "baselines": {
            name: {
                "whole_window_block_hours": _mean([s["baselines"][name]["whole_window_block_hours"] for s in per_scenario]),
                "trimmed_block_hours": _mean([s["baselines"][name]["block_hours"] for s in per_scenario]),
                "trimmed_fallback_blocks": sum(s["baselines"][name]["trimmed_fallback_blocks"] for s in per_scenario),
            }
            for name in BASELINE_STRATEGIES
        },
        "strongest_whole_window_block_hours": _mean(
            [min(s["baselines"][n]["whole_window_block_hours"] for n in BASELINE_STRATEGIES) for s in per_scenario]
        ),
        "strongest_trimmed_block_hours": _mean([s["baseline"]["block_hours"] for s in per_scenario]),
        "ibps_flexible_block_hours": _mean([s["optimiser"]["block_hours"] for s in per_scenario]),
    }


def run_flexible_benchmark(
    scenarios: int = DEFAULT_SCENARIOS,
    seed: int = DEFAULT_SEED,
    n_tasks: int = DEFAULT_TASKS,
    n_corridors: int = DEFAULT_CORRIDORS,
    workers: int = DEFAULT_WORKERS,
    time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS,
    progress: Optional[Callable[[str], None]] = None,
    family: str = FAMILY_LOOSE,
    deterministic_budget: float = DEFAULT_DETERMINISTIC_BUDGET,
) -> Dict[str, Any]:
    """--block-timing flexible: IBPS flexible vs trimmed baselines on the same seeded scenarios
    as run_benchmark, plus the demo fixture. The result is FLEXIBLE_RESULT_FILES[family]."""
    if scenarios < 1:
        raise ValueError(f"scenarios must be at least 1, got {scenarios}")
    if family not in FAMILIES:
        raise ValueError(f"family must be one of {FAMILIES}, got {family!r}")
    run_started = time.perf_counter()
    config = benchmark_config(workers, time_limit_seconds, deterministic_budget, block_timing=BLOCK_TIMING_FLEXIBLE)

    per_scenario: List[Dict[str, Any]] = []
    for i, scenario_seed in enumerate(scenario_seeds(seed, scenarios), start=1):
        data = scenario_data(family, scenario_seed, n_tasks, n_corridors)
        result = {
            "index": i,
            "seed": scenario_seed,
            **scenario_shape(data[0], data[1]),
            **run_flexible_scenario(*data, config=config, resources=scenario_resources(family, n_corridors)),
        }
        per_scenario.append(result)
        if progress:
            o = result["optimiser"]
            progress(
                f"[{i}/{scenarios}] seed {scenario_seed}: {o['solver_status']} "
                f"({o['primary_pass_stop']} / {o['possession_pass_stop']}), {o['solve_time_s']:.2f}s, block-hours "
                f"trimmed baseline {result['baseline']['block_hours']:g} -> IBPS flexible {o['block_hours']:g}"
            )

    if progress:
        progress("Illustrative scenario: demo fixture")
    fixture_tasks, fixture_blocks, fixture_trains, fixture_goods, _emergency = get_demo_fixture_data()
    illustrative = {
        "name": "demo fixture (app.data.generator.get_demo_fixture_data)",
        **run_flexible_scenario(
            fixture_tasks, fixture_blocks, fixture_trains, fixture_goods, config=config,
            resources=get_demo_fixture_resources(),
        ),
    }

    if family == FAMILY_TIGHT:
        n_tasks, n_corridors = None, TIGHT_CORRIDORS
    timing = config.block_timing
    return {
        "command": _command_line(
            scenarios, seed, n_tasks, n_corridors, workers, time_limit_seconds, (0.0,), family, deterministic_budget,
            block_timing=BLOCK_TIMING_FLEXIBLE,
        ),
        "family": family,
        "block_timing": BLOCK_TIMING_FLEXIBLE,
        "settings": {
            "family": family,
            "block_timing": BLOCK_TIMING_FLEXIBLE,
            "baseline_possessions": "trimmed",
            "slot_minutes": timing.slot_minutes,
            "min_block_minutes": timing.min_block_minutes,
            "scenarios": scenarios,
            "seed": seed,
            "tasks_per_scenario": n_tasks,
            "corridors_per_scenario": n_corridors,
            "corridors": SYNTHETIC_CORRIDORS[:n_corridors],
            "solver_workers": workers,
            "deterministic_search": True,
            "time_limit_seconds_per_pass": time_limit_seconds,
            "deterministic_time_budget_per_pass": deterministic_budget,
            "work_slack_pct": [0.0],
            "resources": scenario_resources(family, n_corridors or DEFAULT_CORRIDORS).model_dump(mode="json"),
            "interval": "95% interval = 2.5th to 97.5th percentile across scenarios (linear interpolation)",
            "ortools_version": _ortools_version(),
            "python_version": platform.python_version(),
        },
        "optimiser_status_counts": dict(sorted(Counter(s["optimiser"]["solver_status"] for s in per_scenario).items())),
        "solver": flexible_solver_summary(per_scenario),
        "scenario_shape": summarise_shapes(per_scenario),
        "summary": summarise_kpis(per_scenario),
        "trimming": summarise_trimming(per_scenario),
        "illustrative_scenario": illustrative,
        "scenarios": per_scenario,
        "total_runtime_s": round(time.perf_counter() - run_started, 2),
    }


TIGHT_CORRIDORS = 4  # generate_tight_scenario's N_CORRIDORS


def scenario_resources(family: str, n_corridors: int = DEFAULT_CORRIDORS) -> ResourcePools:
    """Crew pools and machines of a family's scenarios (P28; fixed per family and corridor count)."""
    if family == FAMILY_TIGHT:
        return generate_tight_scenario_resources()
    return synthetic_resources(n_corridors)


def scenario_data(family: str, seed: int, n_tasks: int = DEFAULT_TASKS, n_corridors: int = DEFAULT_CORRIDORS):
    """(tasks, blocks, trains, goods) of one scenario of a family."""
    if family == FAMILY_TIGHT:
        return generate_tight_scenario(seed)
    return generate_synthetic_scenario(seed, n_tasks=n_tasks, n_corridors=n_corridors)


FIXTURE_TRAFFIC_NOTE = (
    "Its blocks are per line. KYN-PUN carries the real Kalyan-Karjat timetable built by hand from public train "
    "timings (`data/sections/KYN-KJT.json`), and its block windows are that timetable's gaps, by one rule fixed "
    "before any plan was solved with it (`backend/app/data/gap_windows.py`: every period of at least 1 h with no "
    "train on a line, after a 10-minute clearance either side of each train, on the 15-minute grid; a window on "
    "both lines wherever both are clear together, which on this timetable is never). IBPS and every baseline get "
    "the same windows. CSTM-KYN has an UP-line and a DN-line block every night and a synthetic timetable; the "
    "other data are synthetic."
)


def train_conflicts_sentence(baselines: Dict[str, Dict[str, Any]], optimiser: Dict[str, Any]) -> str:
    """Trains running through a used possession on its line, per plan (not a KPI row); empty
    for results written before P29."""
    if "train_conflicts" not in optimiser:
        return ""
    each = "; ".join(f"{BASELINE_NAMES[n]} {baselines[n]['train_conflicts']}" for n in BASELINE_STRATEGIES)
    return f"Train conflicts (a train running through a used possession on its line): {each}; IBPS {optimiser['train_conflicts']}. "


def shared_section_share(tasks) -> float:
    """Share of tasks whose 10 km section also has another department's task on a compatible
    line (the same line, or either on BOTH or unknown: work that can share a possession,
    app.domain.lines.lines_compatible). Without lines this is any task in the section."""
    by_section: Dict[str, list] = {}
    for t in tasks:
        by_section.setdefault(t.section_id, []).append(t)

    def shares(t) -> bool:
        return any(
            o.department != t.department and lines_compatible(o.line, t.line) for o in by_section[t.section_id]
        )

    return sum(1 for t in tasks if shares(t)) / len(tasks)


def scenario_shape(tasks, blocks) -> Dict[str, float]:
    """Size and tightness of one scenario (stored per scenario in the JSON)."""
    return {
        "demand_capacity_ratio": round(demand_capacity_ratio(tasks, blocks), 4),
        "shared_section_share": round(shared_section_share(tasks), 4),
    }


def summarise_shapes(per_scenario: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    """Mean, median, 95% interval, min and max of tasks, blocks, demand ratio and shared share."""
    out = {}
    for key in ("tasks", "blocks", "demand_capacity_ratio", "shared_section_share"):
        values = [s[key] for s in per_scenario]
        out[key] = {**summarise(values), "min": min(values), "max": max(values)}
    return out


def gap_summary(per_scenario: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Pass-1 optimality gap (%) of the default IBPS runs that were not proven optimal, or None."""
    gaps = [
        s["optimiser"]["optimality_gap_pct"] for s in per_scenario
        if s["optimiser"]["solver_status"] != "OPTIMAL" and s["optimiser"]["optimality_gap_pct"] is not None
    ]
    if not gaps:
        return None
    return {"runs": len(gaps), "mean": round(sum(gaps) / len(gaps), 4), "max": round(max(gaps), 4)}


def _improvement(kpi: Kpi, change: float) -> float:
    """A change signed so that positive is better for IBPS."""
    return change if kpi.higher_is_better else -change


def fixture_position(per_scenario: List[Dict[str, Any]], illustrative: Dict[str, Any]) -> Dict[str, Any]:
    """Where the demo fixture's change (IBPS - strongest baseline) sits among the scenarios'.

    Per KPI (timing excluded): the fixture's change, the scenarios' change statistics, how
    many scenarios had a less favourable / equal / more favourable change for IBPS than the
    fixture, and the fixture's percentile: 100 x (less favourable + equal / 2) / scenarios.
    50 is a typical scenario; near 100 the fixture flatters IBPS on that KPI.
    """
    n = len(per_scenario)
    out: Dict[str, Any] = {}
    for kpi in KPIS:
        if kpi.timing:
            continue
        fixture = round(illustrative["optimiser"][kpi.key] - illustrative["baseline"][kpi.key], 4)
        changes = [round(s["optimiser"][kpi.key] - s["baseline"][kpi.key], 4) for s in per_scenario]
        f = _improvement(kpi, fixture)
        less = sum(1 for c in changes if _improvement(kpi, c) < f)
        equal = sum(1 for c in changes if _improvement(kpi, c) == f)
        out[kpi.key] = {
            "fixture_change": fixture,
            "scenario_change": summarise(changes),
            "less_favourable": less,
            "equal": equal,
            "more_favourable": n - less - equal,
            "percentile": round(100.0 * (less + equal / 2) / n, 1),
        }
    return out


def check_same_work(change: Dict[str, Any], where: str) -> None:
    """The floors hold by construction: a solved same-work plan never does less work than
    the best baseline. Raise if it ever does (that would be a bug in the floors)."""
    if not change["feasible"]:
        return
    for key in ("critical_change", "priority_points_change", "priority_change_pts"):
        if change[key] < 0:
            raise AssertionError(f"same-work plan does less work than the best baseline in {where}: {key}={change[key]}")


def summarise_same_work(per_scenario: List[Dict[str, Any]], illustrative: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The "Same work, less track" summary over the scenarios that have a same-work run.

    Statistics cover the feasible scenarios (a plan meeting the floors was found); the
    others are counted in "no_plan", split into "infeasible" (CP-SAT proved no plan meets
    the floors) and "no_plan_within_budget" (CP-SAT stopped at its limit before finding
    one; UNKNOWN). "hours_vs_baseline" counts the scenarios in which
    the same-work plan used fewer ("better"), equal or more ("worse") block-hours than the
    strongest baseline.
    """
    runs = [s for s in per_scenario if "same_work_change" in s]
    for s in runs:
        check_same_work(s["same_work_change"], f"scenario {s.get('index', '?')}")
    feasible = [s for s in runs if s["same_work_change"]["feasible"]]
    out: Dict[str, Any] = {
        "scenarios": len(runs),
        "feasible": len(feasible),
        "no_plan": len(runs) - len(feasible),
        "infeasible": sum(1 for s in runs if s["ibps_same_work"]["solver_status"] == "INFEASIBLE"),
        "no_plan_within_budget": sum(
            1 for s in runs
            if not s["same_work_change"]["feasible"] and s["ibps_same_work"]["solver_status"] != "INFEASIBLE"
        ),
        "optimal_runs": sum(1 for s in runs if s["ibps_same_work"]["solver_status"] == "OPTIMAL"),
    }
    if feasible:
        freed = [s["same_work_change"]["hours_freed"] for s in feasible]
        out["hours_freed"] = {**summarise(freed), "min": min(freed)}
        out["hours_vs_baseline"] = {
            "better": sum(1 for v in freed if v > 0),
            "equal": sum(1 for v in freed if v == 0),
            "worse": sum(1 for v in freed if v < 0),
        }
        # "Same work, no more track" is infeasible where the same-work plan needs more
        # block-hours than the cheapest baseline. Proven when that plan is OPTIMAL (its
        # block-hours are then the fewest that meet the floors).
        more = [s for s in feasible if s["same_work_change"]["hours_freed"] < 0]
        out["needs_more_track"] = len(more)
        out["needs_more_track_proven"] = sum(1 for s in more if s["ibps_same_work"]["solver_status"] == "OPTIMAL")
        out["baseline_block_hours"] = summarise([s["baseline"]["block_hours"] for s in feasible])
        out["same_work_block_hours"] = summarise([s["ibps_same_work"]["block_hours"] for s in feasible])
        for key in ("critical_change", "priority_change_pts", "priority_points_change", "tasks_change"):
            values = [s["same_work_change"][key] for s in feasible]
            out[key] = {
                **summarise(values),
                "min": min(values),
                "better": sum(1 for v in values if v > 0),
                "equal": sum(1 for v in values if v == 0),
                "worse": sum(1 for v in values if v < 0),
            }
    if illustrative is not None and "same_work_change" in illustrative:
        check_same_work(illustrative["same_work_change"], "the demo fixture")
        out["illustrative"] = {
            "baseline_block_hours": illustrative["baseline"]["block_hours"],
            "same_work_block_hours": illustrative["ibps_same_work"]["block_hours"],
            "solver_status": illustrative["ibps_same_work"]["solver_status"],
            "tasks_scheduled": illustrative["ibps_same_work"]["tasks_scheduled"],
            "blocks_used": illustrative["ibps_same_work"]["blocks_used"],
            "critical_tasks_done": illustrative["ibps_same_work"]["critical_tasks_done"],
            "baseline_critical_tasks_done": illustrative["baseline"]["critical_tasks_done"],
            "priority_fulfilled_pct": illustrative["ibps_same_work"]["priority_fulfilled_pct"],
            "baseline_priority_fulfilled_pct": illustrative["baseline"]["priority_fulfilled_pct"],
            **illustrative["same_work_change"],
        }
    return out


def _ortools_version() -> str:
    try:
        import ortools

        return ortools.__version__
    except Exception:  # pragma: no cover - version lookup is informational only
        return "unknown"


# KPIs of the work-slack trade-off: (key in a run's values, label, unit, decimals).
TRADEOFF_METRICS: Tuple[Tuple[str, str, str, int], ...] = (
    ("block_hours", "Block-hours", "h", 1),
    ("tasks_scheduled", "Tasks scheduled", "tasks", 1),
    ("priority_fulfilled_pct", "Priority fulfilled", "%", 1),
    ("deferred_risk_pct", "Deferred maintenance risk", "%", 1),
    ("clubbed_blocks", "Clubbed blocks", "blocks", 1),
)


def _mean(values: Sequence[float]) -> float:
    return round(sum(values) / len(values), 4)


def summarise_tradeoff(per_scenario: List[Dict[str, Any]], slacks: Sequence[float]) -> Dict[str, Any]:
    """Mean KPIs per IBPS work-slack level and per baseline, over the same scenarios.

    For each IBPS level it also reports the mean per-scenario change against IBPS at 0 %
    ("block_hours_freed": 0 % block-hours minus this level's; "priority_given_up_pts":
    0 % priority-fulfilled minus this level's).
    """
    default = slack_key(0.0)
    points: List[Dict[str, Any]] = []
    for slack in slacks:
        key = slack_key(slack)
        runs = [s["ibps_slack"][key] for s in per_scenario]
        base = [s["ibps_slack"][default] for s in per_scenario]
        point: Dict[str, Any] = {
            "key": f"ibps_{key}",
            "label": f"IBPS, {key}% work slack",
            "kind": "ibps",
            "work_slack_pct": slack,
            "objective_retention_ratio": retention_ratio_for_slack(slack),
        }
        for metric, *_ in TRADEOFF_METRICS:
            point[metric] = _mean([r[metric] for r in runs])
        point["block_hours_freed"] = _mean([b["block_hours"] - r["block_hours"] for b, r in zip(base, runs)])
        point["priority_given_up_pts"] = _mean(
            [b["priority_fulfilled_pct"] - r["priority_fulfilled_pct"] for b, r in zip(base, runs)]
        )
        point["optimal_runs"] = sum(1 for r in runs if r["solver_status"] == "OPTIMAL")
        points.append(point)
    same = [s for s in per_scenario if "ibps_same_work" in s and s["same_work_change"]["feasible"]]
    if same:
        runs = [s["ibps_same_work"] for s in same]
        base = [s["ibps_slack"][default] for s in same]
        point = {
            "key": "ibps_same_work",
            "label": SAME_WORK_LABEL,
            "kind": "ibps_same_work",
            "work_floor": WORK_FLOOR_BEST_BASELINE,
        }
        for metric, *_ in TRADEOFF_METRICS:
            point[metric] = _mean([r[metric] for r in runs])
        point["block_hours_freed"] = _mean([b["block_hours"] - r["block_hours"] for b, r in zip(base, runs)])
        point["priority_given_up_pts"] = _mean(
            [b["priority_fulfilled_pct"] - r["priority_fulfilled_pct"] for b, r in zip(base, runs)]
        )
        point["block_hours_freed_vs_best_baseline"] = _mean([s["same_work_change"]["hours_freed"] for s in same])
        point["optimal_runs"] = sum(1 for r in runs if r["solver_status"] == "OPTIMAL")
        point["scenarios"] = len(same)
        points.append(point)
    for name in BASELINE_STRATEGIES:
        runs = [s["baselines"][name] for s in per_scenario]
        point = {"key": name, "label": BASELINE_NAMES[name], "kind": "baseline"}
        for metric, *_ in TRADEOFF_METRICS:
            point[metric] = _mean([r[metric] for r in runs])
        points.append(point)

    keys = [slack_key(v) for v in slacks]
    non_increasing = sum(
        1 for s in per_scenario
        if all(s["ibps_slack"][a]["block_hours"] >= s["ibps_slack"][b]["block_hours"] for a, b in zip(keys, keys[1:]))
    )
    return {
        "work_slack_pct": list(slacks),
        "scenarios": len(per_scenario),
        "block_hours_non_increasing_scenarios": non_increasing,
        "points": points,
    }


def tradeoff_file(result: Dict[str, Any]) -> Dict[str, Any]:
    """Content of results/tradeoff.json: the trade-off points plus where they came from."""
    s = result["settings"]
    return {
        "description": (
            "Synthetic benchmark results (seeded generated scenarios, not live railway data): mean block-hours "
            "against priority fulfilled for IBPS at each work slack and for the three greedy baselines."
        ),
        "synthetic": True,
        "command": result["command"],
        "source": "results/benchmark.json (python -m app.benchmark)",
        "scenarios": s["scenarios"],
        "seed": s["seed"],
        "tasks_per_scenario": s["tasks_per_scenario"],
        "metrics": [
            {"key": key, "label": label, "unit": unit} for key, label, unit, _ in TRADEOFF_METRICS
        ],
        **result["tradeoff"],
    }


def _command_line(
    scenarios, seed, n_tasks, n_corridors, workers, time_limit_seconds, slacks=DEFAULT_SLACKS, family=FAMILY_LOOSE,
    deterministic_budget=DEFAULT_DETERMINISTIC_BUDGET, block_timing=BLOCK_TIMING_FIXED,
) -> str:
    parts = ["python -m app.benchmark"]
    if block_timing != BLOCK_TIMING_FIXED:
        parts.append(f"--block-timing {block_timing}")
    if family != FAMILY_LOOSE:
        parts.append(f"--family {family}")
    parts.append(f"--scenarios {scenarios} --seed {seed}")
    if family == FAMILY_LOOSE and n_tasks != DEFAULT_TASKS:
        parts.append(f"--tasks {n_tasks}")
    if family == FAMILY_LOOSE and n_corridors != DEFAULT_CORRIDORS:
        parts.append(f"--corridors {n_corridors}")
    if workers != DEFAULT_WORKERS:
        parts.append(f"--workers {workers}")
    if time_limit_seconds != DEFAULT_TIME_LIMIT_SECONDS:
        parts.append(f"--time-limit {time_limit_seconds:g}")
    if deterministic_budget != DEFAULT_DETERMINISTIC_BUDGET:
        parts.append(f"--deterministic-budget {deterministic_budget:g}")
    if block_timing == BLOCK_TIMING_FIXED and tuple(slacks) != normalise_slacks(DEFAULT_SLACKS):
        parts.append("--slack " + ",".join(slack_key(v) for v in slacks))
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------

def _fmt(value: float, decimals: int, signed: bool = False) -> str:
    text = f"{value:+,.{decimals}f}" if signed else f"{value:,.{decimals}f}"
    # Avoid "-0.0" / "+0.0" noise for zero differences.
    if float(text.replace(",", "")) == 0:
        text = f"{0:.{decimals}f}"
    return text


def _diff_unit(kpi: Kpi) -> str:
    """Unit of a difference: differences of percentages are percentage points."""
    return "pts" if kpi.unit == "%" else kpi.unit


def _value(kpi: Kpi, value: float) -> str:
    """One value with its unit, e.g. '16 h', '72.17%', '4 tasks' (counts without decimals)."""
    dec = 0 if kpi.count else kpi.decimals
    return f"{_fmt(value, dec)}%" if kpi.unit == "%" else f"{_fmt(value, dec)} {kpi.unit}"


def _interval(stats: Dict[str, float], decimals: int, signed: bool = False) -> str:
    return f"{_fmt(stats['p2_5'], decimals, signed)} to {_fmt(stats['p97_5'], decimals, signed)}"


def _family(result: Dict[str, Any]) -> str:
    return result.get("family", FAMILY_LOOSE)


def is_flexible(result: Dict[str, Any]) -> bool:
    """A --block-timing flexible result (IBPS flexible vs trimmed baselines)."""
    return result.get("block_timing", BLOCK_TIMING_FIXED) == BLOCK_TIMING_FLEXIBLE


def ordered_families(*results: Dict[str, Any], flexible: bool = False) -> List[Dict[str, Any]]:
    """Fixed-window (or, with flexible=True, flexible) family results in display order:
    LEAD_FAMILY first, then the others in FAMILIES order."""
    order = [LEAD_FAMILY] + [f for f in FAMILIES if f != LEAD_FAMILY]
    by_family = {_family(r): r for r in results if r is not None and is_flexible(r) == flexible}
    return [by_family[f] for f in order if f in by_family]


def family_title(result: Dict[str, Any]) -> str:
    n = result["settings"]["scenarios"]
    if _family(result) == FAMILY_TIGHT:
        return f"Capacity-tight scenarios: {n} seeded one-week scenarios"
    return f"Loose scenarios: {n} seeded three-day scenarios"


def _shape_range(shape: Dict[str, Any], key: str, decimals: int, scale: float = 1.0, unit: str = "") -> str:
    e = shape[key]
    return (
        f"mean {_fmt(e['mean'] * scale, decimals)}{unit}, range {_fmt(e['min'] * scale, decimals)}{unit} "
        f"to {_fmt(e['max'] * scale, decimals)}{unit}"
    )


FAMILY_NAMES = {FAMILY_LOOSE: "loose", FAMILY_TIGHT: "capacity-tight"}


def family_description(result: Dict[str, Any]) -> str:
    """The paragraph that says how a family's scenarios are built."""
    s = result["settings"]
    status_text = ", ".join(f"{count} {status}" for status, count in result["optimiser_status_counts"].items())
    shape = result.get("scenario_shape")
    if _family(result) == FAMILY_TIGHT:
        built = (
            f"Each scenario is built by `generate_tight_scenario` in `backend/app/data/generator.py` (parameters fixed "
            f"before the first run): 7 days on {s['corridors_per_scenario']} corridors, a night possession on every "
            "corridor every night (2.5 to 4.5 h, drawn per corridor) plus 2 to 4 day windows "
            f"({_shape_range(shape, 'blocks', 1)} block windows); tasks are added until their crew-hours "
            "(duration × crew) reach 1.4 to 1.6 times the crew-hours the windows offer (length × crew capacity), "
            f"so not all work fits ({_shape_range(shape, 'tasks', 1)} tasks; requested / offered crew-hours "
            f"{_shape_range(shape, 'demand_capacity_ratio', 2)}). Every task has a ready-from day and a complete-by "
            "day inside the week; tasks sharing a 10 km section with another department's task on a compatible line: "
            f"{_shape_range(shape, 'shared_section_share', 0, 100, '%')}; a few precedence and incompatible pairs. "
            "Blocks are per line (P29): each corridor's night possession is on the UP line or the DN line on "
            "alternate nights, with one night a week a full traffic block on both lines; each work site is on one "
            "line, and its power-block (TRD) work takes both lines where the corridor's OHE is drawn as common. "
            "The four synthetic trains a day run on the line of their direction."
        )
    else:
        built = (
            f"Each scenario has {s['tasks_per_scenario']} random maintenance tasks on {s['corridors_per_scenario']} "
            f"corridors ({result['scenarios'][0]['blocks']} block windows over 3 days), built by "
            "`generate_synthetic_scenario` in `backend/app/data/generator.py`; corridor-level (every block takes "
            "both lines and tasks name no line); every task is ready at the start"
            + (
                f" (requested / offered crew-hours {_shape_range(shape, 'demand_capacity_ratio', 2)}; tasks sharing a "
                f"10 km section with another department's task: {_shape_range(shape, 'shared_section_share', 0, 100, '%')})"
                if shape else ""
            )
            + "."
        )
    return (
        f"{built} Per-scenario seeds are drawn from master seed {s['seed']}. "
        f"IBPS = CP-SAT optimiser (weighted objective, then possession-hour pass at the default 0% work slack), "
        f"{s['solver_workers']} workers in deterministic interleaved mode, {s['time_limit_seconds_per_pass']:g} s "
        + (
            f"limit and a deterministic-time budget of {s['deterministic_time_budget_per_pass']:g} units per pass "
            "(where a pass stops then does not depend on machine speed, but with several search workers a "
            "FEASIBLE result can still differ slightly between runs; OPTIMAL results do not). "
            if s.get("deterministic_time_budget_per_pass") else "limit per pass. "
        )
        + f"Optimiser status: {status_text}"
        + (
            f" (pass-1 optimality gap of the non-optimal runs: mean {_fmt(result['gap_summary']['mean'], 1)}%, "
            f"largest {_fmt(result['gap_summary']['max'], 1)}%)."
            if result.get("gap_summary") else "."
        )
    )


def render_markdown(*results: Dict[str, Any]) -> str:
    """The markdown that results/benchmark.md holds and README.md embeds, from one result
    per scenario family (the loose family's benchmark.json, the tight family's
    benchmark_tight.json, or both)."""
    families = ordered_families(*results)
    if not families:
        raise ValueError("render_markdown needs at least one fixed-window benchmark result")
    flexible = ordered_families(*results, flexible=True)
    lines: List[str] = []
    add = lines.append

    quoted = [f"`{r['command']}`" for r in families + flexible]
    commands = quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " and " + quoted[-1]
    add(f"Generated by {commands} (run from `backend/`). Do not edit by hand. All data is synthetic.")
    add("")
    add(
        "Three greedy first-fit baselines (`backend/app/optimization/baseline.py`) run on every scenario under the same "
        "hard rules as IBPS (candidate checks, task slots, crew over time, incompatible tasks, precedence, and "
        "since P28 department crew pools and named machines shared by every block and corridor: a depot's gangs "
        "and a machine, with its travel/turnaround buffer, are never in two places at once): "
        "**siloed departments** (Engineering, then S&T, then TRD, each by priority), "
        "**global priority-first** (one queue over all departments, highest priority first) and "
        "**department round-robin** (departments take turns placing their next-highest-priority task)."
    )
    add("")
    if len(families) > 1:
        add("Scenario families, in the order below: " + "; ".join(family_title(r) for r in families) + ".")
        add("")
    for i, result in enumerate(families):
        render_family(result, add, show_fixture_same_work=(i == 0))
    render_illustrative(families[0], add)
    if flexible:
        add("")
        render_flexible(flexible, add)
    return "\n".join(lines).rstrip("\n") + "\n"


def render_family(result: Dict[str, Any], add: Callable[[str], None], show_fixture_same_work: bool = True) -> None:
    """One scenario family: description, strongest-baseline table, trade-off, same work,
    all baselines and where the demo fixture sits."""
    add(f"#### {family_title(result)}")
    add("")
    add(family_description(result))
    add("")
    add("##### IBPS vs the strongest baseline")
    add("")
    add(
        "In every scenario and for every KPI, the \"strongest baseline\" value is the best of the three baselines' values "
        "(highest, or lowest when lower is better), so IBPS is measured against the best greedy result on each KPI "
        "separately. "
        "Per KPI: mean, median and 95% interval (2.5th to 97.5th percentile across scenarios). "
        "\"Change\" is the per-scenario difference IBPS − strongest baseline (percentage points for % KPIs); "
        "the last column counts the scenarios in which IBPS was better, equal or worse than the strongest baseline."
    )
    add("")
    add("| KPI | Strongest baseline mean | Strongest baseline median | Strongest baseline 95% interval "
        "| IBPS mean | IBPS median | IBPS 95% interval "
        "| Change: mean | Change: 95% interval | IBPS better / equal / worse |")
    add("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for kpi in KPIS:
        e = result["summary"][kpi.key]
        dec = kpi.decimals
        if kpi.timing:
            counts = "n/a (timing)"
        else:
            c = e["optimiser_vs_baseline"]
            counts = f"{c.get('better', 0)} / {c.get('equal', 0)} / {c.get('worse', 0)}"
        add(
            f"| {kpi.label} ({kpi.unit}; {_direction(kpi)}) "
            f"| {_fmt(e['baseline']['mean'], dec)} | {_fmt(e['baseline']['median'], dec)} "
            f"| {_interval(e['baseline'], dec)} "
            f"| **{_fmt(e['optimiser']['mean'], dec)}** | {_fmt(e['optimiser']['median'], dec)} "
            f"| {_interval(e['optimiser'], dec)} "
            f"| {_fmt(e['difference']['mean'], dec, signed=True)} {_diff_unit(kpi)} "
            f"| {_interval(e['difference'], dec, signed=True)} | {counts} |"
        )
    add("")
    add(
        "Solve time is wall-clock time on the machine that ran the benchmark (strongest baseline: the fastest greedy "
        "pass; IBPS: model build plus both CP-SAT passes). It is the only number that changes between runs with the same seed."
    )
    add("")
    render_tradeoff(result, add)
    render_same_work(result, add, show_fixture=show_fixture_same_work)
    add("##### All three baselines")
    add("")
    add(
        "Mean per KPI across scenarios for each baseline and for IBPS. \"Strongest in\" counts the scenarios in which "
        "each baseline supplied the strongest-baseline value (ties go to the first baseline listed)."
    )
    add("")
    names = [BASELINE_NAMES[name] for name in BASELINE_STRATEGIES]
    add("| KPI | " + " | ".join(f"{nm} mean" for nm in names) + " | IBPS mean | Strongest in ("
        + " / ".join(names) + ") |")
    add("|---|" + "---:|" * (len(names) + 2))
    for kpi in KPIS:
        e = result["summary"][kpi.key]
        dec = kpi.decimals
        means = " | ".join(_fmt(e["baselines"][name]["mean"], dec) for name in BASELINE_STRATEGIES)
        if kpi.timing:
            picked = "n/a (timing)"
        else:
            picked = " / ".join(str(e["strongest_baseline_counts"][name]) for name in BASELINE_STRATEGIES)
        add(f"| {kpi.label} ({kpi.unit}; {_direction(kpi)}) | {means} | **{_fmt(e['optimiser']['mean'], dec)}** | {picked} |")
    add("")
    render_fixture_position(result, add)


def render_fixture_position(result: Dict[str, Any], add: Callable[[str], None]) -> None:
    """The "Where the demo fixture sits" table of one family."""
    pos = result.get("fixture_position")
    if not pos:
        return
    n = result["settings"]["scenarios"]
    ill = result["illustrative_scenario"]
    add("##### Where the demo fixture sits in this family")
    add("")
    add(
        f"The demo fixture's change (IBPS − strongest baseline, same rule as above) set against the {n} scenarios' "
        "changes. \"Less / equally / more favourable\" counts the scenarios in which IBPS's change was worse, the same "
        "or better for IBPS than on the fixture; the percentile is 100 × (less favourable + equal / 2) / scenarios, so "
        "50 is a typical scenario and a value near 100 means the fixture flatters IBPS on that KPI. Count KPIs "
        f"(critical tasks, clubbed blocks, block-hours) grow with scenario size: the fixture has {ill['tasks']} tasks."
    )
    add("")
    add("| KPI | Demo fixture change | Scenario change: median | Scenario change: 95% interval "
        "| Scenarios less / equally / more favourable to IBPS | Fixture percentile |")
    add("|---|---:|---:|---:|---:|---:|")
    for kpi in KPIS:
        if kpi.timing:
            continue
        e = pos[kpi.key]
        dec = kpi.decimals
        add(
            f"| {kpi.label} ({_direction(kpi)}) | {_fmt(e['fixture_change'], dec, signed=True)} {_diff_unit(kpi)} "
            f"| {_fmt(e['scenario_change']['median'], dec, signed=True)} "
            f"| {_interval(e['scenario_change'], dec, signed=True)} "
            f"| {e['less_favourable']} / {e['equal']} / {e['more_favourable']} | {_fmt(e['percentile'], 1)} |"
        )
    add("")
    add(
        f"Demo fixture percentile in the {FAMILY_NAMES[_family(result)]} family: "
        + "; ".join(f"{KPI_BY_KEY[k].label.lower()} {_fmt(v['percentile'], 1)}" for k, v in pos.items())
        + "."
    )
    add("")


def render_illustrative(result: Dict[str, Any], add: Callable[[str], None]) -> None:
    """The demo-fixture table (the fixture runs with the same settings in every family)."""
    names = [BASELINE_NAMES[name] for name in BASELINE_STRATEGIES]
    ill = result["illustrative_scenario"]
    bs, b, o = ill["baselines"], ill["baseline"], ill["optimiser"]
    add("#### Illustrative scenario: demo fixture")
    add("")
    sched = "; ".join(
        f"{BASELINE_NAMES[name]} {bs[name]['tasks_scheduled']} tasks in {bs[name]['blocks_used']} blocks"
        for name in BASELINE_STRATEGIES
    )
    add(
        f"The hand-built demo fixture (`get_demo_fixture_data`, {ill['tasks']} tasks, {ill['blocks']} block windows, "
        f"{ill['critical_tasks_total']} critical tasks) that the API and UI load by default, run with the same settings. "
        f"{FIXTURE_TRAFFIC_NOTE} "
        f"Baselines schedule: {sched}. IBPS schedules "
        f"{o['tasks_scheduled']} tasks in {o['blocks_used']} blocks (solver status {o['solver_status']}). "
        f"{train_conflicts_sentence(bs, o)}"
        f"\"Change\" is IBPS − strongest baseline."
    )
    add("")
    add("| KPI | " + " | ".join(names) + " | Strongest baseline | IBPS | Change |")
    add("|---|" + "---:|" * (len(names) + 3))
    for kpi in KPIS:
        bv, ov = b[kpi.key], o[kpi.key]
        if ov == bv:
            diff = "no change"
        else:
            dec = 0 if kpi.count else kpi.decimals
            diff = f"{_fmt(ov - bv, dec, signed=True)} {_diff_unit(kpi)}"
            if bv != 0 and not kpi.timing and kpi.unit != "%":
                diff += f" ({_fmt((ov - bv) / abs(bv) * 100, 1, signed=True)}%)"
        each = " | ".join(_value(kpi, bs[name][kpi.key]) for name in BASELINE_STRATEGIES)
        add(f"| {kpi.label} | {each} | {_value(kpi, bv)} | **{_value(kpi, ov)}** | {diff} |")


def render_tradeoff(result: Dict[str, Any], add: Callable[[str], None]) -> None:
    """The "Trade-off: work slack against track time" section."""
    t = result["tradeoff"]
    add("##### Trade-off: work slack against track time")
    add("")
    add(
        "Work slack is the work the planner may give up to save track time: the possession-hour pass may lower the "
        "first-pass objective by at most this share ((1 − objective_retention_ratio) × 100%). IBPS runs once per "
        f"level on the same {t['scenarios']} scenarios; 0% is the default and the IBPS column of the tables above. "
        "Means per scenario. \"Freed vs 0%\" and \"Priority given up vs 0%\" are mean per-scenario changes against "
        f"IBPS at 0%. Block-hours did not increase as slack grew in {t['block_hours_non_increasing_scenarios']} of "
        f"{t['scenarios']} scenarios. "
        f"\"{SAME_WORK_LABEL}\" is same-work mode (next section): no work slack, but a floor of the best baseline's "
        "work instead of the first-pass objective."
    )
    add("")
    add("| Planner | Block-hours (h) | Freed vs 0% (h) | Tasks scheduled | Priority fulfilled (%) "
        "| Priority given up vs 0% (pts) | Deferred maintenance risk (%) | Clubbed blocks | Optimal runs |")
    add("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for p in t["points"]:
        ibps = p["kind"] in ("ibps", "ibps_same_work")
        name = f"**{p['label']}**" if p["kind"] == "ibps" and p["work_slack_pct"] == 0 else p["label"]
        freed = _fmt(p["block_hours_freed"], 1) if ibps else "–"
        given = _fmt(p["priority_given_up_pts"], 1) if ibps else "–"
        optimal = f"{p['optimal_runs']} / {p.get('scenarios', t['scenarios'])}" if ibps else "–"
        add(
            f"| {name} | {_fmt(p['block_hours'], 1)} | {freed} | {_fmt(p['tasks_scheduled'], 1)} "
            f"| {_fmt(p['priority_fulfilled_pct'], 1)} | {given} | {_fmt(p['deferred_risk_pct'], 1)} "
            f"| {_fmt(p['clubbed_blocks'], 1)} | {optimal} |"
        )
    add("")


def render_same_work(result: Dict[str, Any], add: Callable[[str], None], show_fixture: bool = True) -> None:
    """The "Same work, less track" section."""
    sw = result.get("same_work")
    if not sw or not sw.get("scenarios"):
        return
    n = sw["scenarios"]
    add("##### Same work, less track")
    add("")
    add(
        "With at least the work the best greedy plan does, how much track time does IBPS give back? Same-work mode "
        "(`work_floor=\"best_baseline\"`) runs the three baselines first and gives CP-SAT hard floors: critical tasks "
        "done ≥ the best baseline's, priority fulfilled ≥ the best baseline's (in the objective's integer priority "
        "units) and every critical task that all three baselines schedule stays scheduled. The possession-hour pass "
        "then minimises block-hours under those floors, with no floor on the first-pass objective. "
        "\"Hours freed\" is the strongest baseline's block-hours (the fewest of the three) minus the same-work plan's; "
        "work changes are the same-work plan minus the best baseline on that measure; critical tasks and priority "
        "cannot be negative (the benchmark asserts it). Task count is not floored: the plan may do fewer, "
        "higher-priority tasks than the busiest baseline. "
        f"A plan meeting the floors was found in {sw['feasible']} of {n} scenarios ({sw['optimal_runs']} OPTIMAL); "
        f"no plan meeting the floors in {sw['no_plan']} (proven infeasible: {sw['infeasible']}; "
        f"stopped at the solver limit before finding one: {sw['no_plan_within_budget']})."
        + (
            f" Same work with no more track than the cheapest baseline is infeasible in {sw['needs_more_track']} "
            f"more scenarios ({sw['needs_more_track_proven']} proven: the same-work plan is OPTIMAL, so the fewest "
            "block-hours that meet the floors exceed the cheapest baseline's, whose plan does less work than the "
            "floors). Those scenarios stay in the statistics below with their negative hours freed."
            if sw.get("needs_more_track") else ""
        )
    )
    add("")
    if not sw["feasible"]:
        return
    add("| Measure (per scenario) | Mean | Median | 95% interval | Lowest | Same work better / equal / worse |")
    add("|---|---:|---:|---:|---:|---:|")
    h, c = sw["hours_freed"], sw["hours_vs_baseline"]
    add(
        f"| Block-hours freed vs strongest baseline (h) | **{_fmt(h['mean'], 1)}** | {_fmt(h['median'], 1)} "
        f"| {_interval(h, 1, signed=True)} | {_fmt(h['min'], 1, signed=True)} "
        f"| {c['better']} / {c['equal']} / {c['worse']} |"
    )
    for key, label, dec in (
        ("critical_change", "Critical tasks done, change (tasks)", 1),
        ("priority_change_pts", "Priority fulfilled, change (pts)", 1),
        ("tasks_change", "Tasks scheduled, change (tasks; not floored)", 1),
    ):
        e = sw[key]
        add(
            f"| {label} | {_fmt(e['mean'], dec, signed=True)} | {_fmt(e['median'], dec, signed=True)} "
            f"| {_interval(e, dec, signed=True)} | {_fmt(e['min'], dec, signed=True)} "
            f"| {e['better']} / {e['equal']} / {e['worse']} |"
        )
    add("")
    b, o = sw["baseline_block_hours"]["mean"], sw["same_work_block_hours"]["mean"]
    share = (b - o) / b * 100 if b else 0.0
    add(
        f"Mean block-hours: strongest baseline {_fmt(b, 1)} h, IBPS with the same work {_fmt(o, 1)} h, "
        f"so {_fmt(h['mean'], 1)} h ({_fmt(share, 1)}%) of possession handed back per scenario. "
        "Blocks are possessed for whole windows here (fixed-window model), so savings come in whole-block steps."
        + (" This is under 1 h per scenario: a small effect." if h["mean"] < 1.0 else "")
    )
    add("")
    ill = sw.get("illustrative") if show_fixture else None
    if ill:
        if ill["feasible"]:
            add(
                f"Demo fixture: {_fmt(ill['same_work_block_hours'], 1)} h of possession against "
                f"{_fmt(ill['baseline_block_hours'], 1)} h for the strongest baseline ({_fmt(ill['hours_freed'], 1)} h freed), "
                f"{_fmt(ill['critical_tasks_done'], 0)} critical tasks done against {_fmt(ill['baseline_critical_tasks_done'], 0)}, "
                f"priority fulfilled {_fmt(ill['priority_fulfilled_pct'], 1)}% against "
                f"{_fmt(ill['baseline_priority_fulfilled_pct'], 1)}%; {ill['tasks_scheduled']} tasks in "
                f"{ill['blocks_used']} blocks (solver status {ill['solver_status']})."
            )
        else:
            add(f"Demo fixture: no plan meets the floors (solver status {ill['solver_status']}).")
        add("")


def _stop_counts(stops: Dict[str, int]) -> str:
    return ", ".join(f"{name} {stops.get(name, 0)}" for name in PASS_STOPS)


def _gap_text(stats: Optional[Dict[str, Any]]) -> str:
    if not stats:
        return "not reported"
    return f"mean {_fmt(stats['mean'], 2)}%, largest {_fmt(stats['max'], 2)}% (over {stats['runs']} runs)"


def render_flexible(results: List[Dict[str, Any]], add: Callable[[str], None]) -> None:
    """The "Flexible timing (trimmed baselines)" section: one subsection per family run."""
    first = results[0]["settings"]
    add(f"#### {FLEXIBLE_SECTION_TITLE}")
    add("")
    add(
        "The tables above run the fixed-window model, where every used block is possessed for its whole window, by "
        "IBPS and by the baselines alike. The API's default profiles use flexible block timing instead: the solver "
        "picks each possession's start and length inside the traffic gaps. A baseline that keeps every block for its "
        "whole window cannot end a possession early, so measuring flexible IBPS against it would mostly count the "
        "saving from ending a block when its work is done. Here the baselines end their possessions too: each of the "
        "three greedy baselines places exactly the same tasks at the same times as above, and then each used block is "
        "possessed only from its first task start to its last task end, snapped out to the "
        f"{first['slot_minutes']}-minute grid, at least {_fmt(first['min_block_minutes'] / 60, 0)} h long and inside "
        "a traffic gap with no premium train (`trim_possessions` in `backend/app/optimization/baseline.py`; a block "
        "whose tasks fit in no gap would keep its whole window and is counted below). IBPS runs with "
        "`block_timing=\"flexible\"` at 0% work slack (no work-slack levels or same-work run in this mode), "
        f"{first['solver_workers']} workers in deterministic interleaved mode, a fixed budget per pass of "
        f"{first['deterministic_time_budget_per_pass']:g} deterministic-time units (a stop that does not depend on "
        f"machine speed) with a {first['time_limit_seconds_per_pass']:g} s wall-clock limit as a backstop. "
        "\"Strongest baseline\" is the best of the three trimmed baselines on each KPI, as above."
    )
    add("")
    for result in results:
        render_flexible_family(result, add)


# Work KPIs listed in the flexible headline, after the track-time result.
HEADLINE_WORK_KPIS = ("critical_tasks_done", "clubbed_blocks", "priority_fulfilled_pct", "deferred_risk_pct",
                      "time_utilisation_pct")


def flexible_headline(result: Dict[str, Any]) -> str:
    """The lead of a flexible family: track time against the strongest trimmed baseline, then the work KPIs.

    Every number comes from result["summary"]; the wording follows the sign (less / more track) and says when
    the 95% interval of the block-hour change includes zero.
    """
    kpis = {k.key: k for k in KPIS}
    e = result["summary"]["block_hours"]
    d = e["difference"]
    c = e["optimiser_vs_baseline"]
    change = d["mean"]
    text = (
        f"Headline (means per scenario, IBPS with flexible timing against the strongest trimmed baseline): IBPS "
        f"uses {_fmt(abs(change), 1)} h {'less' if change <= 0 else 'more'} track "
        f"({_fmt(e['optimiser']['mean'], 1)} h against {_fmt(e['baseline']['mean'], 1)} h; 95% interval of the "
        f"change {_interval(d, 1, signed=True)} h), with fewer block-hours in {c.get('better', 0)} scenarios, the "
        f"same in {c.get('equal', 0)} and more in {c.get('worse', 0)}"
    )
    if d["p2_5"] <= 0 <= d["p97_5"]:
        text += ": the interval includes zero, so the track-time difference from trimmed baselines is small"
    text += ". Work KPIs, change (IBPS better / equal / worse): "
    parts = []
    for key in HEADLINE_WORK_KPIS:
        kpi, w = kpis[key], result["summary"][key]
        cw = w["optimiser_vs_baseline"]
        parts.append(
            f"{kpi.label.lower()} {_fmt(w['difference']['mean'], kpi.decimals, signed=True)} {_diff_unit(kpi)} "
            f"({cw.get('better', 0)} / {cw.get('equal', 0)} / {cw.get('worse', 0)})"
        )
    return text + "; ".join(parts) + "."


def render_flexible_family(result: Dict[str, Any], add: Callable[[str], None]) -> None:
    s, solver, trim = result["settings"], result["solver"], result["trimming"]
    n = s["scenarios"]
    add(f"##### {family_title(result)}")
    add("")
    add(flexible_headline(result))
    add("")
    status = ", ".join(f"{count} {name}" for name, count in solver["status_counts"].items())
    not_optimal = sum(c for name, c in solver["status_counts"].items() if name != "OPTIMAL")
    fallback = sum(b["trimmed_fallback_blocks"] for b in trim["baselines"].values())
    add(
        f"The same {n} scenarios (same seeds) as the {FAMILY_NAMES[_family(result)]} family above. "
        f"Optimiser status: {status}. How pass 1 (weighted objective) stopped: {_stop_counts(solver['primary_pass_stops'])}; "
        f"pass 2 (possession hours) stopped: {_stop_counts(solver['possession_pass_stops'])}"
        + (f"; pass 2 not applied: {solver['possession_pass_not_applied']}" if solver["possession_pass_not_applied"] else "")
        + f". Optimality gap, pass 1: {_gap_text(solver['primary_pass_gap_pct'])}; pass 2: "
        f"{_gap_text(solver['possession_pass_gap_pct'])} (proven optimal passes count as 0%). "
        + (
            f"{not_optimal} of {n} runs are not proven optimal: IBPS might do better with a larger budget, and with "
            "several search workers a run that stops at the budget is not guaranteed to stop at the same plan every "
            "time. "
            if not_optimal else ""
        )
        + f"Baseline blocks whose tasks fit in no traffic gap (kept whole): {fallback}."
    )
    add("")
    add("| KPI | Strongest trimmed baseline mean | Strongest trimmed baseline median "
        "| Strongest trimmed baseline 95% interval | IBPS flexible mean | IBPS flexible median "
        "| IBPS flexible 95% interval | Change: mean | Change: 95% interval | IBPS better / equal / worse |")
    add("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for kpi in KPIS:
        e = result["summary"][kpi.key]
        dec = kpi.decimals
        if kpi.timing:
            counts = "n/a (timing)"
        else:
            c = e["optimiser_vs_baseline"]
            counts = f"{c.get('better', 0)} / {c.get('equal', 0)} / {c.get('worse', 0)}"
        add(
            f"| {kpi.label} ({kpi.unit}; {_direction(kpi)}) "
            f"| {_fmt(e['baseline']['mean'], dec)} | {_fmt(e['baseline']['median'], dec)} "
            f"| {_interval(e['baseline'], dec)} "
            f"| **{_fmt(e['optimiser']['mean'], dec)}** | {_fmt(e['optimiser']['median'], dec)} "
            f"| {_interval(e['optimiser'], dec)} "
            f"| {_fmt(e['difference']['mean'], dec, signed=True)} {_diff_unit(kpi)} "
            f"| {_interval(e['difference'], dec, signed=True)} | {counts} |"
        )
    add("")
    add(
        "How much of the possession saving is just trimming: mean block-hours per scenario with whole windows and with "
        "trimmed possessions, for each baseline and for the strongest one (the fewest block-hours of the three in each "
        "scenario), against IBPS with flexible timing."
    )
    add("")
    add("| Planner | Whole windows (h) | Trimmed (h) | Blocks kept whole |")
    add("|---|---:|---:|---:|")
    for name in BASELINE_STRATEGIES:
        b = trim["baselines"][name]
        add(f"| {BASELINE_NAMES[name]} | {_fmt(b['whole_window_block_hours'], 1)} | {_fmt(b['trimmed_block_hours'], 1)} "
            f"| {b['trimmed_fallback_blocks']} |")
    add(f"| Strongest baseline | {_fmt(trim['strongest_whole_window_block_hours'], 1)} "
        f"| {_fmt(trim['strongest_trimmed_block_hours'], 1)} | – |")
    add(f"| **IBPS, flexible timing** | – | **{_fmt(trim['ibps_flexible_block_hours'], 1)}** | – |")
    add("")
    add("All three trimmed baselines, mean per KPI across scenarios:")
    add("")
    names = [BASELINE_NAMES[name] for name in BASELINE_STRATEGIES]
    add("| KPI | " + " | ".join(f"{nm} (trimmed) mean" for nm in names) + " | IBPS flexible mean | Strongest in ("
        + " / ".join(names) + ") |")
    add("|---|" + "---:|" * (len(names) + 2))
    for kpi in KPIS:
        e = result["summary"][kpi.key]
        dec = kpi.decimals
        means = " | ".join(_fmt(e["baselines"][name]["mean"], dec) for name in BASELINE_STRATEGIES)
        picked = "n/a (timing)" if kpi.timing else " / ".join(
            str(e["strongest_baseline_counts"][name]) for name in BASELINE_STRATEGIES
        )
        add(f"| {kpi.label} ({kpi.unit}; {_direction(kpi)}) | {means} | **{_fmt(e['optimiser']['mean'], dec)}** | {picked} |")
    add("")
    ill = result["illustrative_scenario"]
    bs, b, o = ill["baselines"], ill["baseline"], ill["optimiser"]
    sched = "; ".join(
        f"{BASELINE_NAMES[name]} {bs[name]['tasks_scheduled']} tasks in {bs[name]['blocks_used']} blocks, "
        f"{_fmt(bs[name]['whole_window_block_hours'], 2)} h whole windows, {_fmt(bs[name]['block_hours'], 2)} h trimmed"
        for name in BASELINE_STRATEGIES
    )
    add(
        f"Demo fixture, same settings: {sched}. IBPS with flexible timing schedules {o['tasks_scheduled']} tasks in "
        f"{o['blocks_used']} blocks, {_fmt(o['block_hours'], 2)} h (solver status {o['solver_status']}; passes "
        f"stopped: {o['primary_pass_stop']} / {o['possession_pass_stop']}). {train_conflicts_sentence(bs, o)}".rstrip()
    )
    add("")
    add("| KPI | " + " | ".join(f"{nm} (trimmed)" for nm in names) + " | Strongest trimmed baseline | IBPS flexible | Change |")
    add("|---|" + "---:|" * (len(names) + 3))
    for kpi in KPIS:
        bv, ov = b[kpi.key], o[kpi.key]
        if ov == bv:
            diff = "no change"
        else:
            dec = 0 if kpi.count else (2 if kpi.key == "block_hours" else kpi.decimals)
            diff = f"{_fmt(ov - bv, dec, signed=True)} {_diff_unit(kpi)}"
        each = " | ".join(_hours_value(kpi, bs[name][kpi.key]) for name in BASELINE_STRATEGIES)
        add(f"| {kpi.label} | {each} | {_hours_value(kpi, bv)} | **{_hours_value(kpi, ov)}** | {diff} |")
    add("")


def _hours_value(kpi: Kpi, value: float) -> str:
    """_value, with block-hours to 2 decimals (trimmed possessions are on a 15-minute grid)."""
    if kpi.key == "block_hours":
        return f"{_fmt(value, 2)} h"
    return _value(kpi, value)


def _direction(kpi: Kpi) -> str:
    return "higher is better" if kpi.higher_is_better else "lower is better"


# ---------------------------------------------------------------------------
# Output files and README
# ---------------------------------------------------------------------------

def result_key(result: Dict[str, Any]) -> str:
    """load_results key of a result: its family, with "_flexible" for --block-timing flexible."""
    return _family(result) + ("_flexible" if is_flexible(result) else "")


def result_file(result: Dict[str, Any]) -> str:
    return (FLEXIBLE_RESULT_FILES if is_flexible(result) else RESULT_FILES)[_family(result)]


def load_results(output_dir: Path) -> Dict[str, Dict[str, Any]]:
    """Every committed result in output_dir, keyed by result_key (family, or family_flexible)."""
    out = {}
    for suffix, files in (("", RESULT_FILES), ("_flexible", FLEXIBLE_RESULT_FILES)):
        for family, name in files.items():
            path = output_dir / name
            if path.exists():
                out[family + suffix] = json.loads(path.read_text(encoding="utf-8"))
    return out


def write_outputs(result: Dict[str, Any], output_dir: Path) -> Tuple[Path, Path]:
    """Write this family's JSON (and, for the loose family, tradeoff.json), then render
    benchmark.md from every family's JSON in output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    family = _family(result)
    json_path = output_dir / result_file(result)
    md_path = output_dir / "benchmark.md"
    json_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if family == FAMILY_LOOSE and not is_flexible(result):
        (output_dir / TRADEOFF_FILE).write_text(json.dumps(tradeoff_file(result), indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(*load_results(output_dir).values()), encoding="utf-8")
    return json_path, md_path


def extract_readme_block(readme_text: str) -> str:
    """Text between README_START and README_END (exclusive, without the newline after START)."""
    start = readme_text.index(README_START) + len(README_START)
    end = readme_text.index(README_END, start)
    return readme_text[start:end].removeprefix("\n")


def replace_readme_block(readme_text: str, markdown: str) -> str:
    start = readme_text.index(README_START) + len(README_START)
    end = readme_text.index(README_END, start)
    return readme_text[:start] + "\n" + markdown + readme_text[end:]


def update_readme(markdown: str, readme_path: Path = README_PATH) -> None:
    text = readme_path.read_text(encoding="utf-8")
    readme_path.write_text(replace_readme_block(text, markdown), encoding="utf-8")


def _slack_list(text: str) -> Tuple[float, ...]:
    try:
        return normalise_slacks(float(part) for part in text.split(",") if part.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.benchmark",
        description="Benchmark the IBPS optimiser against three greedy baselines on seeded synthetic scenarios.",
    )
    parser.add_argument("--family", choices=FAMILIES, default=FAMILY_LOOSE,
                        help="scenario family: loose (generate_synthetic_scenario, 3 days) or tight "
                             "(generate_tight_scenario, 7 days, capacity-tight; ignores --tasks and --corridors)")
    parser.add_argument("--block-timing", choices=BLOCK_TIMING_CHOICES, default=BLOCK_TIMING_FIXED,
                        help="fixed (default): the main tables, whole-window possessions for IBPS and baselines; "
                             "flexible: IBPS with flexible block timing at 0%% work slack against the baselines with "
                             "trimmed possessions (writes benchmark_flexible*.json; ignores --slack)")
    parser.add_argument("--scenarios", type=int, default=DEFAULT_SCENARIOS, help="number of synthetic scenarios")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="master seed for the scenario seeds")
    parser.add_argument("--tasks", type=int, default=DEFAULT_TASKS, help="tasks per scenario")
    parser.add_argument("--corridors", type=int, default=DEFAULT_CORRIDORS,
                        help=f"corridors per scenario (1-{len(SYNTHETIC_CORRIDORS)})")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="CP-SAT search workers")
    parser.add_argument("--time-limit", type=float, default=DEFAULT_TIME_LIMIT_SECONDS,
                        help="CP-SAT time limit per pass in seconds (results are reproducible only below it)")
    parser.add_argument("--deterministic-budget", type=float, default=DEFAULT_DETERMINISTIC_BUDGET,
                        help="CP-SAT deterministic-time budget per pass (a stop independent of machine speed for "
                             f"passes that do not prove optimality; default {DEFAULT_DETERMINISTIC_BUDGET:g})")
    parser.add_argument("--slack", type=_slack_list, default=DEFAULT_SLACKS,
                        help="comma-separated IBPS work slack levels in %% for the trade-off table "
                             f"(0 to {MAX_WORK_SLACK_PCT:g}; 0 is always included; default "
                             + ",".join(slack_key(v) for v in DEFAULT_SLACKS) + ")")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR,
                        help="where to write benchmark.json and benchmark.md (default: <repo>/results)")
    parser.add_argument("--update-readme", action="store_true",
                        help="replace the generated block in README.md with benchmark.md")
    parser.add_argument("--quiet", action="store_true", help="no per-scenario progress output")
    parser.add_argument("--render-only", action="store_true",
                        help="solve nothing: re-render benchmark.md from the JSON files in --output-dir "
                             "(and the README block with --update-readme)")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.scenarios < 1:
        parser.error("--scenarios must be at least 1")
    if not 1 <= args.corridors <= len(SYNTHETIC_CORRIDORS):
        parser.error(f"--corridors must be between 1 and {len(SYNTHETIC_CORRIDORS)}")
    if args.tasks < 1 or args.workers < 1 or args.time_limit <= 0 or args.deterministic_budget <= 0:
        parser.error("--tasks and --workers must be at least 1; --time-limit and --deterministic-budget must be positive")

    if args.render_only:
        results = load_results(args.output_dir)
        if not results:
            parser.error(f"--render-only: no benchmark JSON in {args.output_dir}")
        md_path = args.output_dir / "benchmark.md"
        md_path.write_text(render_markdown(*results.values()), encoding="utf-8")
        print(f"Wrote {md_path}")
        if args.update_readme:
            update_readme(md_path.read_text(encoding="utf-8"))
            print(f"Updated {README_PATH}")
        return 0

    progress = None if args.quiet else (lambda msg: print(msg, file=sys.stderr, flush=True))
    if args.block_timing == BLOCK_TIMING_FLEXIBLE:
        if not any((args.output_dir / name).exists() for name in RESULT_FILES.values()):
            parser.error(f"--block-timing flexible: run the fixed-window benchmark into {args.output_dir} first "
                         "(benchmark.md needs its tables)")
        result = run_flexible_benchmark(
            scenarios=args.scenarios,
            seed=args.seed,
            n_tasks=args.tasks,
            n_corridors=args.corridors,
            workers=args.workers,
            time_limit_seconds=args.time_limit,
            progress=progress,
            family=args.family,
            deterministic_budget=args.deterministic_budget,
        )
    else:
        result = run_benchmark(
            scenarios=args.scenarios,
            seed=args.seed,
            n_tasks=args.tasks,
            n_corridors=args.corridors,
            workers=args.workers,
            time_limit_seconds=args.time_limit,
            progress=progress,
            slacks=args.slack,
            family=args.family,
            deterministic_budget=args.deterministic_budget,
        )
    json_path, md_path = write_outputs(result, args.output_dir)
    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")
    if args.family == FAMILY_LOOSE and args.block_timing == BLOCK_TIMING_FIXED:
        print(f"Wrote {md_path.parent / TRADEOFF_FILE}")
    print(f"Total run time: {result['total_runtime_s']:.0f} s")

    not_optimal = {k: v for k, v in result["optimiser_status_counts"].items() if k != "OPTIMAL"}
    if not_optimal:
        print(f"WARNING: not every optimiser run was proven optimal ({not_optimal}); those runs are "
              "not guaranteed to repeat exactly: with several search workers a pass that stops at the "
              "deterministic-time budget can stop at a slightly different point on another run.", file=sys.stderr)

    if args.update_readme:
        update_readme(md_path.read_text(encoding="utf-8"))
        print(f"Updated {README_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
