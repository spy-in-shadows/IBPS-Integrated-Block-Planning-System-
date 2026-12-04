"""
Tests for the benchmark script (app.benchmark) and the seeded scenario generator it uses.

The smoke run uses 2 scenarios and two work-slack levels (0% and 3%) so the whole file stays
fast (about 20 s).
"""

import json
import random

import pytest

from app import benchmark
from app.config import SolverSettings
from app.data.generator import (
    SYNTHETIC_CORRIDORS,
    generate_full_synthetic_dataset,
    generate_synthetic_scenario,
)
from app.data.loader import GENERATED_PATH, serialize_model_list

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = pytest.mark.serial

BASELINES = ["siloed", "priority_first", "round_robin"]

KPI_KEYS = [
    "critical_tasks_done",
    "clubbed_blocks",
    "block_hours",
    "track_availability_pct",
    "deferred_risk_pct",
    "time_utilisation_pct",
    "priority_fulfilled_pct",
    "solve_time_s",
]


@pytest.fixture(scope="module")
def smoke_run(tmp_path_factory):
    """Run the CLI once with 2 scenarios into a temp dir; return (result dict, markdown, output dir)."""
    out = tmp_path_factory.mktemp("benchmark")
    exit_code = benchmark.main(
        ["--scenarios", "2", "--seed", "42", "--slack", "3", "--output-dir", str(out), "--quiet"]
    )
    assert exit_code == 0
    result = json.loads((out / "benchmark.json").read_text())
    markdown = (out / "benchmark.md").read_text()
    return result, markdown, out


# ---------------------------------------------------------------------------
# Smoke run (2 scenarios)
# ---------------------------------------------------------------------------

def test_smoke_run_writes_json_and_markdown(smoke_run):
    result, markdown, out = smoke_run
    assert (out / "benchmark.json").exists() and (out / "benchmark.md").exists()
    assert result["settings"]["scenarios"] == 2
    assert result["settings"]["seed"] == 42
    assert len(result["scenarios"]) == 2
    assert result["command"] == "python -m app.benchmark --scenarios 2 --seed 42 --slack 0,3"
    assert result["settings"]["work_slack_pct"] == [0.0, 3.0]
    # The markdown file is exactly what render_markdown produces from the JSON.
    assert markdown == benchmark.render_markdown(result)
    assert "#### 2 seeded synthetic scenarios" in markdown
    assert "#### Illustrative scenario: demo fixture" in markdown


def test_smoke_run_reports_mean_median_and_interval_for_every_kpi(smoke_run):
    result, markdown, _ = smoke_run
    assert list(result["summary"]) == KPI_KEYS
    for key in KPI_KEYS:
        entry = result["summary"][key]
        for side in ("baseline", "optimiser", "difference"):
            stats = entry[side]
            assert set(stats) == {"mean", "median", "p2_5", "p97_5"}
            assert stats["p2_5"] <= stats["median"] <= stats["p97_5"]
            assert stats["p2_5"] <= stats["mean"] <= stats["p97_5"]
        assert set(entry["baselines"]) == set(BASELINES)
        for stats in entry["baselines"].values():
            assert set(stats) == {"mean", "median", "p2_5", "p97_5"}
        if key != "solve_time_s":
            assert sum(entry["optimiser_vs_baseline"].values()) == 2
            assert list(entry["strongest_baseline_counts"]) == BASELINES
            assert sum(entry["strongest_baseline_counts"].values()) == 2
        assert entry["label"] in markdown


def test_smoke_run_compares_with_the_strongest_of_all_three_baselines(smoke_run):
    result, markdown, _ = smoke_run
    for scenario in result["scenarios"] + [result["illustrative_scenario"]]:
        assert list(scenario["baselines"]) == BASELINES
        for kpi in benchmark.KPIS:
            values = [scenario["baselines"][name][kpi.key] for name in BASELINES]
            best = max(values) if kpi.higher_is_better else min(values)
            assert scenario["baseline"][kpi.key] == best
            if not kpi.timing:
                name = scenario["strongest_baseline"][kpi.key]
                assert scenario["baselines"][name][kpi.key] == best
    # results/benchmark.md shows all three baselines.
    for label in benchmark.BASELINE_NAMES.values():
        assert f"{label} mean" in markdown
    assert "##### All three baselines" in markdown
    assert "Strongest baseline mean" in markdown


def test_smoke_run_scenarios_are_solved_and_sane(smoke_run):
    result, _, _ = smoke_run
    assert result["optimiser_status_counts"] == {"OPTIMAL": 2}
    for scenario in result["scenarios"]:
        assert scenario["tasks"] == benchmark.DEFAULT_TASKS
        for kpis in [scenario["optimiser"], *scenario["baselines"].values()]:
            assert 0 <= kpis["critical_tasks_done"] <= scenario["critical_tasks_total"]
            assert 0.0 <= kpis["track_availability_pct"] <= 100.0
            assert 0.0 <= kpis["deferred_risk_pct"] <= 100.0
            assert 0.0 <= kpis["priority_fulfilled_pct"] <= 100.0
            assert kpis["solve_time_s"] >= 0.0
        # The optimiser never clears fewer critical tasks than the strongest greedy baseline.
        assert scenario["optimiser"]["critical_tasks_done"] >= scenario["baseline"]["critical_tasks_done"]


def test_illustrative_scenario_is_the_demo_fixture(smoke_run):
    result, _, _ = smoke_run
    ill = result["illustrative_scenario"]
    assert ill["tasks"] == 29
    assert ill["blocks"] == 17
    assert ill["optimiser"]["solver_status"] == "OPTIMAL"
    assert ill["optimiser"]["block_hours"] <= ill["baseline"]["block_hours"]
    # The one-week fixture is built so that the comparison shows clubbing and keeping a
    # narrow-window critical task: at the default 0% work slack IBPS clubs more departments
    # at the same place than every baseline, and is at least as good as the strongest
    # baseline on critical tasks, priority fulfilled and deferred maintenance risk.
    assert ill["optimiser"]["clubbed_blocks"] > ill["baselines"]["siloed"]["clubbed_blocks"]
    assert ill["optimiser"]["clubbed_blocks"] > ill["baseline"]["clubbed_blocks"]
    assert ill["optimiser"]["critical_tasks_done"] >= ill["baseline"]["critical_tasks_done"]
    assert ill["optimiser"]["priority_fulfilled_pct"] >= ill["baseline"]["priority_fulfilled_pct"]
    assert ill["optimiser"]["deferred_risk_pct"] <= ill["baseline"]["deferred_risk_pct"]


def test_same_seed_gives_identical_numbers_except_timings(smoke_run):
    first, _, _ = smoke_run
    second = benchmark.run_benchmark(scenarios=2, seed=42, slacks=(0, 3))
    assert benchmark.strip_timings(first) == benchmark.strip_timings(second)


def test_smoke_run_writes_the_tradeoff(smoke_run):
    result, markdown, out = smoke_run
    tradeoff = json.loads((out / benchmark.TRADEOFF_FILE).read_text())
    assert tradeoff == benchmark.tradeoff_file(result)
    assert tradeoff["synthetic"] is True
    assert [p["key"] for p in tradeoff["points"]] == ["ibps_0", "ibps_3", "ibps_same_work", *BASELINES]
    for scenario in result["scenarios"]:
        # The default IBPS run is the 0% one; more slack never costs block-hours.
        assert scenario["optimiser"] == scenario["ibps_slack"]["0"]
        assert scenario["ibps_slack"]["3"]["block_hours"] <= scenario["ibps_slack"]["0"]["block_hours"]
    ibps0, ibps3 = tradeoff["points"][:2]
    assert ibps0["block_hours_freed"] == 0 and ibps0["objective_retention_ratio"] == 1.0
    assert ibps3["objective_retention_ratio"] == 0.97
    assert ibps3["block_hours_freed"] == pytest.approx(ibps0["block_hours"] - ibps3["block_hours"], abs=1e-3)
    assert "##### Trade-off: work slack against track time" in markdown
    assert "| **IBPS, 0% work slack** |" in markdown and "| IBPS, 3% work slack |" in markdown


def test_smoke_run_has_the_same_work_run(smoke_run):
    result, markdown, out = smoke_run
    for scenario in result["scenarios"]:
        run, change = scenario["ibps_same_work"], scenario["same_work_change"]
        assert change["feasible"] and run["solver_status"] == "OPTIMAL"
        assert change["hours_freed"] == pytest.approx(scenario["baseline"]["block_hours"] - run["block_hours"])
        assert change["critical_change"] >= 0 and change["priority_points_change"] >= 0
    sw = result["same_work"]
    assert sw["scenarios"] == 2 and sw["infeasible"] == 0
    assert sw["illustrative"]["feasible"]
    assert "##### Same work, less track" in markdown
    assert "| IBPS, same work as best baseline |" in markdown
    point = next(p for p in result["tradeoff"]["points"] if p["key"] == "ibps_same_work")
    assert point["kind"] == "ibps_same_work" and point["scenarios"] == 2


def test_same_work_check_rejects_less_work():
    ok = {"feasible": True, "critical_change": 0, "priority_points_change": 3, "priority_change_pts": 0.1}
    benchmark.check_same_work(ok, "x")
    benchmark.check_same_work({"feasible": False}, "x")
    with pytest.raises(AssertionError, match="less work"):
        benchmark.check_same_work({**ok, "critical_change": -1}, "x")


def test_committed_same_work_plans_do_at_least_the_best_baselines_work_with_no_more_track():
    """Acceptance (P25): in every benchmark scenario the same-work plan has critical tasks and
    priority fulfilled >= the best baseline's and block-hours <= the best baseline's, or the
    scenario is counted as infeasible and the count is shown in benchmark.md."""
    result = json.loads((benchmark.DEFAULT_OUTPUT_DIR / "benchmark.json").read_text())
    markdown = (benchmark.DEFAULT_OUTPUT_DIR / "benchmark.md").read_text()
    infeasible = more_track = 0
    for s in [*result["scenarios"], result["illustrative_scenario"]]:
        run, best, change = s["ibps_same_work"], s["baseline"], s["same_work_change"]
        if not change["feasible"]:
            assert run["solver_status"] not in benchmark.SOLVED
            infeasible += s is not result["illustrative_scenario"]
            continue
        assert run["critical_tasks_done"] >= best["critical_tasks_done"], s.get("index")
        assert run["priority_fulfilled_pct"] >= best["priority_fulfilled_pct"], s.get("index")
        assert run["priority_points"] >= max(b["priority_points"] for b in s["baselines"].values()), s.get("index")
        if run["block_hours"] > best["block_hours"]:
            # Same work with no more track is infeasible here; proven because the
            # same-work plan (fewest block-hours meeting the floors) is OPTIMAL.
            assert run["solver_status"] == "OPTIMAL", s.get("index")
            more_track += s is not result["illustrative_scenario"]
    sw = result["same_work"]
    assert sw["scenarios"] == len(result["scenarios"])
    assert sw["infeasible"] == infeasible
    assert sw["needs_more_track"] == sw["needs_more_track_proven"] == more_track
    assert sw["hours_vs_baseline"]["worse"] == more_track
    assert sw["critical_change"]["min"] >= 0 and sw["priority_change_pts"]["min"] >= 0
    section = markdown.split("##### Same work, less track", 1)[1].split("#####", 1)[0]
    assert f"infeasible: {infeasible}." in section
    if more_track:
        assert f"is infeasible in {more_track} more scenarios ({more_track} proven" in section
    assert "| IBPS, same work as best baseline |" in markdown


def test_slack_flag_parses_and_validates():
    assert benchmark._slack_list("5,1,3") == (0.0, 1.0, 3.0, 5.0)
    assert benchmark.normalise_slacks(()) == (0.0,)
    with pytest.raises(ValueError):
        benchmark.normalise_slacks([11])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def test_scenario_seeds_are_seeded_and_prefix_stable():
    assert benchmark.scenario_seeds(42, 100)[:2] == benchmark.scenario_seeds(42, 2)
    assert benchmark.scenario_seeds(42, 5) == benchmark.scenario_seeds(42, 5)
    assert benchmark.scenario_seeds(42, 5) != benchmark.scenario_seeds(43, 5)


def test_percentile_and_summary():
    values = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert benchmark.percentile(values, 0.5) == 3.0
    assert benchmark.percentile(values, 0.0) == 1.0
    assert benchmark.percentile(values, 1.0) == 5.0
    assert benchmark.percentile(values, 0.025) == pytest.approx(1.1)
    assert benchmark.percentile(values, 0.975) == pytest.approx(4.9)
    assert benchmark.summarise(values) == {"mean": 3.0, "median": 3.0, "p2_5": 1.1, "p97_5": 4.9}
    assert benchmark.summarise([7.0]) == {"mean": 7.0, "median": 7.0, "p2_5": 7.0, "p97_5": 7.0}
    with pytest.raises(ValueError):
        benchmark.percentile([], 0.5)


def test_strip_timings_removes_only_timing_fields():
    data = {"a": 1, "solve_time_s": 2.5, "nested": [{"solve_time_s": 0.1, "b": 2}], "total_runtime_s": 9}
    assert benchmark.strip_timings(data) == {"a": 1, "nested": [{"b": 2}]}


def test_benchmark_config_is_deterministic_and_ignores_env(monkeypatch):
    monkeypatch.setenv("IBPS_SOLVER_WORKERS", "1")
    monkeypatch.setenv("IBPS_SOLVER_TIME_LIMIT_SECONDS", "1")
    cfg = benchmark.benchmark_config(workers=8, time_limit_seconds=120.0)
    assert cfg.solver_settings.deterministic_search is True
    assert cfg.solver_settings.num_search_workers == 8
    assert cfg.solver_settings.time_limit_seconds == 120.0
    assert cfg.possession_pass.time_limit_seconds == 120.0
    # The API default stays non-deterministic (faster) parallel search.
    assert SolverSettings().deterministic_search is False


def test_cli_rejects_bad_arguments(tmp_path):
    with pytest.raises(SystemExit):
        benchmark.main(["--scenarios", "0", "--output-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        benchmark.main(["--corridors", str(len(SYNTHETIC_CORRIDORS) + 1), "--output-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        benchmark.main(["--slack", "0,12", "--output-dir", str(tmp_path)])


def test_update_readme_replaces_only_the_generated_block(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text(f"intro\n{benchmark.README_START}\nold table\n{benchmark.README_END}\noutro\n")
    benchmark.update_readme("new table\n", readme)
    text = readme.read_text()
    assert text == f"intro\n{benchmark.README_START}\nnew table\n{benchmark.README_END}\noutro\n"
    assert benchmark.extract_readme_block(text) == "new table\n"


# ---------------------------------------------------------------------------
# Committed results and README
# ---------------------------------------------------------------------------

def test_committed_markdown_is_generated_from_committed_json():
    results = benchmark.DEFAULT_OUTPUT_DIR
    result = json.loads((results / "benchmark.json").read_text())
    assert (results / "benchmark.md").read_text() == benchmark.render_markdown(result)


def test_committed_tradeoff_is_generated_from_committed_json():
    results = benchmark.DEFAULT_OUTPUT_DIR
    result = json.loads((results / "benchmark.json").read_text())
    assert json.loads((results / benchmark.TRADEOFF_FILE).read_text()) == benchmark.tradeoff_file(result)
    assert result["settings"]["work_slack_pct"] == [0.0, 1.0, 3.0, 5.0]


def test_readme_numbers_match_results_markdown_exactly():
    readme = benchmark.README_PATH.read_text()
    markdown = (benchmark.DEFAULT_OUTPUT_DIR / "benchmark.md").read_text()
    assert benchmark.extract_readme_block(readme) == markdown


# ---------------------------------------------------------------------------
# Scenario generator
# ---------------------------------------------------------------------------

def test_full_dataset_is_unchanged_by_the_scenario_generator():
    tasks, blocks, trains, goods = generate_full_synthetic_dataset(seed=42)
    committed = json.loads(GENERATED_PATH.read_text())
    assert serialize_model_list(tasks) == committed["tasks"]
    assert serialize_model_list(blocks) == committed["block_windows"]
    assert serialize_model_list(trains) == committed["train_movements"]
    assert serialize_model_list(goods) == committed["goods_forecast"]


def test_scenario_generator_is_seeded_sized_and_leaves_global_random_alone():
    random.seed(123)
    expected_next = random.random()
    random.seed(123)
    tasks, blocks, trains, goods = generate_synthetic_scenario(7, n_tasks=30, n_corridors=3)
    assert random.random() == expected_next  # global random state untouched

    assert len(tasks) == 30
    assert {b.corridor_id for b in blocks} == set(SYNTHETIC_CORRIDORS[:3])
    assert len(blocks) == 3 * 3 * 2  # corridors x days x (night, day)
    assert {t.corridor_id for t in tasks} <= set(SYNTHETIC_CORRIDORS[:3])

    again = generate_synthetic_scenario(7, n_tasks=30, n_corridors=3)
    other = generate_synthetic_scenario(8, n_tasks=30, n_corridors=3)
    assert serialize_model_list(again[0]) == serialize_model_list(tasks)
    assert serialize_model_list(other[0]) != serialize_model_list(tasks)

    with pytest.raises(ValueError):
        generate_synthetic_scenario(1, n_corridors=0)
    with pytest.raises(ValueError):
        generate_synthetic_scenario(1, n_tasks=0)
