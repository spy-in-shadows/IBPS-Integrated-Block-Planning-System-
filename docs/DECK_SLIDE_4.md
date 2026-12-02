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
| Block-hours (track possession) | 63.1 h | **55.4 h** | -7.7 h | 100 / 0 / 0 |
| Track availability | 82.75% | **84.86%** | +2.11 pts | 100 / 0 / 0 |
| Deferred maintenance risk | 1.8% | 2.4% | +0.6 pts | 20 / 0 / 80 |
| Cross-department clubbed blocks | 2.7 | **5.8** | +3.1 | 97 / 3 / 0 |
| Block time utilisation | 32.5% | **35.7%** | +3.2 pts | 99 / 0 / 1 |
| Critical tasks done | 9.1 | **9.1** | 0.0 | 0 / 100 / 0 |
| Priority score fulfilled | 96.3% | 94.7% | -1.6 pts | 19 / 0 / 81 |
| Solve time | 0.003 s | 3.910 s | +3.907 s | n/a |

**Footnote:** Deferred maintenance risk: lower is better. "Best baseline" = the best of siloed departments, global priority-first and department round-robin,
taken separately for each KPI in each scenario. Trade-off: IBPS gives up some low-priority work to free whole blocks,
so it leaves more deferred maintenance risk (priority-weighted days of risk from unscheduled tasks) than the best baseline.
Source: `results/benchmark.md` (`python -m app.benchmark --scenarios 100 --seed 42`).

**Speaker line:** "Less track taken in every one of the 100 scenarios, as many critical tasks as the best baseline,
at the cost of 1.6 points of priority score and 0.6 points more deferred maintenance risk."
