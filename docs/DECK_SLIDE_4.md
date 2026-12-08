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
| Priority score fulfilled | 95.6% | **97.6%** | +2.1 pts | 94 / 3 / 3 |
| Deferred maintenance risk | 2.8% | **1.5%** | -1.3 pts | 91 / 3 / 6 |
| Cross-department clubbed blocks | 2.7 | **6.0** | +3.3 | 97 / 3 / 0 |
| Critical tasks done | 9.1 | **9.1** | 0.0 | 0 / 100 / 0 |
| Block time utilisation | 31.9% | **32.7%** | +0.9 pts | 75 / 2 / 23 |
| Block-hours (track possession) | 63.0 h | 64.3 h | +1.2 h | 11 / 54 / 35 |
| Track availability | 82.78% | 82.44% | -0.34 pts | 11 / 54 / 35 |
| Solve time | 0.003 s | 2.989 s | +2.985 s | n/a |

**Footnote:** Deferred maintenance risk: lower is better. "Best baseline" = the best of siloed departments, global priority-first and department round-robin,
taken separately for each KPI in each scenario. IBPS runs at the default 0% work slack: it gives up no work to save
track time. With 3% work slack it frees 9.3 h of possession per scenario (55.0 h) for 3.5 pts of priority score.
Source: `results/benchmark.md` (`python -m app.benchmark --scenarios 100 --seed 42`).

**Same work, less track (one line, under the table):** With at least the best greedy plan's work (as many critical tasks, at least as much priority score), IBPS needs 59.3 h of possession per scenario against 63.0 h for the best greedy planner: 3.7 h handed back, fewer hours in 69 of 100 scenarios, the same in 26, more in 5 (where that work needs more track than the cheapest greedy plan).

**Demo fixture line (optional, under the table):** On the one-week demo week (29 tasks, 29 per-line block windows;
synthetic work; on Kalyan-Karjat, real trains and blocks only in that timetable's gaps, so 0 train conflicts for every
planner): 5 critical tasks done against 4, 12.0 h of possession against 14.0 h, priority score fulfilled 59.0%
against 54.7%. Most Kalyan-Karjat work fits no gap, for any planner. Same settings as the benchmark.

**Speaker line:** "More of the right work in about the same track time: 2.1 points more priority score and about half the
deferred maintenance risk of the best greedy planner, as many critical tasks, and 9.3 hours of track handed back
whenever the planner allows 3% work slack."
