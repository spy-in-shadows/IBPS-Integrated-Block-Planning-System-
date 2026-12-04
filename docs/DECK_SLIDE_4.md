# Deck slide 4: Results (copy into the presentation)

The presentation file is not kept in this repository. This is the text for slide 4, in place of any older numbers.
Every number on it comes from [`results/benchmark.md`](../results/benchmark.md);
`tests/unit/test_demo_script_numbers.py` checks this file the same way it checks
[`docs/DEMO_SCRIPT.md`](DEMO_SCRIPT.md). Update both when the benchmark is re-run.

---

**Title:** IBPS vs the best of three greedy planners

**Subtitle:** 100 seeded synthetic scenarios · 60 tasks · 6 corridors · 36 block windows over 3 days · seed 42 ·
all 100 solved OPTIMAL

| KPI (mean per scenario) | Best baseline | IBPS | Change | IBPS better / equal / worse |
|---|---:|---:|---:|---:|
| Priority score fulfilled | 96.2% | **98.1%** | +1.9 pts | 88 / 4 / 8 |
| Deferred maintenance risk | 2.3% | **1.1%** | -1.1 pts | 86 / 5 / 9 |
| Cross-department clubbed blocks | 2.7 | **5.9** | +3.2 | 97 / 2 / 1 |
| Critical tasks done | 9.1 | **9.1** | 0.0 | 0 / 100 / 0 |
| Block time utilisation | 32.5% | **33.0%** | +0.4 pts | 67 / 3 / 30 |
| Block-hours (track possession) | 63.1 h | 64.5 h | +1.4 h | 3 / 63 / 34 |
| Track availability | 82.76% | 82.38% | -0.38 pts | 3 / 63 / 34 |
| Solve time | 0.003 s | 3.221 s | +3.218 s | n/a |

**Footnote:** Deferred maintenance risk: lower is better. "Best baseline" = the best of siloed departments, global priority-first and department round-robin,
taken separately for each KPI in each scenario. IBPS runs at the default 0% work slack: it gives up no work to save
track time. With 3% work slack it frees 9.0 h of possession per scenario (55.4 h) for 3.5 pts of priority score.
Source: `results/benchmark.md` (`python -m app.benchmark --scenarios 100 --seed 42`).

**Same work, less track (one line, under the table):** With at least the best greedy plan's work (as many critical tasks, at least as much priority score), IBPS needs 60.2 h of possession per scenario against 63.1 h for the best greedy planner: 2.9 h handed back, fewer hours in 56 of 100 scenarios, the same in 37, more in 7 (where that work needs more track than the cheapest greedy plan).

**Demo fixture line (optional, under the table):** On the one-week demo week (29 tasks, 17 block windows, synthetic):
7 critical tasks done against 6, 5 clubbed blocks against 1, 36.0 h of possession against 42.0 h, with the same
settings as the benchmark.

**Speaker line:** "More of the right work in about the same track time: 1.9 points more priority score and half the
deferred maintenance risk of the best greedy planner, as many critical tasks, and 9.0 hours of track handed back
whenever the planner allows 3% work slack."
