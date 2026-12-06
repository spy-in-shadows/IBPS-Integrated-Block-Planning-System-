"""
Work slack (P20): the possession-hour pass gives up nothing by default (retention 1.0), and
more slack never costs more block-hours.

At 0% slack the optimiser's priority fulfilled is higher than the strongest baseline's on
average over the 100 benchmark
scenarios (the weighted objective is not priority alone, so a greedy planner can edge ahead
on a single scenario). On the demo fixture it is not (P29): the fixture's real KYN-KJT
trains run through every night block, and the optimiser leaves low-value work unscheduled
rather than disrupt them, while the greedy baselines book it; this module therefore no
longer checks the fixture's priority against the baselines. Block-hours do not increase as the
slack grows from 0% to 1%, 3% and 5% (ties allowed), on the fixture and on the first three
benchmark scenarios. Runs with the benchmark's settings
(fixed windows, deterministic search) so the results are reproducible.
"""

import json
from pathlib import Path

import pytest

from app import benchmark
from app.config import (
    AppConfig,
    MAX_WORK_SLACK_PCT,
    PossessionPassSettings,
    retention_ratio_for_slack,
    work_slack_pct,
)
from app.data.generator import generate_synthetic_scenario, get_demo_fixture_data

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial

SLACKS = (0.0, 1.0, 3.0, 5.0)
CONFIG = benchmark.benchmark_config(workers=8, time_limit_seconds=120.0)


def test_default_gives_up_no_work():
    assert PossessionPassSettings().objective_retention_ratio == 1.0
    assert AppConfig().possession_pass.objective_retention_ratio == 1.0


def test_slack_and_retention_ratio_convert_both_ways():
    assert retention_ratio_for_slack(0) == 1.0
    assert retention_ratio_for_slack(3) == 0.97
    assert retention_ratio_for_slack(MAX_WORK_SLACK_PCT) == 0.9
    assert work_slack_pct(0.97) == pytest.approx(3.0)
    for bad in (-0.1, MAX_WORK_SLACK_PCT + 0.1):
        with pytest.raises(ValueError):
            retention_ratio_for_slack(bad)


BENCHMARK_JSON = Path(__file__).resolve().parents[2] / "results" / "benchmark.json"


def _check(result, priority_at_least_every_baseline=False):
    ibps = result["ibps_slack"]
    assert result["optimiser"] == ibps["0"]
    if priority_at_least_every_baseline:
        for name, values in result["baselines"].items():
            assert ibps["0"]["priority_fulfilled_pct"] >= values["priority_fulfilled_pct"], name
    hours = [ibps[benchmark.slack_key(s)]["block_hours"] for s in SLACKS]
    assert hours == sorted(hours, reverse=True), hours


def test_demo_fixture():
    tasks, blocks, trains, goods, _ = get_demo_fixture_data()
    _check(benchmark.run_scenario(tasks, blocks, trains, goods, config=CONFIG, slacks=SLACKS))


@pytest.mark.parametrize("seed", benchmark.scenario_seeds(benchmark.DEFAULT_SEED, 3))
def test_seeded_scenarios(seed):
    data = generate_synthetic_scenario(seed, n_tasks=benchmark.DEFAULT_TASKS, n_corridors=benchmark.DEFAULT_CORRIDORS)
    _check(benchmark.run_scenario(*data, config=CONFIG, slacks=SLACKS))


def test_benchmark_priority_at_zero_slack_beats_the_strongest_baseline_on_average():
    summary = json.loads(BENCHMARK_JSON.read_text())["summary"]["priority_fulfilled_pct"]
    assert summary["optimiser"]["mean"] > summary["baseline"]["mean"]
    counts = summary["optimiser_vs_baseline"]
    assert counts["better"] > counts["worse"]
