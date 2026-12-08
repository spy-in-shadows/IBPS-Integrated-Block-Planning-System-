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
    demand_capacity_ratio,
    generate_full_synthetic_dataset,
    generate_synthetic_scenario,
    generate_tight_scenario,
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
    assert "#### Loose scenarios: 2 seeded three-day scenarios" in markdown
    assert "Capacity-tight" not in markdown  # only the family that was run (no tight JSON in the dir)
    assert not (out / "benchmark_tight.json").exists()
    assert result["family"] == "loose" and result["settings"]["family"] == "loose"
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
    assert ill["blocks"] == 29  # per-line blocks (P29); KYN-PUN's are its timetable's gaps (P30)
    assert ill["optimiser"]["solver_status"] == "OPTIMAL"
    assert ill["optimiser"]["block_hours"] <= ill["baseline"]["block_hours"]
    # The one-week fixture shows clubbing and keeping a narrow-window critical task: at the
    # default 0% work slack IBPS clubs more departments at the same place, on compatible
    # lines, than every baseline and clears at least the strongest baseline's critical
    # tasks. Since P30 KYN-PUN's windows are the real KYN-KJT timetable's gaps, which every
    # planner gets: no plan hits a train, and IBPS again matches the strongest baseline on
    # priority fulfilled and deferred risk. (P29, with trains in every KYN-PUN night block,
    # asserted fewer train conflicts instead and had removed those two claims.)
    assert ill["optimiser"]["clubbed_blocks"] > ill["baselines"]["siloed"]["clubbed_blocks"]
    assert ill["optimiser"]["clubbed_blocks"] > ill["baseline"]["clubbed_blocks"]
    assert ill["optimiser"]["critical_tasks_done"] >= ill["baseline"]["critical_tasks_done"]
    assert ill["optimiser"]["priority_fulfilled_pct"] >= ill["baseline"]["priority_fulfilled_pct"]
    assert ill["optimiser"]["deferred_risk_pct"] <= ill["baseline"]["deferred_risk_pct"]
    assert ill["optimiser"]["train_conflicts"] == 0
    assert all(b["train_conflicts"] == 0 for b in ill["baselines"].values())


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
    assert sw["scenarios"] == 2 and sw["no_plan"] == sw["infeasible"] == sw["no_plan_within_budget"] == 0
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


def _family_section(markdown, result):
    """The part of benchmark.md that belongs to one family's result."""
    return markdown.split(f"#### {benchmark.family_title(result)}\n", 1)[1].split("\n#### ", 1)[0]


@pytest.mark.parametrize("family", benchmark.FAMILIES)
def test_committed_same_work_plans_do_at_least_the_best_baselines_work_with_no_more_track(family):
    """Acceptance (P25): in every benchmark scenario the same-work plan has critical tasks and
    priority fulfilled >= the best baseline's and block-hours <= the best baseline's, or the
    scenario is counted as having no plan (proven infeasible, or stopped at the solver limit
    first) and the counts are shown in benchmark.md. P26: in both families."""
    result = json.loads((benchmark.DEFAULT_OUTPUT_DIR / benchmark.RESULT_FILES[family]).read_text())
    markdown = (benchmark.DEFAULT_OUTPUT_DIR / "benchmark.md").read_text()
    infeasible = unknown = more_track = 0
    for s in [*result["scenarios"], result["illustrative_scenario"]]:
        run, best, change = s["ibps_same_work"], s["baseline"], s["same_work_change"]
        if not change["feasible"]:
            assert run["solver_status"] not in benchmark.SOLVED
            if s is not result["illustrative_scenario"]:
                infeasible += run["solver_status"] == "INFEASIBLE"
                unknown += run["solver_status"] != "INFEASIBLE"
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
    assert sw["infeasible"] == infeasible and sw["no_plan_within_budget"] == unknown
    assert sw["no_plan"] == infeasible + unknown == sw["scenarios"] - sw["feasible"]
    assert sw["needs_more_track"] == sw["needs_more_track_proven"] == more_track
    assert sw["hours_vs_baseline"]["worse"] == more_track
    assert sw["critical_change"]["min"] >= 0 and sw["priority_change_pts"]["min"] >= 0
    section = _family_section(markdown, result).split("##### Same work, less track", 1)[1].split("#####", 1)[0]
    assert (
        f"no plan meeting the floors in {infeasible + unknown} (proven infeasible: {infeasible}; "
        f"stopped at the solver limit before finding one: {unknown})."
    ) in section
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
    assert cfg.solver_settings.deterministic_time_limit == benchmark.DEFAULT_DETERMINISTIC_BUDGET
    assert benchmark.benchmark_config(8, 120.0, None).solver_settings.deterministic_time_limit is None
    # The API default stays non-deterministic (faster) parallel search.
    assert SolverSettings().deterministic_search is False


def test_cli_rejects_bad_arguments(tmp_path):
    with pytest.raises(SystemExit):
        benchmark.main(["--scenarios", "0", "--output-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        benchmark.main(["--corridors", str(len(SYNTHETIC_CORRIDORS) + 1), "--output-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        benchmark.main(["--slack", "0,12", "--output-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        benchmark.main(["--family", "medium", "--output-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        benchmark.main(["--deterministic-budget", "0", "--output-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        benchmark.main(["--render-only", "--output-dir", str(tmp_path / "empty")])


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
    results = benchmark.load_results(benchmark.DEFAULT_OUTPUT_DIR)
    # P26: both families are committed; P27: and the loose family with flexible timing.
    assert set(results) == {"loose", "tight", "loose_flexible"}
    markdown = (benchmark.DEFAULT_OUTPUT_DIR / "benchmark.md").read_text()
    assert markdown == benchmark.render_markdown(*results.values())
    for result in results.values():
        assert result["settings"]["scenarios"] == 100 and result["settings"]["seed"] == 42
        assert f"{benchmark.family_title(result)}" in markdown
    assert "Demo fixture percentile in the capacity-tight family:" in markdown


def test_committed_tight_family_matches_its_generator_and_rules():
    """P26 acceptance: the committed tight family is generate_tight_scenario's, its scenarios are
    capacity-tight, and the fixture percentiles are recomputable from the per-scenario results."""
    result = json.loads((benchmark.DEFAULT_OUTPUT_DIR / "benchmark_tight.json").read_text())
    assert result["family"] == "tight"
    assert result["command"] == "python -m app.benchmark --family tight --scenarios 100 --seed 42"
    assert result["settings"]["deterministic_time_budget_per_pass"] == benchmark.DEFAULT_DETERMINISTIC_BUDGET
    seeds = benchmark.scenario_seeds(42, 100)
    assert [s["seed"] for s in result["scenarios"]] == seeds
    for s in result["scenarios"][:3]:
        tasks, blocks, _, _ = generate_tight_scenario(s["seed"])
        assert s["tasks"] == len(tasks) and s["blocks"] == len(blocks)
        assert s["demand_capacity_ratio"] == round(demand_capacity_ratio(tasks, blocks), 4)
    assert all(1.3 <= s["demand_capacity_ratio"] <= 1.6 for s in result["scenarios"])
    assert result["fixture_position"] == benchmark.fixture_position(result["scenarios"], result["illustrative_scenario"])
    for entry in result["fixture_position"].values():
        assert entry["less_favourable"] + entry["equal"] + entry["more_favourable"] == 100
        assert 0.0 <= entry["percentile"] <= 100.0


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


# ---------------------------------------------------------------------------
# Scenario families and the demo fixture's position (P26)
# ---------------------------------------------------------------------------

def _as_tight(result):
    """A copy of a loose smoke result relabelled as the tight family (rendering tests only)."""
    tight = json.loads(json.dumps(result))
    tight["family"] = tight["settings"]["family"] = "tight"
    tight["settings"]["tasks_per_scenario"] = None
    tight["settings"]["corridors_per_scenario"] = 4
    tight["command"] = tight["command"].replace("app.benchmark ", "app.benchmark --family tight ", 1)
    return tight


def test_smoke_run_records_scenario_shape_and_fixture_position(smoke_run):
    result, markdown, _ = smoke_run
    for s in result["scenarios"]:
        assert 0 < s["demand_capacity_ratio"] and 0 <= s["shared_section_share"] <= 1
    assert set(result["scenario_shape"]) == {"tasks", "blocks", "demand_capacity_ratio", "shared_section_share"}
    pos = result["fixture_position"]
    assert list(pos) == [k.key for k in benchmark.KPIS if not k.timing]
    ill = result["illustrative_scenario"]
    for key, entry in pos.items():
        assert entry["fixture_change"] == pytest.approx(ill["optimiser"][key] - ill["baseline"][key], abs=1e-4)
        assert entry["less_favourable"] + entry["equal"] + entry["more_favourable"] == 2
    assert "##### Where the demo fixture sits in this family" in markdown
    assert "Demo fixture percentile in the loose family:" in markdown


def test_fixture_position_counts_direction_and_ties():
    def scen(block_hours, priority):
        return {"optimiser": {**{k.key: 0.0 for k in benchmark.KPIS}, "block_hours": block_hours,
                              "priority_fulfilled_pct": priority},
                "baseline": {k.key: 0.0 for k in benchmark.KPIS}}
    scenarios = [scen(-4, 1), scen(-2, 2), scen(0, 3), scen(2, 4)]
    fixture = scen(-2, 5)
    pos = benchmark.fixture_position(scenarios, fixture)
    # Block-hours: lower is better. Fixture -2: one scenario better (-4), one tie, two worse.
    bh = pos["block_hours"]
    assert (bh["less_favourable"], bh["equal"], bh["more_favourable"]) == (2, 1, 1)
    assert bh["percentile"] == 62.5
    # Priority: higher is better; the fixture's +5 beats every scenario.
    assert pos["priority_fulfilled_pct"]["percentile"] == 100.0
    # All-zero KPIs tie everywhere: the middle.
    assert pos["critical_tasks_done"]["percentile"] == 50.0
    assert "solve_time_s" not in pos


def test_render_markdown_shows_both_families_lead_first(smoke_run):
    loose, _, _ = smoke_run
    tight = _as_tight(loose)
    markdown = benchmark.render_markdown(tight, loose)  # argument order does not matter
    assert markdown == benchmark.render_markdown(loose, tight)
    titles = [benchmark.family_title(r) for r in benchmark.ordered_families(loose, tight)]
    assert benchmark.family_title(benchmark.ordered_families(loose, tight)[0]) == titles[0]
    assert [r["family"] for r in benchmark.ordered_families(loose, tight)][0] == benchmark.LEAD_FAMILY
    positions = [markdown.index(f"#### {t}\n") for t in titles]
    assert positions == sorted(positions)
    assert markdown.index("#### Illustrative scenario: demo fixture") > positions[-1]
    assert f"`{loose['command']}`" in markdown and f"`{tight['command']}`" in markdown
    for heading in ("##### IBPS vs the strongest baseline", "##### Trade-off: work slack against track time",
                    "##### Same work, less track", "##### All three baselines",
                    "##### Where the demo fixture sits in this family"):
        assert markdown.count(heading) == 2, heading
    # The same-work demo-fixture line appears once (the fixture is the same in both families).
    assert markdown.count("Demo fixture: ") == 1
    assert "Demo fixture percentile in the capacity-tight family:" in markdown
    assert "Demo fixture percentile in the loose family:" in markdown


def test_write_outputs_renders_markdown_from_every_family_file(smoke_run, tmp_path):
    loose, _, _ = smoke_run
    tight = _as_tight(loose)
    benchmark.write_outputs(tight, tmp_path)
    assert (tmp_path / "benchmark_tight.json").exists()
    assert not (tmp_path / "benchmark.json").exists()
    assert not (tmp_path / benchmark.TRADEOFF_FILE).exists()  # the trade-off file is the loose family's
    assert (tmp_path / "benchmark.md").read_text() == benchmark.render_markdown(tight)
    benchmark.write_outputs(loose, tmp_path)
    assert (tmp_path / benchmark.TRADEOFF_FILE).exists()
    assert (tmp_path / "benchmark.md").read_text() == benchmark.render_markdown(loose, tight)
    # --render-only re-renders from the JSON files without solving.
    (tmp_path / "benchmark.md").write_text("stale")
    assert benchmark.main(["--render-only", "--output-dir", str(tmp_path)]) == 0
    assert (tmp_path / "benchmark.md").read_text() == benchmark.render_markdown(loose, tight)


def test_scenario_data_picks_the_family_generator():
    tight = benchmark.scenario_data("tight", 11)
    loose = benchmark.scenario_data("loose", 11, n_tasks=20, n_corridors=2)
    assert len(loose[0]) == 20
    assert {b.corridor_id for b in tight[1]} == set(SYNTHETIC_CORRIDORS[:benchmark.TIGHT_CORRIDORS])
    shape = benchmark.scenario_shape(tight[0], tight[1])
    assert 1.3 <= shape["demand_capacity_ratio"] <= 1.6
    assert shape["shared_section_share"] == pytest.approx(benchmark.shared_section_share(tight[0]), abs=1e-4)
    with pytest.raises(ValueError):
        benchmark.run_benchmark(scenarios=1, family="medium")
    assert benchmark._command_line(100, 42, 60, 6, 8, 120.0, family="tight") == (
        "python -m app.benchmark --family tight --scenarios 100 --seed 42"
    )
    assert benchmark._command_line(100, 42, 60, 6, 8, 120.0, deterministic_budget=50.0) == (
        "python -m app.benchmark --scenarios 100 --seed 42 --deterministic-budget 50"
    )


def test_same_work_without_a_plan_is_split_into_proven_infeasible_and_stopped_at_the_limit():
    """P26: a same-work run with no plan is "infeasible" only when CP-SAT proved it; a run that
    stopped at the solver limit first (UNKNOWN) is counted separately and said so in the text."""
    no_plan = {"feasible": False}
    runs = [
        {"index": 1, "ibps_same_work": {"solver_status": "INFEASIBLE"}, "same_work_change": dict(no_plan)},
        {"index": 2, "ibps_same_work": {"solver_status": "UNKNOWN"}, "same_work_change": dict(no_plan)},
        {"index": 3, "ibps_same_work": {"solver_status": "UNKNOWN"}, "same_work_change": dict(no_plan)},
    ]
    sw = benchmark.summarise_same_work(runs)
    assert (sw["scenarios"], sw["feasible"], sw["no_plan"]) == (3, 0, 3)
    assert (sw["infeasible"], sw["no_plan_within_budget"]) == (1, 2)


# ---------------------------------------------------------------------------
# P27: flexible timing against trimmed baselines (--block-timing flexible)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def flexible_run(smoke_run, tmp_path_factory):
    """--block-timing flexible on 1 scenario with a small budget, into a copy of the smoke run's
    directory (benchmark.md needs a fixed-window result beside it)."""
    _, fixed_markdown, fixed_out = smoke_run
    out = tmp_path_factory.mktemp("benchmark_flexible")
    (out / "benchmark.json").write_text((fixed_out / "benchmark.json").read_text())
    exit_code = benchmark.main([
        "--block-timing", "flexible", "--scenarios", "1", "--seed", "42", "--deterministic-budget", "10",
        "--output-dir", str(out), "--quiet",
    ])
    assert exit_code == 0
    result = json.loads((out / "benchmark_flexible.json").read_text())
    return result, (out / "benchmark.md").read_text(), fixed_markdown, out


def test_flexible_run_writes_its_own_file_and_keeps_the_fixed_tables(flexible_run):
    result, markdown, fixed_markdown, out = flexible_run
    assert result["command"] == ("python -m app.benchmark --block-timing flexible --scenarios 1 --seed 42 "
                                 "--deterministic-budget 10")
    assert result["block_timing"] == "flexible" and result["settings"]["baseline_possessions"] == "trimmed"
    s = result["settings"]
    assert s["solver_workers"] == benchmark.DEFAULT_WORKERS and s["deterministic_search"] is True
    assert s["deterministic_time_budget_per_pass"] == 10 and s["work_slack_pct"] == [0.0]
    assert (s["slot_minutes"], s["min_block_minutes"]) == (15, 60)
    # The fixed-window result is untouched and its tables render exactly as before.
    assert json.loads((out / "benchmark.json").read_text())["command"] == (
        "python -m app.benchmark --scenarios 2 --seed 42 --slack 0,3")
    assert not (out / "tradeoff.json").exists()
    head, section = markdown.split(f"#### {benchmark.FLEXIBLE_SECTION_TITLE}", 1)
    fixed_body = fixed_markdown.split("\n", 1)[1]
    assert head.split("\n", 1)[1] == fixed_body + "\n"
    assert "`python -m app.benchmark --block-timing flexible --scenarios 1 --seed 42 --deterministic-budget 10`" in (
        markdown.splitlines()[0])
    assert markdown == benchmark.render_markdown(*benchmark.load_results(out).values())
    assert "##### Loose scenarios: 1 seeded three-day scenarios" in section
    assert "All data is synthetic." in markdown


def test_flexible_run_uses_the_same_scenarios_and_trimmed_baselines(flexible_run, smoke_run):
    result, *_ = flexible_run
    fixed, *_ = smoke_run
    s = result["scenarios"][0]
    assert s["seed"] == fixed["scenarios"][0]["seed"] and s["tasks"] == fixed["scenarios"][0]["tasks"]
    for name in BASELINES:
        b, whole = s["baselines"][name], fixed["scenarios"][0]["baselines"][name]
        # Same placement as the whole-window baseline: every work KPI is the same.
        for key in ("critical_tasks_done", "clubbed_blocks", "priority_fulfilled_pct", "deferred_risk_pct",
                    "tasks_scheduled", "blocks_used", "priority_points"):
            assert b[key] == whole[key], (name, key)
        assert b["whole_window_block_hours"] == whole["block_hours"]
        assert b["block_hours"] <= whole["block_hours"]
        assert b["trimmed_fallback_blocks"] == 0
    for kpi in benchmark.KPIS:
        name, value = benchmark.strongest(kpi, {n: s["baselines"][n][kpi.key] for n in BASELINES})
        assert s["baseline"][kpi.key] == value


def test_flexible_run_reports_status_stops_and_gaps(flexible_run):
    result, markdown, *_ = flexible_run
    o = result["scenarios"][0]["optimiser"]
    assert o["solver_status"] in ("OPTIMAL", "FEASIBLE")
    assert o["primary_pass_stop"] in benchmark.PASS_STOPS and o["possession_pass_stop"] in benchmark.PASS_STOPS
    assert o["primary_pass_gap_pct"] is not None and o["possession_pass_gap_pct"] is not None
    assert o["possession_hours_min"] >= 1.0
    solver = result["solver"]
    assert sum(solver["status_counts"].values()) == 1
    assert sum(solver["primary_pass_stops"].values()) == 1
    assert solver["possession_pass_gap_pct"]["runs"] == 1
    assert solver["possession_pass_gap_pct"]["mean"] == pytest.approx(o["possession_pass_gap_pct"], abs=1e-4)
    section = markdown.split(f"#### {benchmark.FLEXIBLE_SECTION_TITLE}", 1)[1]
    assert "Optimiser status: " in section and "Optimality gap, pass 1: mean " in section
    assert "a fixed budget per pass of 10 deterministic-time units" in section
    if o["solver_status"] != "OPTIMAL":
        assert "1 of 1 runs are not proven optimal" in section
    ill = result["illustrative_scenario"]
    assert ill["name"].startswith("demo fixture")
    assert "Demo fixture, same settings:" in section


def test_flexible_run_needs_a_fixed_result_first(tmp_path):
    with pytest.raises(SystemExit):
        benchmark.main(["--block-timing", "flexible", "--scenarios", "1", "--output-dir", str(tmp_path), "--quiet"])
    with pytest.raises(SystemExit):
        benchmark.main(["--block-timing", "trimmed", "--output-dir", str(tmp_path)])


def test_flexible_command_line():
    assert benchmark._command_line(100, 42, 60, 6, 8, 120.0, (0.0,), block_timing="flexible") == (
        "python -m app.benchmark --block-timing flexible --scenarios 100 --seed 42"
    )


def test_pass_stop():
    assert benchmark.pass_stop(True, 5.0, 100.0) == "optimal"
    assert benchmark.pass_stop(False, 100.4, 100.0) == "budget"
    assert benchmark.pass_stop(False, 40.0, 100.0) == "time limit"


def test_committed_flexible_result_compares_with_trimmed_baselines():
    """P27 acceptance: results/benchmark_flexible.json is the loose family's 100 scenarios with flexible
    IBPS against trimmed baselines; its status counts and gaps are reported, and benchmark.md has the
    "Flexible timing (trimmed baselines)" section rendered from it."""
    out = benchmark.DEFAULT_OUTPUT_DIR
    result = json.loads((out / benchmark.FLEXIBLE_RESULT_FILES["loose"]).read_text())
    loose = json.loads((out / benchmark.RESULT_FILES["loose"]).read_text())
    assert result["command"] == "python -m app.benchmark --block-timing flexible --scenarios 100 --seed 42"
    s = result["settings"]
    assert s["deterministic_search"] is True and s["solver_workers"] == benchmark.DEFAULT_WORKERS
    assert s["deterministic_time_budget_per_pass"] == benchmark.DEFAULT_DETERMINISTIC_BUDGET
    assert [x["seed"] for x in result["scenarios"]] == [x["seed"] for x in loose["scenarios"]]
    assert sum(result["optimiser_status_counts"].values()) == 100
    assert result["solver"]["status_counts"] == result["optimiser_status_counts"]
    for x, fixed in zip(result["scenarios"], loose["scenarios"]):
        for name in BASELINES:
            b = x["baselines"][name]
            assert b["whole_window_block_hours"] == fixed["baselines"][name]["block_hours"]
            assert b["tasks_scheduled"] == fixed["baselines"][name]["tasks_scheduled"]
            assert b["block_hours"] <= b["whole_window_block_hours"]
    assert result["summary"] == benchmark.summarise_kpis(result["scenarios"])
    assert result["solver"] == benchmark.flexible_solver_summary(result["scenarios"])
    markdown = (out / "benchmark.md").read_text()
    assert f"#### {benchmark.FLEXIBLE_SECTION_TITLE}" in markdown


def _headline_result(block_change, p2_5, p97_5, counts):
    def entry(base, opt, diff, lo, hi, c):
        return {"baseline": {"mean": base}, "optimiser": {"mean": opt},
                "difference": {"mean": diff, "p2_5": lo, "p97_5": hi},
                "optimiser_vs_baseline": dict(zip(("better", "equal", "worse"), c))}
    summary = {k: entry(1.0, 1.0, 0.0, 0.0, 0.0, (0, 10, 0)) for k in benchmark.HEADLINE_WORK_KPIS}
    summary["clubbed_blocks"] = entry(2.0, 5.0, 3.0, 1.0, 5.0, (9, 1, 0))
    summary["block_hours"] = entry(30.0, 30.0 + block_change, block_change, p2_5, p97_5, counts)
    return {"summary": summary}


def test_flexible_headline_leads_with_track_time_then_work():
    text = benchmark.flexible_headline(_headline_result(-0.6, -4.6, 3.1, (6, 1, 3)))
    assert text.startswith("Headline (means per scenario, IBPS with flexible timing against the strongest "
                           "trimmed baseline): IBPS uses 0.6 h less track (29.4 h against 30.0 h; 95% interval "
                           "of the change -4.6 to +3.1 h), with fewer block-hours in 6 scenarios, the same in 1 "
                           "and more in 3: the interval includes zero")
    assert text.index("track") < text.index("Work KPIs")
    assert "cross-department clubbed blocks +3.0 blocks (9 / 1 / 0)" in text


def test_flexible_headline_says_more_track_and_drops_the_zero_note_when_the_interval_excludes_zero():
    text = benchmark.flexible_headline(_headline_result(2.0, 0.5, 4.0, (1, 0, 9)))
    assert "IBPS uses 2.0 h more track" in text and "more in 9" in text
    assert "includes zero" not in text


def test_committed_flexible_section_starts_with_the_headline():
    out = benchmark.DEFAULT_OUTPUT_DIR
    result = json.loads((out / benchmark.FLEXIBLE_RESULT_FILES["loose"]).read_text())
    section = (out / "benchmark.md").read_text().split(f"#### {benchmark.FLEXIBLE_SECTION_TITLE}", 1)[1]
    family = section.split(f"##### {benchmark.family_title(result)}\n\n", 1)[1]
    assert family.startswith(benchmark.flexible_headline(result) + "\n")


def test_demo_fixture_train_conflicts_are_recorded_and_rendered():
    """P29: every plan records its train conflicts (trains running through a used possession
    on their line); the demo-fixture paragraphs print them from the JSON."""
    root = benchmark.DEFAULT_OUTPUT_DIR
    data = json.loads((root / "benchmark.json").read_text(encoding="utf-8"))
    ill = data["illustrative_scenario"]
    values = [ill["baselines"][n]["train_conflicts"] for n in BASELINES] + [ill["optimiser"]["train_conflicts"]]
    assert all(isinstance(v, int) and v >= 0 for v in values)
    sentence = benchmark.train_conflicts_sentence(ill["baselines"], ill["optimiser"])
    assert sentence.startswith("Train conflicts") and f"IBPS {ill['optimiser']['train_conflicts']}." in sentence
    assert sentence in (root / "benchmark.md").read_text(encoding="utf-8")
    # Results written before P29 have no such field and print nothing.
    assert benchmark.train_conflicts_sentence({}, {"tasks_scheduled": 1}) == ""


def test_shared_section_share_counts_only_compatible_lines():
    from app.domain.enums import Department, Line

    def task(dept, section, line):
        return type("T", (), {"department": dept, "section_id": section, "line": line})()

    eng, snt = Department.ENGINEERING, Department.S_AND_T
    assert benchmark.shared_section_share([task(eng, "S1", Line.UP), task(snt, "S1", Line.DN)]) == 0.0
    assert benchmark.shared_section_share([task(eng, "S1", Line.UP), task(snt, "S1", Line.BOTH)]) == 1.0
    assert benchmark.shared_section_share([task(eng, "S1", None), task(snt, "S1", None), task(eng, "S2", None)]) == 2 / 3
