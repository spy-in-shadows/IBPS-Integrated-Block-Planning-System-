"""
P18: every number in the demo script and in the deck's slide 4 comes from results/benchmark.md.

Two checks per document:
1. Every number in the prose appears in results/benchmark.md (signs ignored). Stage directions
   are not results and are removed first: timestamps like [0:40–1:40], "5-minute", "slide 4",
   numbered-list markers, code spans and link targets.
2. Every row of the document's KPI table matches the same KPI's row of the benchmark's
   "IBPS vs the strongest baseline" table: strongest-baseline mean, IBPS mean, change and
   better / equal / worse counts.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BENCHMARK = ROOT / "results" / "benchmark.md"
BENCHMARK_JSON = ROOT / "results" / "benchmark.json"
DEMO_SCRIPT = ROOT / "docs" / "DEMO_SCRIPT.md"
SLIDE_4 = ROOT / "docs" / "DECK_SLIDE_4.md"

NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])")

STAGE_DIRECTIONS = [
    re.compile(r"\[\d+:\d{2}[–-]\d+:\d{2}\]"),  # [0:40–1:40]
    re.compile(r"\b5-minute\b"),
    re.compile(r"\bslide 4\b", re.I),
    re.compile(r"^\s*\d+\.\s", re.M),  # numbered list markers
    re.compile(r"`[^`]*`"),  # code spans: file names, commands
    re.compile(r"\]\([^)]*\)"),  # link targets
]


def _numbers(text: str) -> list[str]:
    return NUMBER.findall(text)


def _prose_numbers(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    for pattern in STAGE_DIRECTIONS:
        text = pattern.sub(" ", text)
    return _numbers(text)


def _benchmark_numbers() -> set[str]:
    return set(_numbers(BENCHMARK.read_text(encoding="utf-8")))


def _table_rows(text: str, first_header: str) -> list[list[str]]:
    """Body rows of the first markdown table whose first header cell is ``first_header``."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and cells[0] == first_header:
            rows = []
            for body in lines[i + 2:]:
                if not body.startswith("|"):
                    break
                rows.append([c.strip().replace("**", "") for c in body.strip().strip("|").split("|")])
            return rows
    raise AssertionError(f"no table headed '{first_header}'")


def _benchmark_kpis() -> dict[str, dict[str, str]]:
    """The 'IBPS vs the strongest baseline' table: KPI -> the four columns the docs quote."""
    text = BENCHMARK.read_text(encoding="utf-8")
    section = text.split("##### IBPS vs the strongest baseline", 1)[1].split("#####", 1)[0]
    out = {}
    for row in _table_rows(section, "KPI"):
        out[row[0]] = {"baseline": row[1], "ibps": row[4], "change": row[7], "counts": row[9]}
    return out


def _same_numbers(doc_cell: str, bench_cell: str) -> bool:
    signed = re.compile(r"[+-]?\d+(?:\.\d+)?")
    return signed.findall(doc_cell) == signed.findall(bench_cell)


@pytest.mark.parametrize("path", [DEMO_SCRIPT, SLIDE_4], ids=["demo-script", "slide-4"])
def test_every_number_comes_from_the_benchmark(path):
    known = _benchmark_numbers()
    found = _prose_numbers(path)
    assert found, f"{path.name} quotes no numbers at all"
    stray = sorted({n for n in found if n not in known})
    assert not stray, f"{path.name} has numbers that are not in results/benchmark.md: {stray}"


@pytest.mark.parametrize(
    "path, kpi_header",
    [(DEMO_SCRIPT, "KPI"), (SLIDE_4, "KPI (mean per scenario)")],
    ids=["demo-script", "slide-4"],
)
def test_kpi_table_matches_the_benchmark_table(path, kpi_header):
    bench = _benchmark_kpis()
    rows = _table_rows(path.read_text(encoding="utf-8"), kpi_header)
    assert len(rows) == len(bench), "every benchmark KPI should be on the table, including the bad ones"
    for kpi, baseline, ibps, change, counts in (row[:5] for row in rows):
        # The slide abbreviates KPI names ("Track availability"); match on the prefix.
        matches = [name for name in bench if name.startswith(kpi)]
        assert len(matches) == 1, f"{path.name}: KPI '{kpi}' does not match one benchmark KPI"
        expected = bench[matches[0]]
        assert _same_numbers(baseline, expected["baseline"]), (kpi, baseline, expected["baseline"])
        assert _same_numbers(ibps, expected["ibps"]), (kpi, ibps, expected["ibps"])
        assert _same_numbers(change, expected["change"]), (kpi, change, expected["change"])
        if expected["counts"].startswith("n/a"):
            assert counts.startswith("n/a"), (kpi, counts)
        else:
            assert counts == expected["counts"], (kpi, counts, expected["counts"])


def test_demo_fixture_numbers_match_the_benchmark_fixture_table():
    """The fixture figures the presenter reads off the screen are the benchmark's demo-fixture row."""
    bench = BENCHMARK.read_text(encoding="utf-8").split("#### Illustrative scenario: demo fixture", 1)[1]
    assert "29 tasks, 29 block windows, 7 critical tasks" in bench
    assert ("Siloed departments 16 tasks in 9 blocks; Global priority-first 16 tasks in 9 blocks; "
            "Department round-robin 16 tasks in 9 blocks") in bench
    assert "IBPS schedules 17 tasks in 8 blocks" in bench
    assert "Siloed departments 0; Global priority-first 0; Department round-robin 0; IBPS 0." in bench
    rows = {row[0]: row for row in _table_rows(bench, "KPI")}
    # Columns: KPI, three baselines, strongest baseline, IBPS, change.
    assert rows["Critical tasks done"][4:6] == ["4 tasks", "5 tasks"]
    assert rows["Cross-department clubbed blocks"][4:6] == ["2 blocks", "3 blocks"]
    assert rows["Block-hours (track possession)"][4:7] == ["14.0 h", "12.0 h", "-2.0 h (-14.3%)"]
    assert rows["Track availability"][4:6] == ["95.27%", "95.95%"]
    assert rows["Deferred maintenance risk"][4:6] == ["44.6%", "42.9%"]
    assert rows["Block time utilisation"][4:6] == ["28.2%", "34.8%"]
    assert rows["Priority score fulfilled"][4:6] == ["54.7%", "59.0%"]
    assert rows["Solve time"][5] == "1.214 s"

    script = DEMO_SCRIPT.read_text(encoding="utf-8")
    flat = " ".join(script.split())  # the script wraps lines anywhere
    for phrase in ("29 tasks", "29 block windows", "7 critical tasks", "All three baselines schedule 16 tasks in 9 blocks",
                   "IBPS schedules 17 tasks in 8 blocks", "0 for every planner",
                   "5 critical tasks done against 4", "3 cross-department clubbed blocks against 2",
                   "12.0 h of possession against 14.0 h", "95.95% against 95.27%", "42.9% against 44.6%",
                   "34.8% against 28.2%", "59.0% against 54.7%", "1.214 s"):
        assert phrase in flat, phrase
    # The presenter's on-screen checklist: strongest baseline and IBPS per KPI, as in the benchmark row.
    checklist = {row[0]: row[1:3] for row in _table_rows(script, "On screen")}
    assert checklist == {
        "Critical Safety Defects Cleared": ["4", "5"],
        "Cross-Department Coordinated Blocks": ["2", "3"],
        "Total Track Possession Hours Used": ["14.0", "12.0"],
        "Track Availability": ["95.27%", "95.95%"],
        "Deferred Maintenance Risk": ["44.6%", "42.9%"],
        "Average Block Time Utilization": ["28.2%", "34.8%"],
        "Priority Score Fulfilled": ["54.7%", "59.0%"],
    }
    # The two walkthrough examples (checked against the live demo path by tests/api/test_api_demo_path.py).
    for name in (
        "TASK-ENG-007", "TASK-SNT-005", "TASK-TRD-006", "TASK-ENG-012",
        "TASK-SNT-001", "TASK-TRD-001", "TASK-SNT-009", "BLK-CK-NIGHT-04-UP",
    ):
        assert name in script, name


def test_slide_4_same_work_line_matches_the_benchmark():
    """P25: slide 4 has one line with the same-work number (section "Same work, less track")."""
    sw = json.loads(BENCHMARK_JSON.read_text(encoding="utf-8"))["same_work"]
    lines = [l for l in SLIDE_4.read_text(encoding="utf-8").splitlines() if l.startswith("**Same work, less track")]
    assert len(lines) == 1, "slide 4 needs exactly one same-work line"
    line = lines[0]
    assert (
        f"{sw['same_work_block_hours']['mean']:.1f} h of possession per scenario against "
        f"{sw['baseline_block_hours']['mean']:.1f} h for the best greedy planner: "
        f"{sw['hours_freed']['mean']:.1f} h handed back"
    ) in line
    counts = sw["hours_vs_baseline"]
    assert f"fewer hours in {counts['better']} of {sw['scenarios']} scenarios" in line
    assert ("never more" in line) == (counts["worse"] == 0)
    if counts["worse"]:
        assert f"more in {counts['worse']}" in line
    assert ("no plan" in line) == (sw["no_plan"] > 0)
    section = BENCHMARK.read_text(encoding="utf-8").split("##### Same work, less track", 1)[1].split("#####", 1)[0]
    assert f"**{sw['hours_freed']['mean']:.1f}**" in section


def test_the_check_catches_a_wrong_number(tmp_path):
    """Guard the guard: a number not in the benchmark is reported."""
    bad = tmp_path / "bad.md"
    wrong = "987.6"  # a number the benchmark does not contain
    assert wrong not in _benchmark_numbers()
    bad.write_text(f"IBPS saves {wrong} h per week. [0:00–0:40] Step:\n1. Open the 5-minute demo.\n", encoding="utf-8")
    stray = [n for n in _prose_numbers(bad) if n not in _benchmark_numbers()]
    assert stray == [wrong]
