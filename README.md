<div align="center">

# IBPS — Integrated Block Planning System

### AI-Powered Maintenance Block Planning for Indian Railways

**Smart India Hackathon 2026 · Problem Statement SIH-26027**

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110+-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![OR-Tools](https://img.shields.io/badge/Google%20OR--Tools-CP--SAT-EA4335?style=flat-square&logo=google&logoColor=white)](https://developers.google.com/optimization)
[![React](https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=black)](https://react.dev/)
[![Vite](https://img.shields.io/badge/Vite-8-646CFF?style=flat-square&logo=vite&logoColor=white)](https://vitejs.dev/)
[![TailwindCSS](https://img.shields.io/badge/Tailwind-v4-38B2AC?style=flat-square&logo=tailwindcss&logoColor=white)](https://tailwindcss.com/)
[![CI](https://github.com/spy-in-shadows/IBPS-Integrated-Block-Planning-System-/actions/workflows/ci.yml/badge.svg)](https://github.com/spy-in-shadows/IBPS-Integrated-Block-Planning-System-/actions/workflows/ci.yml)

**[Live Demo](https://ibps-railway-planner.vercel.app) · [API Docs](https://ibps-api-1d5z.onrender.com/docs) · [Health Check](https://ibps-api-1d5z.onrender.com/api/health)**

</div>

---

## Overview

Indian Railways maintains over 68,000 km of track, overhead electrification, and signalling infrastructure — all requiring periodic maintenance within **traffic blocks**: time windows where a section of track is taken out of service. Coordinating these blocks across four departments (Engineering, Signal & Telecommunication, Traction Distribution, and Operations) is done manually today — over phone calls, paper registers, and siloed legacy systems (TMS, SMMS, TDMS, COA).

The result: critical safety tasks frequently go unscheduled, track possessions overlap wastefully, and planners spend 3–5 hours per week on coordination that should be automated.

**IBPS replaces this process** with a mathematically optimal, constraint-guaranteed scheduling engine built on Google OR-Tools CP-SAT, an open-source constraint programming solver. A planning cycle that takes a human 3–5 hours is solved to proven optimality in a few seconds on the one-week, 29-task demo fixture and on each 60-task benchmark scenario (measured times in [Key Results](#key-results)); on the 200-task synthetic dataset, with flexible block timing (the default: the solver also chooses when each block starts and how long it lasts), both passes run to their 30 s limits (about **60 seconds** end to end, status `FEASIBLE` with the gaps reported) (see [Solver Settings and Reporting](#solver-settings-and-reporting)). On the Render free tier (2 workers) the solver can run to both time limits (up to about 60 s) and returns a feasible plan; the response reports the remaining optimality gap instead of hiding it (see [Solver Settings and Reporting](#solver-settings-and-reporting)).

> **Human-in-the-Loop Notice:** IBPS provides AI-assisted decision support. Final approval and override authority remain with authorized railway controllers and sectional engineers.

---

## Live Deployment

| Service | URL | Platform |
|---|---|---|
| **Frontend (React SPA)** | https://ibps-railway-planner.vercel.app | Vercel Edge CDN |
| **Backend API** | https://ibps-api-1d5z.onrender.com | Render (free web service) |
| **Swagger API Docs** | https://ibps-api-1d5z.onrender.com/docs | FastAPI / OpenAPI |
| **Health Check** | https://ibps-api-1d5z.onrender.com/api/health | — |

The free Render instance sleeps when idle, so the first visit can take up to a minute or so. Instead of a blank page, the app shows a **"Waking up the planning server"** screen that explains the cold start and retries `GET /api/health` every 3 s (each attempt times out after 15 s) until the API answers, then opens by itself and starts one tiny background solve to warm the solver (`POST /api/health/warm`; `frontend/src/components/ServerWarmup.tsx`). No login is needed to try it: a visitor is a guest who can generate a plan on the demo fixture (see [Login and Roles](#login-and-roles)); approving needs the planner login. Hosting notes for the judging window: [docs/HOSTING.md](docs/HOSTING.md). Presenting it? Follow the 5-minute walkthrough in [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md); its numbers, and the slide 4 text in [docs/DECK_SLIDE_4.md](docs/DECK_SLIDE_4.md), come only from `results/benchmark.md`, and a test checks that. The layout works at phone width: below 768 px the sidebar becomes a header with a scrolling navigation strip.

---

## Key Results

Every number in this section is produced by one script, `backend/app/benchmark.py`, which compares the IBPS CP-SAT optimizer with three greedy first-fit baselines (siloed departments, global priority-first, department round-robin) on seeded synthetic scenarios and on the demo fixture. On every KPI, IBPS is measured against the **strongest** of the three in that scenario, so a sceptical reader cannot say the comparison picked a weak opponent; a second table lists each baseline separately. There are two scenario families, both shown below. **Loose scenarios lead**: three days, every task ready at the start, far more window capacity than work, and every run proven OPTIMAL. **Capacity-tight scenarios** follow: one week, more requested crew-hours than the windows offer, ready and complete-by days inside the week; there the optimiser stops at a fixed deterministic-time budget per pass (status FEASIBLE, gap reported) and IBPS's lead over the strongest baseline is larger. Each family ends with a line giving the demo fixture's percentile within it. Those tables use whole-window possessions for IBPS and the baselines alike; **Flexible timing (trimmed baselines)** at the end compares IBPS with flexible block timing (the API default) against the same baselines with their possessions trimmed to their tasks, on the loose scenarios. The tables between the markers below are copied verbatim from `results/benchmark.md` (full per-scenario data in `results/benchmark.json`, `results/benchmark_tight.json` and `results/benchmark_flexible.json`); a test fails if they differ. To regenerate the files and this section (the loose family takes about 30 minutes on a 10-core laptop, the tight family several hours; each JSON records its `total_runtime_s`):

```bash
cd backend
../.venv/bin/python -m app.benchmark --scenarios 100 --seed 42
../.venv/bin/python -m app.benchmark --family tight --scenarios 100 --seed 42
../.venv/bin/python -m app.benchmark --block-timing flexible --scenarios 100 --seed 42 --update-readme
```

`--render-only --update-readme` rebuilds `results/benchmark.md` and this section from the JSON files without re-running anything.

The same seed gives identical loose-family numbers on every run, except the solve times (every run is proven optimal). Tight-family passes stop at the deterministic-time budget (`--deterministic-budget`), so where they stop does not depend on machine speed, but with several search workers that stop is not guaranteed to land on the same plan every run: a re-run can move individual tight scenarios slightly (P26a measured this against the P26 run; see the pull request). The benchmark runs the **fixed-window** model (`block_timing = "fixed"`: every used block is possessed for its whole window, the `fixed_windows` API profile), because with flexible block timing the possession pass on these scenarios does not finish its proof within the per-pass limit, and the deterministic results below would no longer be reproducible. `--block-timing flexible` runs IBPS with flexible timing on the same seeded scenarios, with the same fixed deterministic budget per pass, and reports its solver status counts, how each pass stopped and its optimality gaps instead of hiding them. Its saving in track possession is measured only against baselines that also end a possession when their work is done: each baseline places the same tasks as in the main tables, and each used block is then possessed from its first task start to its last task end, snapped out to the 15-minute grid, at least 1 h, inside a traffic gap (`trim_possessions` in `backend/app/optimization/baseline.py`). A whole-window baseline cannot end a possession early, so a saving against it would mostly be the saving from trimming. Flexible timing is also compared with fixed windows on the demo fixture and the full dataset in [Flexible block timing vs fixed windows](#flexible-block-timing-vs-fixed-windows) below. Drop `--update-readme` to write only `results/`; `--family` picks the scenario family, and `--tasks` (loose only), `--corridors` (loose only), `--workers`, `--time-limit` and `--deterministic-budget` change the scenario size and solver settings (see `--help`).

<!-- BENCHMARK:START (generated by `python -m app.benchmark`; do not edit by hand) -->
Generated by `python -m app.benchmark --scenarios 100 --seed 42`, `python -m app.benchmark --family tight --scenarios 100 --seed 42` and `python -m app.benchmark --block-timing flexible --scenarios 100 --seed 42` (run from `backend/`). Do not edit by hand. All data is synthetic.

Three greedy first-fit baselines (`backend/app/optimization/baseline.py`) run on every scenario under the same hard rules as IBPS (candidate checks, task slots, crew over time, incompatible tasks, precedence, and since P28 department crew pools and named machines shared by every block and corridor: a depot's gangs and a machine, with its travel/turnaround buffer, are never in two places at once): **siloed departments** (Engineering, then S&T, then TRD, each by priority), **global priority-first** (one queue over all departments, highest priority first) and **department round-robin** (departments take turns placing their next-highest-priority task).

Scenario families, in the order below: Loose scenarios: 100 seeded three-day scenarios; Capacity-tight scenarios: 100 seeded one-week scenarios.

#### Loose scenarios: 100 seeded three-day scenarios

Each scenario has 60 random maintenance tasks on 6 corridors (36 block windows over 3 days), built by `generate_synthetic_scenario` in `backend/app/data/generator.py`; corridor-level (every block takes both lines and tasks name no line); every task is ready at the start (requested / offered crew-hours mean 0.22, range 0.17 to 0.29; tasks sharing a 10 km section with another department's task: mean 24%, range 7% to 43%). Per-scenario seeds are drawn from master seed 42. IBPS = CP-SAT optimiser (weighted objective, then possession-hour pass at the default 0% work slack), 8 workers in deterministic interleaved mode, 120 s limit and a deterministic-time budget of 100 units per pass (where a pass stops then does not depend on machine speed, but with several search workers a FEASIBLE result can still differ slightly between runs; OPTIMAL results do not). Optimiser status: 100 OPTIMAL.

##### IBPS vs the strongest baseline

In every scenario and for every KPI, the "strongest baseline" value is the best of the three baselines' values (highest, or lowest when lower is better), so IBPS is measured against the best greedy result on each KPI separately. Per KPI: mean, median and 95% interval (2.5th to 97.5th percentile across scenarios). "Change" is the per-scenario difference IBPS − strongest baseline (percentage points for % KPIs); the last column counts the scenarios in which IBPS was better, equal or worse than the strongest baseline.

| KPI | Strongest baseline mean | Strongest baseline median | Strongest baseline 95% interval | IBPS mean | IBPS median | IBPS 95% interval | Change: mean | Change: 95% interval | IBPS better / equal / worse |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Critical tasks done (tasks; higher is better) | 9.1 | 9.0 | 4.0 to 14.5 | **9.1** | 9.0 | 4.0 to 14.5 | 0.0 tasks | 0.0 to 0.0 | 0 / 100 / 0 |
| Cross-department clubbed blocks (blocks; higher is better) | 2.7 | 3.0 | 1.0 to 5.0 | **6.0** | 6.0 | 2.5 to 9.0 | +3.3 blocks | +0.5 to +6.0 | 97 / 3 / 0 |
| Block-hours (track possession) (h; lower is better) | 63.0 | 64.0 | 56.0 to 70.1 | **64.3** | 64.0 | 57.9 to 68.0 | +1.2 h | -4.0 to +8.0 | 11 / 54 / 35 |
| Track availability (%; higher is better) | 82.78 | 82.51 | 80.85 to 84.70 | **82.44** | 82.51 | 81.42 to 84.18 | -0.34 pts | -2.19 to +1.09 | 11 / 54 / 35 |
| Deferred maintenance risk (%; lower is better) | 2.8 | 2.5 | 0.3 to 6.2 | **1.5** | 1.1 | 0.0 to 5.0 | -1.3 pts | -3.5 to +0.2 | 91 / 3 / 6 |
| Block time utilisation (%; higher is better) | 31.9 | 31.9 | 28.8 to 35.2 | **32.7** | 32.7 | 29.5 to 36.1 | +0.9 pts | -2.3 to +3.8 | 75 / 2 / 23 |
| Priority score fulfilled (%; higher is better) | 95.6 | 95.9 | 91.0 to 99.3 | **97.6** | 98.0 | 93.0 to 100.0 | +2.1 pts | 0.0 to +5.3 | 94 / 3 / 3 |
| Solve time (s; lower is better) | 0.003 | 0.003 | 0.003 to 0.003 | **2.988** | 2.926 | 2.632 to 3.384 | +2.985 s | +2.629 to +3.381 | n/a (timing) |

Solve time is wall-clock time on the machine that ran the benchmark (strongest baseline: the fastest greedy pass; IBPS: model build plus both CP-SAT passes). It is the only number that changes between runs with the same seed.

##### Trade-off: work slack against track time

Work slack is the work the planner may give up to save track time: the possession-hour pass may lower the first-pass objective by at most this share ((1 − objective_retention_ratio) × 100%). IBPS runs once per level on the same 100 scenarios; 0% is the default and the IBPS column of the tables above. Means per scenario. "Freed vs 0%" and "Priority given up vs 0%" are mean per-scenario changes against IBPS at 0%. Block-hours did not increase as slack grew in 100 of 100 scenarios. "IBPS, same work as best baseline" is same-work mode (next section): no work slack, but a floor of the best baseline's work instead of the first-pass objective.

| Planner | Block-hours (h) | Freed vs 0% (h) | Tasks scheduled | Priority fulfilled (%) | Priority given up vs 0% (pts) | Deferred maintenance risk (%) | Clubbed blocks | Optimal runs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **IBPS, 0% work slack** | 64.3 | 0.0 | 57.5 | 97.6 | 0.0 | 1.5 | 6.0 | 100 / 100 |
| IBPS, 1% work slack | 59.2 | 5.0 | 55.9 | 96.3 | 1.3 | 2.2 | 5.9 | 100 / 100 |
| IBPS, 3% work slack | 55.0 | 9.3 | 53.5 | 94.1 | 3.5 | 3.5 | 5.9 | 100 / 100 |
| IBPS, 5% work slack | 52.2 | 12.0 | 51.4 | 92.1 | 5.5 | 4.7 | 5.8 | 100 / 100 |
| IBPS, same work as best baseline | 59.3 | 5.0 | 55.7 | 96.2 | 1.4 | 2.2 | 5.6 | 100 / 100 |
| Siloed departments | 64.7 | – | 54.9 | 93.2 | – | 5.8 | 1.5 | – |
| Global priority-first | 64.5 | – | 55.0 | 95.0 | – | 3.1 | 2.1 | – |
| Department round-robin | 64.4 | – | 54.9 | 94.6 | – | 3.5 | 2.2 | – |

##### Same work, less track

With at least the work the best greedy plan does, how much track time does IBPS give back? Same-work mode (`work_floor="best_baseline"`) runs the three baselines first and gives CP-SAT hard floors: critical tasks done ≥ the best baseline's, priority fulfilled ≥ the best baseline's (in the objective's integer priority units) and every critical task that all three baselines schedule stays scheduled. The possession-hour pass then minimises block-hours under those floors, with no floor on the first-pass objective. "Hours freed" is the strongest baseline's block-hours (the fewest of the three) minus the same-work plan's; work changes are the same-work plan minus the best baseline on that measure; critical tasks and priority cannot be negative (the benchmark asserts it). Task count is not floored: the plan may do fewer, higher-priority tasks than the busiest baseline. A plan meeting the floors was found in 100 of 100 scenarios (100 OPTIMAL); no plan meeting the floors in 0 (proven infeasible: 0; stopped at the solver limit before finding one: 0). Same work with no more track than the cheapest baseline is infeasible in 5 more scenarios (5 proven: the same-work plan is OPTIMAL, so the fewest block-hours that meet the floors exceed the cheapest baseline's, whose plan does less work than the floors). Those scenarios stay in the statistics below with their negative hours freed.

| Measure (per scenario) | Mean | Median | 95% interval | Lowest | Same work better / equal / worse |
|---|---:|---:|---:|---:|---:|
| Block-hours freed vs strongest baseline (h) | **3.7** | 4.0 | -4.0 to +12.0 | -8.0 | 69 / 26 / 5 |
| Critical tasks done, change (tasks) | 0.0 | 0.0 | 0.0 to 0.0 | 0.0 | 0 / 100 / 0 |
| Priority fulfilled, change (pts) | +0.6 | +0.4 | 0.0 to +2.0 | 0.0 | 95 / 5 / 0 |
| Tasks scheduled, change (tasks; not floored) | -0.1 | 0.0 | -2.0 to +2.0 | -3.0 | 27 / 44 / 29 |

Mean block-hours: strongest baseline 63.0 h, IBPS with the same work 59.3 h, so 3.7 h (5.9%) of possession handed back per scenario. Blocks are possessed for whole windows here (fixed-window model), so savings come in whole-block steps.

Demo fixture: 18.2 h of possession against 37.0 h for the strongest baseline (18.8 h freed), 7 critical tasks done against 6, priority fulfilled 95.7% against 95.7%; 26 tasks in 9 blocks (solver status OPTIMAL).

##### All three baselines

Mean per KPI across scenarios for each baseline and for IBPS. "Strongest in" counts the scenarios in which each baseline supplied the strongest-baseline value (ties go to the first baseline listed).

| KPI | Siloed departments mean | Global priority-first mean | Department round-robin mean | IBPS mean | Strongest in (Siloed departments / Global priority-first / Department round-robin) |
|---|---:|---:|---:|---:|---:|
| Critical tasks done (tasks; higher is better) | 8.8 | 9.1 | 9.1 | **9.1** | 78 / 22 / 0 |
| Cross-department clubbed blocks (blocks; higher is better) | 1.5 | 2.1 | 2.2 | **6.0** | 44 / 35 / 21 |
| Block-hours (track possession) (h; lower is better) | 64.7 | 64.5 | 64.4 | **64.3** | 65 / 24 / 11 |
| Track availability (%; higher is better) | 82.32 | 82.37 | 82.40 | **82.44** | 65 / 24 / 11 |
| Deferred maintenance risk (%; lower is better) | 5.8 | 3.1 | 3.5 | **1.5** | 14 / 59 / 27 |
| Block time utilisation (%; higher is better) | 31.0 | 30.9 | 31.0 | **32.7** | 39 / 30 / 31 |
| Priority score fulfilled (%; higher is better) | 93.2 | 95.0 | 94.6 | **97.6** | 18 / 55 / 27 |
| Solve time (s; lower is better) | 0.004 | 0.003 | 0.003 | **2.988** | n/a (timing) |

##### Where the demo fixture sits in this family

The demo fixture's change (IBPS − strongest baseline, same rule as above) set against the 100 scenarios' changes. "Less / equally / more favourable" counts the scenarios in which IBPS's change was worse, the same or better for IBPS than on the fixture; the percentile is 100 × (less favourable + equal / 2) / scenarios, so 50 is a typical scenario and a value near 100 means the fixture flatters IBPS on that KPI. Count KPIs (critical tasks, clubbed blocks, block-hours) grow with scenario size: the fixture has 29 tasks.

| KPI | Demo fixture change | Scenario change: median | Scenario change: 95% interval | Scenarios less / equally / more favourable to IBPS | Fixture percentile |
|---|---:|---:|---:|---:|---:|
| Critical tasks done (higher is better) | +1.0 tasks | 0.0 | 0.0 to 0.0 | 100 / 0 / 0 | 100.0 |
| Cross-department clubbed blocks (higher is better) | +1.0 blocks | +3.0 | +0.5 to +6.0 | 3 / 7 / 90 | 6.5 |
| Block-hours (track possession) (lower is better) | -23.8 h | 0.0 | -4.0 to +8.0 | 100 / 0 / 0 | 100.0 |
| Track availability (higher is better) | +6.67 pts | 0.00 | -2.19 to +1.09 | 100 / 0 / 0 | 100.0 |
| Deferred maintenance risk (lower is better) | +26.8 pts | -1.1 | -3.5 to +0.2 | 0 / 0 / 100 | 0.0 |
| Block time utilisation (higher is better) | +15.1 pts | +0.9 | -2.3 to +3.8 | 100 / 0 / 0 | 100.0 |
| Priority score fulfilled (higher is better) | -25.7 pts | +1.9 | 0.0 to +5.3 | 0 / 0 / 100 | 0.0 |

Demo fixture percentile in the loose family: critical tasks done 100.0; cross-department clubbed blocks 6.5; block-hours (track possession) 100.0; track availability 100.0; deferred maintenance risk 0.0; block time utilisation 100.0; priority score fulfilled 0.0.

#### Capacity-tight scenarios: 100 seeded one-week scenarios

Each scenario is built by `generate_tight_scenario` in `backend/app/data/generator.py` (parameters fixed before the first run): 7 days on 4 corridors, a night possession on every corridor every night (2.5 to 4.5 h, drawn per corridor) plus 2 to 4 day windows (mean 31.1, range 30.0 to 32.0 block windows); tasks are added until their crew-hours (duration × crew) reach 1.4 to 1.6 times the crew-hours the windows offer (length × crew capacity), so not all work fits (mean 165.6, range 124.0 to 232.0 tasks; requested / offered crew-hours mean 1.49, range 1.39 to 1.59). Every task has a ready-from day and a complete-by day inside the week; tasks sharing a 10 km section with another department's task on a compatible line: mean 30%, range 16% to 44%; a few precedence and incompatible pairs. Blocks are per line (P29): each corridor's night possession is on the UP line or the DN line on alternate nights, with one night a week a full traffic block on both lines; each work site is on one line, and its power-block (TRD) work takes both lines where the corridor's OHE is drawn as common. The four synthetic trains a day run on the line of their direction. Per-scenario seeds are drawn from master seed 42. IBPS = CP-SAT optimiser (weighted objective, then possession-hour pass at the default 0% work slack), 8 workers in deterministic interleaved mode, 120 s limit and a deterministic-time budget of 100 units per pass (where a pass stops then does not depend on machine speed, but with several search workers a FEASIBLE result can still differ slightly between runs; OPTIMAL results do not). Optimiser status: 74 FEASIBLE, 26 OPTIMAL (pass-1 optimality gap of the non-optimal runs: mean 3.7%, largest 15.4%).

##### IBPS vs the strongest baseline

In every scenario and for every KPI, the "strongest baseline" value is the best of the three baselines' values (highest, or lowest when lower is better), so IBPS is measured against the best greedy result on each KPI separately. Per KPI: mean, median and 95% interval (2.5th to 97.5th percentile across scenarios). "Change" is the per-scenario difference IBPS − strongest baseline (percentage points for % KPIs); the last column counts the scenarios in which IBPS was better, equal or worse than the strongest baseline.

| KPI | Strongest baseline mean | Strongest baseline median | Strongest baseline 95% interval | IBPS mean | IBPS median | IBPS 95% interval | Change: mean | Change: 95% interval | IBPS better / equal / worse |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Critical tasks done (tasks; higher is better) | 19.9 | 19.0 | 13.0 to 30.5 | **20.4** | 20.0 | 13.0 to 30.0 | +0.6 tasks | -1.0 to +3.0 | 47 / 44 / 9 |
| Cross-department clubbed blocks (blocks; higher is better) | 3.3 | 3.0 | 0.0 to 7.0 | **8.2** | 8.0 | 3.0 to 13.5 | +4.9 blocks | +0.5 to +9.5 | 97 / 3 / 0 |
| Block-hours (track possession) (h; lower is better) | 55.9 | 55.8 | 43.6 to 70.0 | **54.2** | 54.5 | 42.5 to 65.3 | -1.6 h | -6.9 to +2.4 | 71 / 8 / 21 |
| Track availability (%; higher is better) | 90.60 | 90.67 | 88.29 to 92.66 | **90.88** | 90.82 | 88.98 to 92.85 | +0.27 pts | -0.40 to +1.16 | 71 / 8 / 21 |
| Deferred maintenance risk (%; lower is better) | 34.9 | 34.8 | 26.7 to 45.6 | **29.9** | 30.2 | 21.8 to 41.8 | -5.0 pts | -10.3 to -0.9 | 98 / 0 / 2 |
| Block time utilisation (%; higher is better) | 23.8 | 24.0 | 19.6 to 27.5 | **26.0** | 25.9 | 21.3 to 30.1 | +2.2 pts | -0.1 to +4.5 | 96 / 0 / 4 |
| Priority score fulfilled (%; higher is better) | 64.2 | 64.6 | 54.7 to 72.9 | **69.6** | 69.6 | 59.7 to 77.6 | +5.5 pts | +1.3 to +10.0 | 99 / 0 / 1 |
| Solve time (s; lower is better) | 0.013 | 0.012 | 0.009 to 0.018 | **38.539** | 47.028 | 3.496 to 61.252 | +38.527 s | +3.487 to +61.236 | n/a (timing) |

Solve time is wall-clock time on the machine that ran the benchmark (strongest baseline: the fastest greedy pass; IBPS: model build plus both CP-SAT passes). It is the only number that changes between runs with the same seed.

##### Trade-off: work slack against track time

Work slack is the work the planner may give up to save track time: the possession-hour pass may lower the first-pass objective by at most this share ((1 − objective_retention_ratio) × 100%). IBPS runs once per level on the same 100 scenarios; 0% is the default and the IBPS column of the tables above. Means per scenario. "Freed vs 0%" and "Priority given up vs 0%" are mean per-scenario changes against IBPS at 0%. Block-hours did not increase as slack grew in 97 of 100 scenarios. "IBPS, same work as best baseline" is same-work mode (next section): no work slack, but a floor of the best baseline's work instead of the first-pass objective.

| Planner | Block-hours (h) | Freed vs 0% (h) | Tasks scheduled | Priority fulfilled (%) | Priority given up vs 0% (pts) | Deferred maintenance risk (%) | Clubbed blocks | Optimal runs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **IBPS, 0% work slack** | 54.2 | 0.0 | 109.3 | 69.6 | 0.0 | 29.9 | 8.2 | 26 / 100 |
| IBPS, 1% work slack | 51.4 | 2.8 | 107.4 | 68.8 | 0.9 | 30.8 | 8.2 | 11 / 100 |
| IBPS, 3% work slack | 48.0 | 6.3 | 103.9 | 67.0 | 2.7 | 32.6 | 8.2 | 9 / 100 |
| IBPS, 5% work slack | 45.6 | 8.7 | 101.0 | 65.4 | 4.2 | 34.2 | 8.1 | 7 / 100 |
| IBPS, same work as best baseline | 44.0 | 10.3 | 98.5 | 64.4 | 5.3 | 35.1 | 7.1 | 4 / 100 |
| Siloed departments | 56.1 | – | 87.5 | 54.3 | – | 45.7 | 2.3 | – |
| Global priority-first | 56.7 | – | 97.5 | 63.9 | – | 35.2 | 2.8 | – |
| Department round-robin | 56.7 | – | 96.5 | 63.3 | – | 35.9 | 2.9 | – |

##### Same work, less track

With at least the work the best greedy plan does, how much track time does IBPS give back? Same-work mode (`work_floor="best_baseline"`) runs the three baselines first and gives CP-SAT hard floors: critical tasks done ≥ the best baseline's, priority fulfilled ≥ the best baseline's (in the objective's integer priority units) and every critical task that all three baselines schedule stays scheduled. The possession-hour pass then minimises block-hours under those floors, with no floor on the first-pass objective. "Hours freed" is the strongest baseline's block-hours (the fewest of the three) minus the same-work plan's; work changes are the same-work plan minus the best baseline on that measure; critical tasks and priority cannot be negative (the benchmark asserts it). Task count is not floored: the plan may do fewer, higher-priority tasks than the busiest baseline. A plan meeting the floors was found in 100 of 100 scenarios (4 OPTIMAL); no plan meeting the floors in 0 (proven infeasible: 0; stopped at the solver limit before finding one: 0).

| Measure (per scenario) | Mean | Median | 95% interval | Lowest | Same work better / equal / worse |
|---|---:|---:|---:|---:|---:|
| Block-hours freed vs strongest baseline (h) | **11.9** | 11.2 | +7.0 to +17.8 | +4.0 | 100 / 0 / 0 |
| Critical tasks done, change (tasks) | +0.4 | 0.0 | 0.0 to +2.0 | 0.0 | 29 / 71 / 0 |
| Priority fulfilled, change (pts) | +0.2 | +0.1 | 0.0 to +0.7 | 0.0 | 93 / 7 / 0 |
| Tasks scheduled, change (tasks; not floored) | +0.7 | +1.0 | -3.0 to +4.0 | -4.0 | 58 / 14 / 28 |

Mean block-hours: strongest baseline 55.9 h, IBPS with the same work 44.0 h, so 11.9 h (21.3%) of possession handed back per scenario. Blocks are possessed for whole windows here (fixed-window model), so savings come in whole-block steps.

##### All three baselines

Mean per KPI across scenarios for each baseline and for IBPS. "Strongest in" counts the scenarios in which each baseline supplied the strongest-baseline value (ties go to the first baseline listed).

| KPI | Siloed departments mean | Global priority-first mean | Department round-robin mean | IBPS mean | Strongest in (Siloed departments / Global priority-first / Department round-robin) |
|---|---:|---:|---:|---:|---:|
| Critical tasks done (tasks; higher is better) | 13.7 | 19.8 | 19.6 | **20.4** | 0 / 96 / 4 |
| Cross-department clubbed blocks (blocks; higher is better) | 2.3 | 2.8 | 2.9 | **8.2** | 42 / 41 / 17 |
| Block-hours (track possession) (h; lower is better) | 56.1 | 56.7 | 56.7 | **54.2** | 82 / 15 / 3 |
| Track availability (%; higher is better) | 90.56 | 90.47 | 90.47 | **90.88** | 82 / 15 / 3 |
| Deferred maintenance risk (%; lower is better) | 45.7 | 35.2 | 35.9 | **29.9** | 1 / 67 / 32 |
| Block time utilisation (%; higher is better) | 22.3 | 23.5 | 23.5 | **26.0** | 10 / 53 / 37 |
| Priority score fulfilled (%; higher is better) | 54.3 | 63.9 | 63.3 | **69.6** | 0 / 65 / 35 |
| Solve time (s; lower is better) | 0.013 | 0.013 | 0.013 | **38.539** | n/a (timing) |

##### Where the demo fixture sits in this family

The demo fixture's change (IBPS − strongest baseline, same rule as above) set against the 100 scenarios' changes. "Less / equally / more favourable" counts the scenarios in which IBPS's change was worse, the same or better for IBPS than on the fixture; the percentile is 100 × (less favourable + equal / 2) / scenarios, so 50 is a typical scenario and a value near 100 means the fixture flatters IBPS on that KPI. Count KPIs (critical tasks, clubbed blocks, block-hours) grow with scenario size: the fixture has 29 tasks.

| KPI | Demo fixture change | Scenario change: median | Scenario change: 95% interval | Scenarios less / equally / more favourable to IBPS | Fixture percentile |
|---|---:|---:|---:|---:|---:|
| Critical tasks done (higher is better) | +1.0 tasks | 0.0 | -1.0 to +3.0 | 53 / 35 / 12 | 70.5 |
| Cross-department clubbed blocks (higher is better) | +1.0 blocks | +5.0 | +0.5 to +9.5 | 3 / 8 / 89 | 7.0 |
| Block-hours (track possession) (lower is better) | -23.8 h | -1.0 | -6.9 to +2.4 | 100 / 0 / 0 | 100.0 |
| Track availability (higher is better) | +6.67 pts | +0.17 | -0.40 to +1.16 | 100 / 0 / 0 | 100.0 |
| Deferred maintenance risk (lower is better) | +26.8 pts | -4.7 | -10.3 to -0.9 | 0 / 0 / 100 | 0.0 |
| Block time utilisation (higher is better) | +15.1 pts | +2.1 | -0.1 to +4.5 | 100 / 0 / 0 | 100.0 |
| Priority score fulfilled (higher is better) | -25.7 pts | +5.2 | +1.3 to +10.0 | 0 / 0 / 100 | 0.0 |

Demo fixture percentile in the capacity-tight family: critical tasks done 70.5; cross-department clubbed blocks 7.0; block-hours (track possession) 100.0; track availability 100.0; deferred maintenance risk 0.0; block time utilisation 100.0; priority score fulfilled 0.0.

#### Illustrative scenario: demo fixture

The hand-built demo fixture (`get_demo_fixture_data`, 29 tasks, 38 block windows, 7 critical tasks) that the API and UI load by default, run with the same settings. Its blocks are per line (an UP-line and a DN-line block every night on both corridors, and a full traffic block on both lines on KYN-PUN, whose OHE is taken as common) and its KYN-PUN trains are the real Kalyan-Karjat timetable built by hand from public train timings (`data/sections/KYN-KJT.json`), which has trains on both lines inside every KYN-PUN night block; the other data are synthetic. Baselines schedule: Siloed departments 28 tasks in 15 blocks; Global priority-first 28 tasks in 14 blocks; Department round-robin 28 tasks in 15 blocks. IBPS schedules 19 tasks in 7 blocks (solver status OPTIMAL). Train conflicts (a train running through a used possession on its line): Siloed departments 96; Global priority-first 90; Department round-robin 96; IBPS 12. "Change" is IBPS − strongest baseline.

| KPI | Siloed departments | Global priority-first | Department round-robin | Strongest baseline | IBPS | Change |
|---|---:|---:|---:|---:|---:|---:|
| Critical tasks done | 6 tasks | 6 tasks | 6 tasks | 6 tasks | **7 tasks** | +1 tasks (+16.7%) |
| Cross-department clubbed blocks | 1 blocks | 1 blocks | 2 blocks | 2 blocks | **3 blocks** | +1 blocks (+50.0%) |
| Block-hours (track possession) | 38.2 h | 37.0 h | 39.0 h | 37.0 h | **13.2 h** | -23.8 h (-64.2%) |
| Track availability | 88.43% | 88.85% | 88.85% | 88.85% | **95.52%** | +6.67 pts |
| Deferred maintenance risk | 1.7% | 1.7% | 1.7% | 1.7% | **28.5%** | +26.8 pts |
| Block time utilisation | 24.2% | 24.9% | 23.2% | 24.9% | **40.0%** | +15.1 pts |
| Priority score fulfilled | 95.7% | 95.7% | 95.7% | 95.7% | **69.9%** | -25.7 pts |
| Solve time | 0.009 s | 0.008 s | 0.008 s | 0.008 s | **2.720 s** | +2.712 s |

#### Flexible timing (trimmed baselines)

The tables above run the fixed-window model, where every used block is possessed for its whole window, by IBPS and by the baselines alike. The API's default profiles use flexible block timing instead: the solver picks each possession's start and length inside the traffic gaps. A baseline that keeps every block for its whole window cannot end a possession early, so measuring flexible IBPS against it would mostly count the saving from ending a block when its work is done. Here the baselines end their possessions too: each of the three greedy baselines places exactly the same tasks at the same times as above, and then each used block is possessed only from its first task start to its last task end, snapped out to the 15-minute grid, at least 1 h long and inside a traffic gap with no premium train (`trim_possessions` in `backend/app/optimization/baseline.py`; a block whose tasks fit in no gap would keep its whole window and is counted below). IBPS runs with `block_timing="flexible"` at 0% work slack (no work-slack levels or same-work run in this mode), 8 workers in deterministic interleaved mode, a fixed budget per pass of 100 deterministic-time units (a stop that does not depend on machine speed) with a 120 s wall-clock limit as a backstop. "Strongest baseline" is the best of the three trimmed baselines on each KPI, as above.

##### Loose scenarios: 100 seeded three-day scenarios

Headline (means per scenario, IBPS with flexible timing against the strongest trimmed baseline): IBPS uses 4.9 h less track (34.3 h against 39.2 h; 95% interval of the change -10.2 to +0.5 h), with fewer block-hours in 93 scenarios, the same in 2 and more in 5: the interval includes zero, so the track-time difference from trimmed baselines is small. Work KPIs, change (IBPS better / equal / worse): critical tasks done 0.0 tasks (0 / 100 / 0); cross-department clubbed blocks +3.5 blocks (98 / 2 / 0); priority score fulfilled +3.8 pts (100 / 0 / 0); deferred maintenance risk -2.3 pts (100 / 0 / 0); block time utilisation +13.6 pts (100 / 0 / 0).

The same 100 scenarios (same seeds) as the loose family above. Optimiser status: 94 FEASIBLE, 6 OPTIMAL. How pass 1 (weighted objective) stopped: optimal 94, budget 6, time limit 0; pass 2 (possession hours) stopped: optimal 6, budget 94, time limit 0. Optimality gap, pass 1: mean 0.03%, largest 1.05% (over 100 runs); pass 2: mean 3.33%, largest 80.16% (over 100 runs) (proven optimal passes count as 0%). 94 of 100 runs are not proven optimal: IBPS might do better with a larger budget, and with several search workers a run that stops at the budget is not guaranteed to stop at the same plan every time. Baseline blocks whose tasks fit in no traffic gap (kept whole): 0.

| KPI | Strongest trimmed baseline mean | Strongest trimmed baseline median | Strongest trimmed baseline 95% interval | IBPS flexible mean | IBPS flexible median | IBPS flexible 95% interval | Change: mean | Change: 95% interval | IBPS better / equal / worse |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Critical tasks done (tasks; higher is better) | 9.1 | 9.0 | 4.0 to 14.5 | **9.1** | 9.0 | 4.0 to 14.5 | 0.0 tasks | 0.0 to 0.0 | 0 / 100 / 0 |
| Cross-department clubbed blocks (blocks; higher is better) | 2.7 | 3.0 | 1.0 to 5.0 | **6.2** | 6.0 | 2.5 to 10.0 | +3.5 blocks | +1.0 to +7.0 | 98 / 2 / 0 |
| Block-hours (track possession) (h; lower is better) | 39.2 | 39.0 | 33.8 to 45.2 | **34.3** | 34.5 | 28.9 to 39.8 | -4.9 h | -10.2 to +0.5 | 93 / 2 / 5 |
| Track availability (%; higher is better) | 89.30 | 89.34 | 87.64 to 90.78 | **90.64** | 90.57 | 89.14 to 92.11 | +1.34 pts | -0.14 to +2.81 | 93 / 2 / 5 |
| Deferred maintenance risk (%; lower is better) | 2.8 | 2.5 | 0.3 to 6.2 | **0.5** | 0.0 | 0.0 to 2.5 | -2.3 pts | -4.9 to -0.3 | 100 / 0 / 0 |
| Block time utilisation (%; higher is better) | 52.5 | 52.7 | 46.6 to 57.9 | **66.0** | 66.1 | 58.2 to 73.7 | +13.6 pts | +5.8 to +20.5 | 100 / 0 / 0 |
| Priority score fulfilled (%; higher is better) | 95.6 | 95.9 | 91.0 to 99.3 | **99.4** | 100.0 | 96.9 to 100.0 | +3.8 pts | +0.7 to +7.3 | 100 / 0 / 0 |
| Solve time (s; lower is better) | 0.005 | 0.005 | 0.005 to 0.005 | **30.385** | 29.445 | 11.114 to 46.994 | +30.380 s | +11.110 to +46.990 | n/a (timing) |

How much of the possession saving is just trimming: mean block-hours per scenario with whole windows and with trimmed possessions, for each baseline and for the strongest one (the fewest block-hours of the three in each scenario), against IBPS with flexible timing.

| Planner | Whole windows (h) | Trimmed (h) | Blocks kept whole |
|---|---:|---:|---:|
| Siloed departments | 64.7 | 43.3 | 0 |
| Global priority-first | 64.5 | 40.2 | 0 |
| Department round-robin | 64.4 | 40.1 | 0 |
| Strongest baseline | 63.0 | 39.2 | – |
| **IBPS, flexible timing** | – | **34.3** | – |

All three trimmed baselines, mean per KPI across scenarios:

| KPI | Siloed departments (trimmed) mean | Global priority-first (trimmed) mean | Department round-robin (trimmed) mean | IBPS flexible mean | Strongest in (Siloed departments / Global priority-first / Department round-robin) |
|---|---:|---:|---:|---:|---:|
| Critical tasks done (tasks; higher is better) | 8.8 | 9.1 | 9.1 | **9.1** | 78 / 22 / 0 |
| Cross-department clubbed blocks (blocks; higher is better) | 1.5 | 2.1 | 2.2 | **6.2** | 44 / 35 / 21 |
| Block-hours (track possession) (h; lower is better) | 43.3 | 40.2 | 40.1 | **34.3** | 10 / 44 / 46 |
| Track availability (%; higher is better) | 88.17 | 89.03 | 89.04 | **90.64** | 10 / 44 / 46 |
| Deferred maintenance risk (%; lower is better) | 5.8 | 3.1 | 3.5 | **0.5** | 14 / 59 / 27 |
| Block time utilisation (%; higher is better) | 47.6 | 51.1 | 51.3 | **66.0** | 11 / 39 / 50 |
| Priority score fulfilled (%; higher is better) | 93.2 | 95.0 | 94.6 | **99.4** | 18 / 55 / 27 |
| Solve time (s; lower is better) | 0.006 | 0.005 | 0.005 | **30.385** | n/a (timing) |

Demo fixture, same settings: Siloed departments 28 tasks in 15 blocks, 38.25 h whole windows, 20.38 h trimmed; Global priority-first 28 tasks in 14 blocks, 37.00 h whole windows, 19.25 h trimmed; Department round-robin 28 tasks in 15 blocks, 39.00 h whole windows, 19.75 h trimmed. IBPS with flexible timing schedules 25 tasks in 9 blocks, 11.50 h (solver status OPTIMAL; passes stopped: optimal / optimal). Train conflicts (a train running through a used possession on its line): Siloed departments 62; Global priority-first 57; Department round-robin 58; IBPS 9.

| KPI | Siloed departments (trimmed) | Global priority-first (trimmed) | Department round-robin (trimmed) | Strongest trimmed baseline | IBPS flexible | Change |
|---|---:|---:|---:|---:|---:|---:|
| Critical tasks done | 6 tasks | 6 tasks | 6 tasks | 6 tasks | **7 tasks** | +1 tasks |
| Cross-department clubbed blocks | 1 blocks | 1 blocks | 2 blocks | 2 blocks | **5 blocks** | +3 blocks |
| Block-hours (track possession) | 20.38 h | 19.25 h | 19.75 h | 19.25 h | **11.50 h** | -7.75 h |
| Track availability | 93.45% | 94.00% | 94.17% | 94.17% | **96.11%** | +1.94 pts |
| Deferred maintenance risk | 1.7% | 1.7% | 1.7% | 1.7% | **6.6%** | +4.9 pts |
| Block time utilisation | 42.6% | 45.2% | 43.1% | 45.2% | **59.5%** | +14.3 pts |
| Priority score fulfilled | 95.7% | 95.7% | 95.7% | 95.7% | **92.0%** | -3.6 pts |
| Solve time | 0.128 s | 0.124 s | 0.132 s | 0.124 s | **9.956 s** | +9.832 s |
<!-- BENCHMARK:END -->

#### Flexible block timing vs fixed windows

<!-- BLOCK_TIMING:START (generated by `python -m app.block_timing_table`; do not edit by hand) -->
Generated by `python -m app.block_timing_table` (run from `backend/`). Do not edit by hand. All data is synthetic.

The API's default profiles let the solver choose each block's start and length inside the traffic gaps (see [Flexible Block Timing](#flexible-block-timing)). Same optimiser, same weights, same work slack (0%), `block_timing="fixed"` vs `"flexible"`, with the benchmark's solver settings: 8 workers in deterministic interleaved mode, a deterministic-time budget of 100 units and a 120 s limit per pass. The full dataset is `generate_full_synthetic_dataset(seed=42)`. IBPS and the baselines share the same department crew pools and named machines across all blocks (`get_demo_fixture_resources`, `generate_full_synthetic_resources`; P28). A flexible possession ends when its work is done, so its saving is compared with baselines that do the same: "strongest trimmed baseline" is the best of the three greedy baselines on each row, each placing its tasks as usual and then possessing every used block only from its first task start to its last task end, on the 15-minute grid, at least 1 h, inside a traffic gap (`trim_possessions`); blocks used, blocks shorter than 4 h and possession lengths are those of the baseline with the fewest block-hours. "How the passes stopped": optimal = proven optimal; budget = used the whole deterministic budget; time limit = stopped by the wall clock. Each IBPS column is solved 3 times, because a column that is not proven optimal can differ between runs (with several search workers even a budget stop is not guaranteed to repeat) and a proven optimum can be one of several equally good plans; the table shows the first run and the range follows it. The API itself uses its own per-pass limits (see [Solver Settings and Reporting](#solver-settings-and-reporting)), so a live solve of the full dataset can differ from this table.

| | Demo fixture: strongest trimmed baseline | Demo fixture: IBPS fixed | Demo fixture: IBPS flexible | Full dataset: strongest trimmed baseline | Full dataset: IBPS fixed | Full dataset: IBPS flexible |
|---|---:|---:|---:|---:|---:|---:|
| Solver status | greedy (no solver) | OPTIMAL | OPTIMAL | greedy (no solver) | OPTIMAL | FEASIBLE |
| How the passes stopped (pass 1 / pass 2) | – | optimal | optimal | – | optimal | budget |
| Tasks scheduled | 28 | 19 | 25 | 140 | 142 | 182 |
| Critical tasks done | 6 of 7 | 7 of 7 | 7 of 7 | 32 of 32 | 32 of 32 | 32 of 32 |
| Blocks used | 14 | 7 | 9 | 36 | 36 | 58 |
| Block-hours (track possession) | 19.25 h | 13.25 h | 11.5 h | 93.75 h | 144.0 h | 112.0 h |
| Blocks shorter than 4 h | 14 of 14 | 1 of 7 | 9 of 9 | 33 of 36 | 0 of 36 | 57 of 58 |
| Cross-department clubbed blocks | 2 | 3 | 5 | 10 | 27 | 28 |
| Track availability | 94.17% | 95.52% | 96.11% | 87.19% | 80.33% | 84.70% |
| Block time utilisation | 45.2% | 40.0% | 59.5% | 56.3% | 35.0% | 70.9% |
| Priority score fulfilled | 95.7% | 69.9% | 92.0% | 79.9% | 80.8% | 95.2% |
| Train conflicts (lower-priority trains) | 57 | 12 | 9 | 0 | 0 | 0 |
| Wall time (measured) | 0.1 s | 2.8 s | 9.9 s | 0.0 s | 30.9 s | 68.6 s |

Flexible timing is measured first against the trimmed baselines; the 100-scenario version of that comparison is [Flexible timing (trimmed baselines)](#flexible-timing-trimmed-baselines) above. Demo fixture: against the strongest trimmed baseline (Global priority-first, 19.25 h), flexible IBPS uses 7.75 h less track, scheduling 25 tasks against at most 28 for a baseline and 7 critical tasks against at most 6. Trimming alone takes the baselines from whole windows to Siloed departments 38.25 h to 20.38 h; Global priority-first 37.0 h to 19.25 h; Department round-robin 39.0 h to 19.75 h. Against IBPS's own fixed-window plan, flexible timing possesses 1.75 h less track than fixed windows (11.5 h against 13.25 h), with possessions of 1.5 to 3.5 h; tasks scheduled 25 against 19, critical tasks done 7 against 7. Full dataset: against the strongest trimmed baseline (Department round-robin, 93.75 h), flexible IBPS uses 18.25 h more track, scheduling 182 tasks against at most 140 for a baseline and 32 critical tasks against at most 32. Trimming alone takes the baselines from whole windows to Siloed departments 144.0 h to 102.5 h; Global priority-first 144.0 h to 97.5 h; Department round-robin 144.0 h to 93.75 h. Against IBPS's own fixed-window plan, flexible timing possesses 32.0 h less track than fixed windows (112.0 h against 144.0 h), with possessions of 1.0 to 4.0 h; tasks scheduled 182 against 142, critical tasks done 32 against 32.

Identical KPIs on every repeated solve: demo fixture, fixed; demo fixture, flexible; full dataset, fixed. Full dataset, flexible (passes stopped at: budget / budget), over 3 runs: tasks scheduled 179 to 182; block-hours 109.0 h to 112.0 h; clubbed blocks 28 to 30; track availability 84.70% to 85.11%; block time utilisation 69.5% to 70.9%; priority score fulfilled 94.3% to 95.2%.

The demo-fixture block-hours are also checked by `tests/unit/test_flexible_block_timing.py` and `tests/api/test_api_block_timing.py`; `tests/unit/test_block_timing_table.py` checks that this section matches `results/block_timing.md`.
<!-- BLOCK_TIMING:END -->

#### How the KPIs are computed

How the time-based metrics are computed (every KPI is a count, a sum of hours/minutes, or a ratio of those; none uses hand-picked weights):

- **Track Availability** = (corridor-hours in the planning horizon − possession hours of the blocks used) / corridor-hours × 100. The horizon of each corridor runs from its earliest block start to its latest block end; overlapping used blocks are counted once. The API also returns it per corridor (`track_availability_pct_by_corridor`). Its gain over the baseline comes from blocks the optimizer's second pass releases (fewer block-hours).
- **Deferred Maintenance Risk** (lower is better) = sum over unscheduled tasks of priority score × days at risk / the same sum over all tasks × 100, where days at risk = max(1, days from max(task earliest start, horizon start) to horizon end) + overdue days and the horizon runs from the earliest block start to the latest block end over all candidate blocks. It is shown beside track availability because availability alone improves when work is skipped; this measure rises when it is. The API also returns the raw sum (`deferred_risk`) and `deferred_critical_tasks` (unscheduled tasks with CRITICAL priority band or severity).
- **Block Time Utilization** = sum of the estimated durations of the tasks in a used block / (block duration × `available_capacity`), capped at 100%, averaged over used blocks (`average_time_utilization_pct`; per block in `time_utilization_pct_by_block`).
- **Block Slot Utilization** = tasks placed / `available_capacity`, capped at 100%, averaged over used blocks. It counts slots, not minutes, so it reads higher than time utilization.

The old "Simulated Asset Availability" (80 + 12·critical ratio + 5·priority ratio − penalties) has been removed from the API and UI because it was not a measurement.

---

## Architecture

[ARCHITECTURE.md](ARCHITECTURE.md) has diagrams of the deployment, the backend layers and the frontend that match the current code. The overview below is the functional picture.

```
┌─────────────────────────────────────────────────────────────────┐
│                        React 19 Frontend                        │
│          Vite 8 · Tailwind v4 · Recharts · React Router        │
│                    Vercel Edge CDN (Global)                      │
└──────────────────────────┬──────────────────────────────────────┘
                           │  /api/* (HTTP proxy rewrite)
┌──────────────────────────▼──────────────────────────────────────┐
│                      FastAPI Backend                             │
│                      Render · Python 3.11                        │
│                                                                  │
│  ┌───────────────┐  ┌──────────────────┐  ┌──────────────────┐ │
│  │  Priority     │  │   CP-SAT         │  │  Metrics &       │ │
│  │  Engine       │→ │   Optimizer      │→ │  Comparison      │ │
│  │  (5-factor    │  │  (OR-Tools)      │  │  Engine          │ │
│  │   scoring)    │  │  5 constraints   │  │  KPI Dashboard   │ │
│  └───────────────┘  │  7-term objective│  └──────────────────┘ │
│                     └──────────────────┘                        │
│  ┌───────────────┐  ┌──────────────────┐  ┌──────────────────┐ │
│  │  Baseline     │  │  What-If /       │  │  Data Ingestion  │ │
│  │  Greedy       │  │  Contingency     │  │  CSV · JSON      │ │
│  │  Scheduler    │  │  Replanner       │  │  Template Upload │ │
│  └───────────────┘  └──────────────────┘  └──────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
```

---

## Repository Structure

```
IBPS-Integrated-Block-Planning-System/
│
├── backend/                        # FastAPI + CP-SAT Optimization Engine
│   ├── app/
│   │   ├── main.py                 # Application factory & ASGI entrypoint
│   │   ├── config.py               # The one settings module: server settings (pydantic-settings) + optimisation weights
│   │   ├── benchmark.py            # Benchmark script: source of every number in Key Results
│   │   ├── core/                   # Error handlers; clock.py = Asia/Kolkata (IST) datetime helpers
│   │   ├── auth/                   # Login & roles: JWT tokens, bcrypt users, PLANNER/VIEWER checks
│   │   ├── api/routes/             # REST endpoints: dashboard, tasks, blocks,
│   │   │                           #   plans, what-if, ingestion, diagnostics
│   │   ├── domain/                 # Pydantic domain models & enums
│   │   ├── services/               # Business logic & state management
│   │   ├── optimization/
│   │   │   ├── optimizer.py        # CP-SAT formulation (constraints + objective)
│   │   │   ├── baseline.py         # Greedy first-fit baselines (siloed, priority-first, round-robin) and trimmed possessions
│   │   │   ├── traffic_gaps.py     # Traffic gaps and per-slot costs for flexible block timing
│   │   │   └── candidate_model.py  # Pre-solve feasibility pruning
│   │   ├── scoring/
│   │   │   └── priority_engine.py  # 5-factor weighted priority scoring
│   │   ├── metrics/
│   │   │   └── evaluator.py        # KPI computation & plan comparison
│   │   ├── adapters/               # Synthetic data adapters (TMS/SMMS/TDMS)
│   │   ├── db/                     # Persistence: DATABASE_URL, SQLAlchemy tables, WorkspaceStore
│   │   └── data/                   # Fixture loader, synthetic data generator, section timetables (sections.py)
│   ├── migrations/                 # Alembic migrations (applied on API startup)
│   ├── alembic.ini                 # Alembic config (run `alembic upgrade head` from backend/)
│   ├── pyproject.toml              # Makes the backend installable: `pip install -e backend`
│   └── .env.example
│
├── frontend/                       # React 19 + Vite 8 + Tailwind v4 SPA
│   ├── src/
│   │   ├── App.tsx                 # Shell + routes (each page lazy-loaded as its own chunk)
│   │   ├── pages/                  # One file per page (Dashboard, Planning, Ingestion, ...)
│   │   ├── components/             # Shared UI (layout, badges, plan review, recharts chart)
│   │   ├── hooks/useAsync.ts       # Data-loading hook used by the read-only pages
│   │   ├── api/                    # Typed API client
│   │   └── test/                   # Vitest + React Testing Library smoke tests
│   ├── README.md                   # Frontend setup, scripts and structure
│   ├── vercel.json                 # Vercel deploy config + API proxy rewrite
│   └── vite.config.ts
│
├── data/
│   ├── fixtures/demo_fixture.json  # One-week demo dataset: 29 tasks, 38 per-line block windows, 2 corridors
│   ├── sections/KYN-KJT.json       # Real KYN-KJT train timetable, hand-built from public timings (P29)
│   └── generated/full_dataset.json # 200-task synthetic evaluation dataset
│
├── results/
│   ├── benchmark.json              # Benchmark output: settings, per-scenario KPIs, summary
│   ├── benchmark_tight.json        # Same for the capacity-tight family (--family tight)
│   ├── benchmark_flexible.json     # Flexible IBPS vs trimmed baselines (--block-timing flexible)
│   ├── benchmark.md                # Benchmark tables embedded in Key Results
│   ├── block_timing.json           # Flexible vs fixed block timing (app.block_timing_table)
│   └── block_timing.md             # Its table, embedded in Key Results
│
├── tests/
│   ├── unit/                       # Unit tests: constraints, scoring, metrics
│   ├── integration/                # End-to-end optimization tests
│   ├── api/                        # HTTP endpoint tests
│   ├── e2e/                        # Playwright browser tests (own package.json; starts API + Vite)
│   └── conftest.py
│
├── docs/                           # Engineering specifications & contracts
├── deliverables/                   # SIH submission artifacts (reports, problem-statement PDF)
├── ARCHITECTURE.md                 # Architecture diagrams that match the code
├── Dockerfile                      # Portable Docker image for the API (non-root, HEALTHCHECK)
├── docker-compose.yml              # Local development: API + PostgreSQL 16
├── render.yaml                     # Render Blueprint for the API
├── .github/workflows/ci.yml        # CI: fast checks on PRs; full pytest suite on main, nightly and manual runs
├── .github/workflows/keep-alive.yml # Pings the Render API every 10 min
├── requirements.txt                # Runtime Python dependencies (pinned)
├── requirements-dev.txt            # Runtime + test dependencies (pytest, pytest-xdist, httpx)
└── pytest.ini                      # Test configuration
```

---

## Quick Start

### Prerequisites

- Python 3.11+
- Node.js 22.12+ (or 24+) and npm (Vite 8 needs 20.19+/22.12+; Vitest 5 and jsdom need 22.12+)

### 1. Clone & Configure Environment

```bash
git clone https://github.com/spy-in-shadows/IBPS-Integrated-Block-Planning-System-.git
cd IBPS-Integrated-Block-Planning-System-

cp .env.example .env
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env
```

### 2. Backend

```bash
# Create virtual environment
python3.11 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# Install dependencies (runtime + test tools; use requirements.txt for runtime only)
pip install -r requirements-dev.txt
# Install the backend package itself (editable), so `import app` works from anywhere
pip install --no-deps -e backend

# Start the API server
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

`backend/pyproject.toml` declares the package (`app`) and its dependencies with lower bounds; `requirements.txt` pins the exact versions that CI, Render and Docker install. Without the editable install, run uvicorn from `backend/` or pass `--app-dir backend`.

API docs available at **http://localhost:8000/docs**

With no `DATABASE_URL` the API stores workspaces in the SQLite file `ibps.db` at the repository root (created and migrated on first start; delete it to start clean). For PostgreSQL instead, run `docker compose up --build` (API + Postgres) or see [Persistence](#persistence-database).

### 3. Frontend

```bash
cd frontend
npm install
npm run dev
```

App available at **http://localhost:5173**. See [frontend/README.md](frontend/README.md) for the scripts, tests and code layout.

---

## Running Tests

```bash
# Run every backend test (unit, API, integration; slow ones included) from project root
.venv/bin/pytest

# What a pull request runs: everything except the slow full-dataset checks. Independent
# tests under pytest-xdist (one worker per CPU), then the serial ones (CP-SAT solves,
# wall-clock checks) without xdist
.venv/bin/pytest -n auto -m "not slow and not serial"
.venv/bin/pytest -m "serial and not slow"

# What main, the nightly run and manual runs run: the same two steps, slow tests included
.venv/bin/pytest -n auto -m "not serial"
.venv/bin/pytest -m serial

# Frontend smoke tests (Vitest + React Testing Library, API mocked; no backend needed)
cd frontend && npm test

# End-to-end browser tests (Playwright, tests/e2e). Starts the API on :8000 (fresh SQLite
# file, a test planner account) and the Vite dev server on :5173 itself, then: open the app,
# log in, load the demo, optimise, approve, export the schedule and the Rolling Block
# Programme; plus the cold-start screen and phone-width layout checks. Needs the frontend's
# npm install first. PYTHON picks the interpreter with the backend dependencies.
cd tests/e2e && npm ci && npx playwright install chromium
PYTHON=../../.venv/bin/python npx playwright test

# Tests always use a temporary SQLite database (tests/conftest.py overrides DATABASE_URL
# and deletes it afterwards), so they never touch ibps.db or a real PostgreSQL.

# CLI audit benchmark (terminal output of a full optimization run + solver diagnostics).
# Needs `pip install -e backend`; `ibps-demo --audit` does the same.
.venv/bin/python -m app.cli --audit

# Rewrite data/*.json from the generator (otherwise only created when missing)
.venv/bin/python -m app.cli --regenerate

# Benchmark: regenerate results/ and the Key Results tables (run times: see Key Results)
cd backend && ../.venv/bin/python -m app.benchmark --scenarios 100 --seed 42 \
  && ../.venv/bin/python -m app.benchmark --family tight --scenarios 100 --seed 42 \
  && ../.venv/bin/python -m app.benchmark --block-timing flexible --scenarios 100 --seed 42 --update-readme

# Flexible vs fixed block timing: regenerate results/block_timing.* and its Key Results section
# (--render-only re-renders from the committed JSON without solving)
cd backend && ../.venv/bin/python -m app.block_timing_table --update-readme
```

The report generator in `tools/` needs one extra package that the API does not:

```bash
pip install -r requirements-tools.txt
python tools/build_sih_project_report.py   # writes deliverables/*.docx
```

### Testing: what runs where

Two pytest markers (`pytest.ini`) split the backend suite:

- `slow`: tests that solve the full 200-task synthetic dataset, where both CP-SAT passes run to their time limits. They keep their limits and assertions; they only move out of the pull-request run. Today: `tests/integration/test_full_dataset_possession.py`, `tests/integration/test_full_dataset_solver_reporting.py`, `test_full_dataset_flexible_solves_within_time_limit` (`tests/unit/test_flexible_block_timing.py`), `test_api_dataset_switching` (`tests/api/test_api_endpoints.py`), `test_reset_and_dataset_switch_stay_in_their_workspace` (`tests/api/test_api_workspaces.py`) and `test_health_answers_within_1s_while_full_dataset_ingest_runs` (`tests/api/test_api_ingest_limits_and_responsiveness.py`).
- `serial`: tests that must not share the CPU with other tests. That is every module that runs CP-SAT solves (`pytestmark = pytest.mark.serial` at the top of the file): a solve has a wall-clock time limit, so under pytest-xdist on a 4-vCPU runner it can stop at its limit with a worse or empty plan, and the test fails for a reason that is not a bug (seen on the first CI run of P23). The same goes for tests that assert wall-clock time (model build time, solve budget, `/api/health` latency). Serial tests never run under xdist; CI runs them in a separate step.

The remaining tests are independent (each xdist worker gets its own temporary SQLite database from `tests/conftest.py`) and run under xdist. Since most of the suite solves, the pull-request speed-up comes from splitting it over several runners, not from xdist.

The [CI workflow](.github/workflows/ci.yml) runs these jobs in parallel, with pip and npm caches:

| Trigger | Backend | Frontend | End-to-end |
|---|---|---|---|
| Pull request | `pytest -m "not slow"` (independent tests under xdist, then serial tests), split over four runners (unit: work slack + benchmark; unit: the rest; four API files; the other API files + integration) | `npx tsc -b`, `npx oxlint`, `npx vitest run`, `npx vite build` on Node 22 | Playwright against a local API and Vite server (HTML report uploaded when it fails) |
| Push to `main`, nightly (02:00 IST), manual (`workflow_dispatch`, any branch) | Full suite, slow tests included (independent tests under xdist, then serial tests), split over the same four runners as pull requests, 30-minute timeout each (one runner ran past 30 minutes after P28) | same | same |

So every test runs on `main`; a slow test that breaks on a pull request is caught by the push to `main` or by a manual run of the workflow on the branch (Actions → CI → Run workflow). `tests/unit/test_ci_config.py` checks the triggers, that the pull-request shards and the full-suite shards each run every test file exactly once, and that the full-suite job deselects nothing. The CI badge at the top shows the latest result.

The test suite (unit, integration and API) covers the items below.

The suite covers:

- CP-SAT hard constraints (corridor isolation, crew capacity over time inside a block, precedence, safety incompatibility)
- Priority scoring engine (5-factor weighted formula)
- Objective function terms (same-section clubbing incentive, critical bonus, penalty terms)
- Track sections and task timing (tasks 50 km apart are not clubbed; tasks whose crews exceed capacity run one after another; per-task start/end in plans and the CSV export), for both the optimiser and the baseline
- Baseline greedy schedulers (three strategies; incompatible tasks never share a block; successors wait for predecessors; strongest-baseline-per-KPI comparison)
- Metrics evaluator & KPI computation
- What-if emergency replanning and task displacement
- Planner review workflow (status transitions, pin/unpin/move with rejection reasons, hard pins on re-optimise, audit log, exports)
- Rolling Block Programme export (one row per block and section, block time and departments match the plan, approver once approved, valid multi-page PDF from the built-in writer)
- Guest mode (a guest can generate a plan on the demo fixture and gets the benchmark's demo-fixture row, cannot approve, edit, upload or switch datasets, is rate-limited per IP and per workspace with `429` and `Retry-After`, has each solve's CP-SAT time capped, and works in a guest workspace that is never saved; planners are not limited; download links reach the right workspace; the one-off solver warm-up)
- Demo script and slide 4 numbers (every number in `docs/DEMO_SCRIPT.md` and `docs/DECK_SLIDE_4.md` appears in `results/benchmark.md`, and their KPI tables match the benchmark table row by row)
- Benchmark script (2-scenario smoke run, same-seed reproducibility, README tables match `results/benchmark.md`, both families and the demo fixture's percentile line present, committed tight results match their generator)
- Scenario generators (`tests/unit/test_scenario_generators.py`: overdue days agree with the deadline in every generator; the capacity-tight generator's demand/capacity ratio, week, corridors, windows, shared sections, precedence and incompatible pairs)
- Overdue/deadline rule in the data (`tests/unit/test_overdue_rule_data.py`: every task in the demo fixture and the full dataset, from code and from the committed JSON, obeys `MAX_DAYS_PAST_DUE`)
- Flexible vs fixed table (`tests/unit/test_block_timing_table.py`: the README section is exactly `results/block_timing.md`, rendered from `results/block_timing.json`; a fresh demo-fixture solve is proven optimal with the committed block-hours; the trimmed-baseline column matches a fresh greedy run and is the best of the three per row; ranges are shown when repeated solves differ)
- Trimmed baselines (`tests/unit/test_trimmed_baselines.py`: on the demo fixture, the full dataset and loose and tight scenarios, every trimmed baseline block's possession covers all its tasks, lies inside a traffic gap with no premium train, is on the 15-minute grid, at least 1 h and never longer than its window; task placement and work KPIs do not change; a block whose tasks fit in no gap keeps its whole window and is counted) and the flexible benchmark (`tests/unit/test_benchmark.py`: same scenarios as the loose family, trimmed baselines, status counts, pass stops and gaps reported, fixed-window tables unchanged; `tests/api/test_api_block_timing.py`: the Comparison page and dashboard compare a flexible plan with trimmed baselines and a fixed-window plan with whole windows)
- Planning horizon and rolling re-plans (a weekly plan never uses a block outside its 7 days and leaves out tasks that cannot start in them, a monthly plan reaches 30 days, frozen blocks keep the same tasks, task times and possession after a rolling re-plan and after re-optimising it, planner edits cannot touch frozen blocks or leave the horizon, `409`/`422` errors)
- Lines (`tests/unit/test_lines.py`: an UP train does not conflict with a DN-only block and does with a BOTH block, premium trains are hard conflicts only on their line, traffic gaps per line, line coverage (`LINE_MISMATCH`), clubbing only for compatible lines in the KPI and in the optimiser's bonus, half-corridor possession for single-line blocks, a gang or a machine cannot work UP and DN at once, for IBPS and every baseline; `tests/unit/test_sections.py`: the KYN-KJT section file loads and validates and rejects bad data, its paths run on the line of their direction, power blocks take BOTH where the OHE is common, the demo fixture and the tight generator use per-line blocks)
- Crew pools and machines across blocks (`tests/unit/test_resource_pools.py`: two overlapping blocks on different corridors that need the same tower wagon get it once, for IBPS in fixed and flexible timing and for every baseline and trimmed baseline; machine buffers between back-to-back blocks; a depot's gangs shared across corridors; whole gangs; the per-block crew limit still applies; diagnostics name the clashing machine or pool and the task holding it; unknown machines are rejected; frozen work keeps its machine; no plan on the fixture, a loose and a tight scenario breaks a pool or machine. `tests/api/test_api_resource_pools.py`: CSV templates and upload, `422` for an unknown machine, planner moves rejected with `RESOURCE_CLASH`, pools and machines survive a restart)
- Flexible block timing (traffic gaps from premium trains, 15-minute grid and 1 h minimum, interval-dependent train/goods penalties, shorter possessions and fewer block-hours than fixed windows on the demo fixture, full dataset feasible within the time limits, planner moves widening a chosen possession, `/api/blocks` and `/api/trains` fields)

---

## Optimization Formulation

IBPS uses **Google OR-Tools CP-SAT** (Constraint Programming with SAT-based search) to solve the multi-department maintenance scheduling problem.

### Decision Variables

$$x_{i,j} \in \{0, 1\} \quad \forall \text{ feasible (task } i\text{, block } j\text{) pair}$$

$$\text{sched}_i \in \{0, 1\}, \quad u_j \in \{0, 1\} \quad \text{(task scheduled indicator, block used indicator)}$$

$$s_{i,j} \in [0,\; L_j - d_i] \quad \text{(start of task } i \text{ in minutes from the start of block } j\text{; } L_j \text{ = block length, } d_i \text{ = task duration)}$$

With flexible block timing (the default, see [Flexible Block Timing](#flexible-block-timing)) each block also has an optional interval on its 15-minute slot grid:

$$a_j \le b_j,\quad \ell_j = b_j - a_j \in \{0\} \cup [4,\; \text{longest gap}_j] \text{ slots}, \quad \text{act}_{j,k} = 1 \iff u_j \wedge a_j \le k < b_j$$

and every assigned task works inside it: $x_{i,j} \Rightarrow 15 a_j \le s_{i,j}$ and $s_{i,j} + d_i \le 15 b_j$ (minutes from the grid start).

### Hard Constraints

| # | Constraint | Description |
|---|---|---|
| 1 | $\sum_j x_{i,j} \le 1$ | Each task assigned to at most one block |
| 2 | $\text{Cumulative}_j\big(\{[s_{i,j},\, s_{i,j}+d_i) \text{ if } x_{i,j}\},\ \text{crew}_i,\ \text{Capacity}_j\big)$ | Crew capacity over time: each assigned task is an optional interval of its duration inside the block, and the crew working at any moment is at most `resource_capacity`. Tasks whose crews add up to more than the capacity run one after another, not side by side |
| 3 | $\sum_i x_{i,j} \le \text{Slots}_j$ | Available task slot capacity per block |
| 4 | $\text{sched}_B \le \text{sched}_A$ and temporal ordering | Precedence dependencies between tasks |
| 5 | $x_{i,j} + x_{k,j} \le 1$ | Safety incompatibility (mutual exclusion within same block) |
| 6 | $x_{i,j} = 1$ for each planner pin $(i, j)$ | Hard pins, only on `POST /api/plans/{id}/reoptimize` (see [Planner Review & Approval](#planner-review--approval)) |
| 7 | $\text{Cumulative}_p\big(\{[o_j + s_{i,j},\, o_j + s_{i,j}+d_i) \text{ if } x_{i,j}\},\ g_i,\ G_p\big)$, $\text{NoOverlap}_m\big(\{[o_j + s_{i,j},\, o_j + s_{i,j}+d_i+b_m) \text{ if } x_{i,j}, m \in M_i\}\big)$ | Department crew pools and named machines across **all** blocks and corridors (P28; see [Crew Pools and Machines](#crew-pools-and-machines)). $o_j$ = block $j$'s start on one shared time axis, $g_i$ = whole gangs task $i$ needs, $G_p$ = gangs at depot $p$, $M_i$ = machines task $i$ lists, $b_m$ = machine $m$'s travel/turnaround buffer. Constraint 2 still limits the crew inside each block |
| 8 | $x_{i,j} = 0$ unless block $j$ takes task $i$'s line | Lines (P29; see [Lines and a Real Section Timetable](#lines-and-a-real-section-timetable)): a block on BOTH lines serves any task, an UP or DN block only tasks on its line or with no line; pruned before the solve (`LINE_MISMATCH`) |

Pre-solve, infeasible pairs are pruned by the **CandidateModel** on corridor mismatch, line mismatch (P29), track-section mismatch (a block with `section_ids` only serves those sections), deadline violations, and train conflict windows (premium trains on the block's line) — dramatically reducing the problem search space.

Each scheduled task reports its own `scheduled_start` and `scheduled_end` (start + duration) inside the block, not the block's start and end. CP-SAT's start times are shifted as early as the crew limit allows, keeping the order CP-SAT chose, so the reported times are compact.

### Crew Pools and Machines

A block's `resource_capacity` only limits the crew inside one possession. Gangs and machines are shared across the division, so since P28 a dataset also has **resource pools** (`ResourcePools` in `backend/app/domain/models.py`; rules in `backend/app/optimization/resources.py`):

- **Crew pools** (`CrewPool`): per department, the gangs at one depot (`gangs`, `gang_size`) and the corridors the depot serves. A task of that department on one of those corridors holds ceil(crew / gang size) whole gangs while it works; at no moment, across all blocks and corridors, may the depot's tasks hold more gangs than it has. Each department and corridor has at most one depot; a task with no depot for its department and corridor is limited only by its block.
- **Machines** (`Machine`): named machines (tower wagon, tamping machine, ballast cleaning machine, breakdown crane, UTV, ...) with a home corridor and a travel/turnaround `buffer_minutes`. `MaintenanceTask.resource_requirements` lists the machine ids a task needs; the machine is busy for the task's working time plus the buffer, so two uses of one machine never overlap, in any block on any corridor. A task naming a machine that is not in the list is rejected (ingestion `422`, `UnknownMachineError` in the solvers).
- **Same rules for every planner.** The optimiser adds one cumulative per crew pool and one no-overlap per machine over the task intervals of all blocks (constraint 7 above), in fixed and flexible block timing; the greedy baselines check the same pools and machines when they place a task (the earliest minute where the block's crew, the depot's gangs and the machines all fit), and so do their trimmed variants (which keep the same task times), planner moves and pins (`RESOURCE_CLASH: ...` in `422` reasons) and rolling re-plans (frozen work keeps its gangs and machines). Reported task times are shifted as early as the block's crew, the pool and the machines allow.
- **Diagnostics.** When a task is unscheduled because its depot's gangs or a machine are taken, `GET /api/plans/diagnostics` says which: e.g. `RESOURCE_CLASH in BLK-…: MACHINE_CLASH: TW-KYN-01 (TOWER_WAGON) is held by TASK-… in BLK-… (+<buffer> min travel/turnaround)` or `CREW_POOL_CLASH: … gangs of depot KALYAN … are held by …`.
- **Data.** The demo fixture (`get_demo_fixture_resources`): an Engineering depot per corridor, one S&T and one TRD depot at Kalyan for both corridors, a tower wagon per corridor, a tamping machine, a breakdown crane, a ballast cleaning machine and a UTV; only machine work lists machines (hand tools travel with the gang). The synthetic generators (`synthetic_resources`) pair consecutive corridors: each pair has one depot per department and one tower wagon, tamping machine, ballast cleaning machine and UTV; a task's machine follows from its type (contact wire and cantilever work: tower wagon; turnout tamping, ballast cleaning, rail renewal: their machine), with no new random draws, so every other field of every seeded scenario is unchanged. Gang counts, gang sizes and buffers are in the code and in each results JSON (`settings.resources`).
- **CSV input.** Optional `crew_pools_csv` (`Pool ID, Department, Depot, Corridors, Gangs, Gang Size`) and `machines_csv` (`Machine ID, Machine Type, Department, Home Corridor, Buffer (min)`) on `POST /api/ingest/csv` (and `crew_pools_file` / `machines_file` on `/api/ingest/upload-files`); templates at `/api/ingest/templates/crew_pools` and `/machines`. Each one left out keeps the current list. The tasks template has a `Machines` column (`;`-separated machine ids). Pools and machines are stored with the dataset (`datasets.resources`, migration `0003`); a dataset stored before P28 has none and is planned without them.

### Objective Function (Maximization)

$$\max \; \underbrace{10 \sum_{i,j} P_i \cdot x_{i,j}}_{\text{priority completion}} + \underbrace{500 \sum_{i \in C} \text{sched}_i}_{\text{critical bonus}} - \underbrace{800 \sum_{i \in C} (1-\text{sched}_i)}_{\text{critical penalty}} + \underbrace{350 \sum_j e_j}_{\text{clubbing bonus}} - \underbrace{40 \sum_j H_j \cdot u_j}_{\text{possession hours}} - \underbrace{15 \sum_j D_j \cdot u_j}_{\text{train disruption}} - \underbrace{\sum_j G_j \cdot u_j}_{\text{goods traffic}}$$

Where $P_i$ = task priority score, $C$ = critical tasks, $e_j = \sum_s e_{j,s}$ with $e_{j,s}$ = departments working in track section $s$ of block $j$ beyond the first (clubbing; 0 if one or none), $H_j$ = block duration in hours, $D_j$ = train disruption penalty, $G_j$ = goods traffic cost.

The three penalty terms above are the **fixed-window** form (a used block costs its whole window). With flexible block timing they are functions of the chosen interval, built from costs precomputed per 15-minute slot: possession hours $= \ell_j / 4$, a lower-priority train is penalised (once per block) only if one of the slots it runs in is possessed, and the goods cost of a forecast window is spread evenly over its slots, so only the possessed slots pay.

### Flexible Block Timing

A block window is the envelope the division can grant, not a fixed possession. The solver chooses when the possession starts and how long it lasts (`backend/app/optimization/traffic_gaps.py`, `optimizer.py`):

- **Traffic gaps** are derived per corridor from the timetable: the periods with no priority-1 (premium) train, cut to each block window and snapped inward to the 15-minute clock grid. Only gaps of at least 1 h can hold a possession. A window that overlaps a premium train is no longer rejected outright; the possession just has to sit in one of its gaps (in fixed mode such a window is unusable).
- Each block is an optional CP-SAT interval with variable start and length: whole 15-minute slots, at least 1 h, at most the gap length, inside one gap. Tasks are scheduled inside the chosen interval with the same crew-over-time limit as before.
- The candidate check uses the longest gap for the duration test and the span from the first to the last gap for the earliest-start/deadline test; precedence still compares whole windows (conservative).
- Some optimal plan always starts a possession on a cost-segment start or ends it on a segment end (shifting it inside a stretch of equal-cost slots never raises the cost), so that is added as a symmetry-breaking constraint, together with redundant cuts linking task durations to the possession length. Among equal-cost placements the reported possession is the earliest.
- Settings: `block_timing.mode` (`"flexible"` default, `"fixed"`), `slot_minutes` (15), `min_block_minutes` (60) in `backend/app/config.py`; `BlockPlanOptimizer.solve(block_timing=...)` overrides the mode per solve.
- Exception for the demo: when the demo fixture loads (a new workspace or **Reset to Demo Fixture**), the plan generated with it uses the `fixed_windows` profile ("Fixed Windows (benchmark settings)": balanced weights, whole-window possessions). The fixture is built so that every optimal plan has the same KPIs (whichever the solver finds), so the Comparison page shows the "Illustrative scenario: demo fixture" row of `results/benchmark.md` with no manual step (`tests/api/test_api_demo_path.py`). The Schedule Planning page starts its profile selector on the loaded plan's profile, and the Diagnostics page re-solves with the active plan's block timing. The full dataset and uploaded data keep the default profile.

- Comparisons with the greedy baselines are like for like: a flexible plan is compared with baselines whose possessions are trimmed to their tasks (`trim_possessions` in `backend/app/optimization/baseline.py`: first task start to last task end, snapped out to the 15-minute grid, at least 1 h, inside a traffic gap; the tasks they place do not change), and a fixed-window plan with whole-window baselines. This holds for the benchmark's [Flexible timing (trimmed baselines)](#flexible-timing-trimmed-baselines) section, the [Flexible block timing vs fixed windows](#flexible-block-timing-vs-fixed-windows) table, the Comparison page and the dashboard.

Plans carry `block_timing` and `block_windows` (block_id → chosen `start_time`/`end_time`). All possession KPIs (block-hours, track availability, time utilisation, train conflicts, goods exposure) use the chosen interval. `GET /api/blocks` returns each block's `possession_start_time`/`possession_end_time`/`possession_hours`, `timing_chosen_by_solver` and `traffic_gaps`; the dispatch CSV has `Possession Start`/`Possession End` columns. The Blocks page Gantt draws each window as an outline, the chosen possession as a solid bar inside it, and the train paths (`GET /api/trains`; premium trains hatched) on the same time axis.

### Track Sections and Clubbing

Clubbing only counts work at the same place. Every task has a `section_id`, a fixed 10 km stretch of its corridor (`SECTION_LENGTH_KM` in `backend/app/domain/location.py`), e.g. `KYN-PUN:KM100-110` for KM 104. Two departments in the same block count as clubbed only if they work in the same section. Since a section is 10 km long, two tasks in one section are always less than 10 km apart, so tasks 50 km apart (KM 30 and KM 80, KM 61 and KM 111, KM 5 and KM 55, ...) never earn the clubbing bonus or count in the "Cross-department clubbed blocks" KPI, wherever they sit. The trade-off is that sites a few km apart on either side of a section boundary (KM 59 and KM 61) do not club either; a CSV upload can give such tasks the same `section_id` explicitly, and an explicit `section_id` is kept as given. A block may list `section_ids` to restrict which sections it serves (empty = the whole corridor). The demo fixture and the synthetic generator derive each task's section from its KM post; their blocks cover the whole corridor. A task without a section (no KM post in its location) only clubs with other such tasks in the same block.

Lines (P29): only work on compatible lines shares a possession. Work on the UP line and work on the DN line of one section do not club, even in a block on both lines; work on BOTH lines (or with no line) clubs with either. The optimiser's clubbing bonus counts, per section, the best group of compatible work in the block, and the KPI counts the same groups.

CSV input: the tasks template has a `Track Section` column (if blank, ingestion derives it from a `KM x/y` location and logs the correction, or warns if there is no KM post); the blocks template has a `Track Sections` column (`;`-separated, blank = whole corridor). The column cannot be called just `Section`, because that header already means the corridor.

### Lines and a Real Section Timetable

Corridors are double-line (P29; `backend/app/domain/lines.py`). A block is granted on the **UP** line, the **DN** line or **BOTH** (a full traffic block); on Central Railway UP is towards Mumbai.

- **Trains** run on the line of their direction (`TrainMovement.direction`: UP → UP, DOWN → DN; a BIDIRECTIONAL train uses both). A train conflicts only with blocks on its line or on BOTH, for the hard premium-train rule, the traffic gaps of flexible timing, the train-disruption penalty and the "train conflicts" KPI. Goods forecasts have no direction and stay per corridor.
- **Tasks** name the line their work is on (`MaintenanceTask.line`: UP, DN, BOTH or none). A block serves a task when it takes the task's line (constraint 8). Power blocks (TRD/OHE work) take **BOTH** lines where the section's OHE is common to both lines; that is a section attribute (`ohe_common` in the section file; `power_block_line` and `power_block_line_errors` in `backend/app/data/sections.py`).
- **Possession** is weighted by the share of the corridor a block takes (`line_share`): a single-line block counts half the corridor-hours of a BOTH block in block-hours, and track availability takes the union of possessions per line and averages the two lines (an UP block and a DN block at the same time are one full closure). The optimiser's block-hour penalty and its possession pass use the same weights. Data where every block is on BOTH (corridor-level) gives exactly the numbers it gave before P29.
- **Clubbing** counts only work that can share a possession: same section and compatible lines (see [Track Sections and Clubbing](#track-sections-and-clubbing)).
- **Crew pools and machines** (P28) are shared across lines: a gang or a machine cannot work the UP line and the DN line at the same time (`tests/unit/test_lines.py`).
- **CSV input:** an optional `Line` column in the tasks and blocks CSVs (`UP`, `DN`/`DOWN`, `BOTH`). Blank means unknown for a task (any block) and BOTH for a block; anything else is a warning and the blank rule applies. An uploaded file's lines are taken as given (no OHE check).

**Real section timetable.** `data/sections/KYN-KJT.json` is the Kalyan Jn - Karjat Jn section (KYN-KJT, Central Railway, Mumbai division) with 58 UP and 62 DN train paths a day: train number, name, direction, times at KYN and KJT, and priority class (Karjat locals, 95xxx/96xxx: suburban EMU, priority 3; every other train: mail/express, priority 2; no train on this section is premium). It was built by hand on **2026-12-06** from the public train timings on erail.in's "trains between stations" pages (KYN↔KJT, TNA↔LNL and DR↔LNL; the URLs are in the file's `source`), not copied in bulk: `tools/sections/build_kyn_kjt.py` holds the hand-transcribed rows and writes the file. Approximations, all listed in the file (`approximations`, `ohe_common_note`): a train that passes KYN or KJT without stopping gets a time there by linear interpolation between the published stops around it, on approximate chainage (marked `"timing": "interpolated"`; real passing times differ); listings of one service class at most 1 minute apart are one path (`shares_path_with`), and a path whose days of running could not be read is assumed to run daily (`"days": "assumed_daily"`); trains whose Mumbai-side station is Panvel or Vasai Road (assumed to run via Karjat-Panvel, not over KYN-KJT) and temporary 0xxxx specials are left out (`excluded`); the times are those of one listing day, and the timetable changes over the year; and the common OHE is an assumption, not from a published source. `load_section` validates the file (stations in order, exactly the lines UP and DN, unique train numbers, a priority class and a listed source for every train, published paths timed at both ends, at least 50 paths per direction).

**Where lines are used.** The demo fixture (below) and the capacity-tight generator use per-line blocks. The capacity-tight generator (`generate_tight_scenario`, P29 version) puts each corridor's night possession on the UP or the DN line on alternate nights, with one drawn night a week a full traffic block on both lines; day windows get a drawn line; each work site draws a line, and its TRD work takes BOTH where the corridor's OHE is drawn as common (half the corridors on average); a site's anchor night is one whose block covers all its work. The loose generator (`generate_synthetic_scenario`) and the 200-task full dataset stay corridor-level: every block on BOTH and no task lines, so their results are unchanged by P29.

**The demo fixture with lines.** Every night, 00:30-04:30, each corridor offers an UP-line and a DN-line block (`BLK-xx-NIGHT-dd-UP`, `-DN`), and KYN-PUN, whose OHE is taken as common (from the section file), also a full traffic block on both lines (`BLK-KP-NIGHT-dd`), which its power blocks need; the three day windows are single-line. KYN-PUN's trains are the KYN-KJT timetable above, every day of the week: the section is the first 46 km of the corridor, and work further towards Pune is planned against the same trains (an approximation). CSTM-KYN keeps its synthetic timetable. Fixture task lines are synthetic: Engineering and S&T work on the UP line in even 10 km sections and the DN line in odd ones; TRD work on BOTH on KYN-PUN and on its section's line on CSTM-KYN (OHE not common there, a synthetic attribute). The real timetable has trains on both lines inside every KYN-PUN night block (the DN line's night gap starts after 02:30; the UP line's trains run from 02:30 onwards, with one earlier mail train), so every KYN-PUN night possession costs train disruption; with whole-window possessions IBPS leaves low-value KYN-PUN work for a later week rather than disrupt those trains, while the greedy baselines book it. The fixture tables in [Key Results](#key-results) show the effect.

### Joint Weekly Plan (Durg-Nagpur)

The Joint Weekly Plan page plans one week for all three departments before anyone asks for a block. It takes their pending jobs, fits them into the maintenance windows the timetable allows, and proposes the blocks: section, line, time and the jobs in each. Jobs left out are listed with the reason.

- **Windows are real.** `data/corridor_windows/DURG-NGP-2022-23.csv` holds the daily window of each line in the 31 sections between Durg and Nagpur, from the Nagpur Division working time table 2022-23 (read from a third-party copy; check against a current one). In 19 sections the two lines' windows never overlap, so work that needs both lines closed has no standard window there.
- **Jobs are made up** (`backend/app/data/durg_nagpur.py`, 90 jobs from one fixed seed), and so are gangs, machines and depots. The page lists every assumption.
- **Two rules for every planner** (optimiser and greedy baselines), for blocks that name their sections: two blocks never close the same section and line at the same time, and both lines are closed only if a job in the block needs both.
- **Not in this slice:** goods traffic and trains inside a window, a monthly plan, uploading windows for another line, and time to set up and hand back the line.

It is the workspace's ordinary plan (dataset `durg_nagpur`), so review, approval and export work as for any other. `python -m app.joint_plan_check` (from `backend/`) repeats the week with 20 other made-up job lists and compares it with two versions of today's method. In both, departments plan one after another:

| Limit, set before the first run | Departments share a block by chance | Departments never share a block |
|---|---:|---:|
| No urgent job lost | 20 of 20 weeks | 20 of 20 weeks |
| At least as many jobs, with at least 15% fewer block-hours | **9 of 20 weeks** | **19 of 20 weeks** |
| Block-hours saved, average (range) | 15.7% (7.9% to 26.4%) | 24.5% (12.3% to 34.4%) |

Always quote the two columns together, and say that the jobs are made up:

- The first column was the original test, and IBPS **missed it**: 15% was reached in only 9 weeks. The second column was added after that miss.
- The first column is generous to today's method, because about 23% of its blocks end up shared. The national auditor found that 2.2% of blocks were combined in 11 zones in March 2019, South East Central Railway among them ([CAG Report 22 of 2021, chapter 2](https://d1jmc0u14z2tmp.cloudfront.net/uploads/download_audit_report/2021/Chapter%202-0624d8042c49185.46299461.pdf), para 2.1.8.5). Railways have since been told to combine blocks, and we found no newer figure.

All plans are optimal or within rounding of it, so a longer solve would not help. Source: `results/joint_plan_check.json`.

### Second Pass: Minimise Possession Hours (lexicographic)

The weighted objective alone leaves every usable block open, because a block's tasks are worth more than its hour penalty. A second CP-SAT solve, seeded with the first solution (`AddHint`), then trades a small, bounded amount of that objective for shorter track possession:

$$\min \; \sum_j \text{minutes}_j \cdot u_j \quad \text{s.t.} \quad \text{Obj} \ge Z^*_1 - (1-\rho)\,|Z^*_1|, \quad \sum_{i \in C} \text{sched}_i \ge \text{critical scheduled in pass 1}$$

where $Z^*_1$ is the pass-1 objective and $\rho$ is `possession_pass.objective_retention_ratio` in `backend/app/config.py` (default **1.0**, i.e. 0% work slack: pass 2 gives up nothing and only picks, among the best pass-1 plans, the one with the fewest block-hours; a planner can allow some work slack per plan, ρ = 1 − slack / 100; see the work-slack table in [Key Results](#key-results)). Ties on block-minutes are broken by the original objective. If pass 2 finds no solution, the pass-1 plan is kept. In what-if replans, every pinned assignment that pass 1 kept is fixed in pass 2, so the second pass never moves or drops unaffected commitments to save hours. Settings: `possession_pass.enabled` (default on), `objective_retention_ratio`, `time_limit_seconds` (default 30 s, env `IBPS_POSSESSION_TIME_LIMIT_SECONDS`; CP-SAT stops earlier once it proves optimality). The `objective_breakdown` of a plan reports `primary_pass_objective_value`, `primary_pass_objective_floor`, `primary_pass_block_hours`, `primary_pass_gap_pct`, `possession_pass_gap_pct`, `possession_pass_applied` and `solver_wall_time_seconds` (CP-SAT time across both passes).

**Same-work mode** (`work_floor: "best_baseline"` on `POST /api/plans/optimize`, "Match greedy's work, use least track" on the Planning page; `backend/app/optimization/work_floor.py`) answers the problem statement's question directly: with at least the work the best greedy plan does, how much track time does IBPS give back? The three baselines run first; both passes get hard floors (critical tasks done ≥ the best baseline's, priority fulfilled ≥ the best baseline's in the objective's integer units, and every critical task all three baselines schedule stays scheduled), and pass 2 minimises block-minutes under those floors with no floor on $Z^*_1$ (no work slack applies). The floors are the best baseline value on each measure, so they can come from different baselines. Task count is not floored, so the plan may do fewer, higher-priority tasks than the busiest baseline. The result is the "Same work, less track" section of [Key Results](#key-results).

`objective_profile` values `balanced` (default), `high_safety`, `high_traffic_penalty` and `fixed_windows` run the second pass; `pure_csp` (feasibility only, no objective) does not. `balanced`, `high_safety` and `high_traffic_penalty` use flexible block timing; `fixed_windows` is `balanced` with the old fixed-window model (every used block possessed for its whole window), and `pure_csp` also uses whole windows. With flexible timing, pass 2 minimises the possessed minutes $\sum_j 15\,\ell_j$ instead of whole-window minutes. Re-optimising a plan and what-if replans keep the block timing mode of the plan they start from.

`tests/integration/test_full_dataset_possession.py` (marked `slow`; it runs the default flexible block timing and the default 0% work slack) checks on the full 200-task dataset that the optimizer uses fewer block-hours than the siloed baseline with whole-window possessions (a guard on the possession pass, not a measure of the flexible-timing saving: against baselines with trimmed possessions see [Flexible block timing vs fixed windows](#flexible-block-timing-vs-fixed-windows)), clears more critical tasks, clubs more departments in the same section, keeps the pass-1 objective floor (at 0% work slack: the pass-1 objective itself), stays within 5 points of the baseline's priority-% and finishes inside the two configured CP-SAT time limits plus 10 s (70 s by default). The time check follows the solver limits rather than a fixed 60 s because pass 2 does not close its proof on this dataset and runs to its limit: with 4 search workers (a GitHub runner) pass 1 can run to its limit too. Skip it with `pytest -m "not slow"`.

### Solver Settings and Reporting

CP-SAT settings are read from environment variables each time a config is created (`backend/app/config.py`):

| Env var | Default | Render (`render.yaml`) | Meaning |
|---|---|---|---|
| `IBPS_SOLVER_WORKERS` | 8 | 2 | CP-SAT parallel search workers |
| `IBPS_SOLVER_TIME_LIMIT_SECONDS` | 30 | 30 | Time limit for pass 1 (weighted objective) |
| `IBPS_POSSESSION_TIME_LIMIT_SECONDS` | 30 | 10 | Time limit for pass 2 (possession minimisation) |

A malformed value (e.g. `IBPS_SOLVER_WORKERS=eight`) or an out-of-range one (workers < 1, time limit ≤ 0) raises an error at startup that names the variable.

Every optimized plan (`POST /api/plans/optimize`, `GET /api/plans/latest`) and `GET /api/plans/diagnostics` report:

- `solver_status` — `OPTIMAL` only when both passes are proven optimal; otherwise `FEASIBLE` (or `INFEASIBLE` / `TIMEOUT` / `UNKNOWN`).
- `optimality_gap_pct` — |best bound − objective| / max(1, |objective|) × 100 for the pass-1 weighted objective; `0` = proven optimal. `null` for the baseline and the `pure_csp` profile.
- `wall_time_seconds` — end-to-end optimizer time: model build + both CP-SAT passes + solution extraction.
- `model_build_seconds` — time to build the CP-SAT model before the first solve.

Diagnostics also returns `objective_value`, `num_search_workers` and `time_limit_seconds`, and the Diagnostics page shows the real status, gap and timings.

Measured on the 200-task dataset (10-core laptop):

| | Before | After |
|---|---|---|
| Model build (median of 5) | 0.100 s | 0.032 s |
| Pass 1 (1 worker → 8 workers) | 30.0 s, time limit, FEASIBLE | ~0.1 s, OPTIMAL |
| Pass 2 | 10.0 s, time limit, FEASIBLE | ~9–17 s, OPTIMAL |
| Plan (status, end-to-end) | FEASIBLE, ~40 s | OPTIMAL, ~14–20 s |

The plan itself is unchanged (136 tasks scheduled, 34 blocks, objective 124,517).

Since tasks are timed inside blocks and clubbing counts only same-section work (P10), the same dataset takes longer: pass 1 is proven optimal in about 10–25 s, and pass 2 runs to its 30 s limit without closing the proof of its objective tie-break (about 57% gap on pass 2), so the plan is reported `FEASIBLE` after about 40–50 s with 8 workers (about 60 s with 4). It still schedules 136 tasks in 34 blocks (136 h), 26 of them with two or more departments in the same 10 km section. With flexible block timing (P11, the default) the model is larger (slot and length variables per block): both passes run to their 30 s limits (pass-1 gap about 0.5%), and the plan is `FEASIBLE` after about 60 s with 173 tasks in 90.5 h; `tests/unit/test_flexible_block_timing.py::test_full_dataset_flexible_solves_within_time_limit` (marked `slow`) checks the status, the time limits and that every possession lies in a traffic gap. The build-time drop comes from indexing the feasible pairs by task and by block once, instead of rescanning them in every constraint loop, and from caching the per-block premium-train check in the candidate model.

### Planning Horizon and Rolling Re-plans

As in the Rolling Block Programme, a plan covers one horizon: `WEEKLY` = 7 days, `MONTHLY` = 30 days from the plan start (`plan_start`, default midnight of the day the earliest block starts; every plan reports `plan_start` and `horizon_end`).

- Only blocks lying **wholly** inside `[plan_start, horizon_end)` are used, by the optimiser, the baseline and planner moves (`OUTSIDE_HORIZON` otherwise). Blocks crossing the horizon end wait for a later plan.
- Only tasks that can start before the horizon ends (`earliest_start < horizon_end`) are planned; later tasks are not counted as unscheduled. Overdue tasks stay in.
- Metrics (task totals, track availability) are computed over the horizon's tasks and blocks. The demo fixture and the 200-task dataset both fit inside one week, so the weekly numbers above do not change.
- **Rolling re-plan:** `POST /api/plans/optimize` with `"rolling": true` takes the latest `APPROVED` plan (or `source_plan_id`) and keeps its start. Blocks starting in its first `freeze_days` days (default 2) are **frozen**: their tasks, task times and possession are copied unchanged, and frozen blocks it left empty stay empty. The rest of the horizon (`horizon` may differ from the approved plan's) is re-optimised with the current tasks, with the approved assignment as a solver hint. A task whose predecessor is frozen can only go in a block starting after that predecessor's block ends. The result is a new `DRAFT` version `<plan>-ROLL-NN` (`rolled_from_plan_id`, `frozen_until`, `frozen_block_ids`) that becomes the active plan; the approved plan stays approved and gets a `ROLLING_REPLAN` audit entry. Errors: `409` when no plan (or the given one) is approved, `404` for an unknown `source_plan_id`, `422` when `freeze_days` is longer than the horizon or `plan_start` differs from the approved plan's.
- In a rolling draft, moves and pins into or out of a frozen block are rejected (`FROZEN_BLOCK`, `TASK_FROZEN`), and re-optimising it keeps the frozen blocks as they are.
- Planning page: choose the horizon (Weekly / Monthly) and the mode (Full Plan / Rolling Re-plan with the number of frozen days).

### Planner Review & Approval

IBPS proposes a plan; the planner reviews, adjusts and approves it (Planning page, "Planner Review & Approval" panel).

- **Status:** every plan starts as `DRAFT`. Allowed changes: `DRAFT → REVIEWED | REJECTED`, `REVIEWED → APPROVED | REJECTED | DRAFT`, `REJECTED → DRAFT`. `APPROVED` is final and read-only. Anything else returns `409`. Approving records `approved_by` (the logged-in planner, see [Login and Roles](#login-and-roles)) and `approved_at`; each change can carry a `note` (`status_note`).
- **Pin / unpin / move** work only on `DRAFT` plans (`409` otherwise). A move is applied only if the target block passes the candidate-model checks (corridor, track section, department, duration, earliest start/deadline, crew per task, TRD power block, premium-train conflict) **and** the plan's own checks: free task slots, a time inside the block where the task's crew fits next to the tasks already there (the moved task is placed at the earliest such time), no incompatible task in the block, predecessors finished before the block starts and scheduled successors starting after it ends. Otherwise the API returns `422` with every failed check in `error.reasons`, e.g. `CORRIDOR_MISMATCH: ...`, `BLOCK_SLOTS_FULL: ...`, `CREW_CAPACITY_EXCEEDED: ...`. A pinned task must be unpinned before it can be moved. Pinning to another block moves the task there with the same checks. After a move or pin the plan's metrics are recomputed and a warning notes that the solver status and objective describe the original solve.
- **Flexible plans:** for a plan with `block_timing = "flexible"` the candidate check is the flexible one (a window with a premium train is fine if a traffic gap can hold the task), and a moved or pinned task is placed inside the block's chosen possession if its crew fits there; otherwise at the earliest fit in the traffic gap holding the possession (any gap if the block is unused), and the possession is widened on the 15-minute grid to cover it (at least 1 h). A block left empty by a move loses its possession.
- **Re-optimise:** `POST /api/plans/{id}/reoptimize` solves the plan's task set again with each pin as a hard constraint ($x_{i,j} = 1$, not the soft +250 bonus the what-if replanner uses) and the current assignment as a solver hint. The result is a new `DRAFT` version `<plan>-REOPT-NN` that keeps the pins and becomes the active plan. If the pins cannot all be kept, the API returns `422` with the reasons and stores nothing. Not allowed on `APPROVED` plans.
- **Audit log:** each plan keeps a list of actions (`PIN`, `UNPIN`, `MOVE`, `STATUS_CHANGE`, `REOPTIMIZE`, `CREATED_BY_REOPTIMIZE`, `ROLLING_REPLAN`, `CREATED_BY_ROLLING_REPLAN`) with `actor`, `timestamp`, `before`, `after` and `note`. The actor is the logged-in planner's display name (or username). A request's `actor` field is accepted for older clients but ignored, so nobody can approve in someone else's name.
- **Exports:** the schedule CSV lists each task's `Section`, the block window (`Block Window Start` / `Block Window End`) and the task's own `Task Start` / `Task End` inside it. It also adds `# Plan Status`, `# Approved By`, `# Approved At`, `# Status Note`, `# Pinned Tasks` header rows and a `Pinned By Planner` column; the plan JSON includes `status`, `approved_by`, `approved_at`, `status_note`, `pinned_assignments` and `audit_log`.
- Workflow state is saved to the database with the plans themselves (see [Persistence](#persistence-database)): it survives workspace eviction and API restarts, and is dropped together with the plans on reset, dataset switch or upload.

---

## Login and Roles

Only planners can approve plans, edit them and upload data. A visitor who has not logged in
can still try the planner in guest mode (public demo mode, the default).

| Who | Can do |
|---|---|
| Anonymous (public demo mode, the default) | Every `GET` endpoint: dashboard, tasks, blocks, plans, comparison, diagnostics, exports, audit logs |
| Guest (anonymous in public demo mode, with an `X-Workspace-Id`) | Also, in a guest workspace that is **not saved**: `/api/plans/baseline`, `/api/plans/optimize`, what-if / contingency (incl. their CSV exports), `/api/joint-plan/load` and `/api/ingest/reset-demo`. Guest optimisations always use the `fixed_windows` profile; guest solves are rate-limited and capped in solver time (below) |
| `VIEWER` | The same reads (and the only way to read when public demo mode is off) |
| `PLANNER` | Also every change: upload (`/api/ingest/csv`, `/api/ingest/upload-files`), reset (`/api/ingest/reset-demo`), dataset switch, `/api/plans/baseline`, `/api/plans/optimize` (incl. rolling), what-if / contingency (incl. their CSV exports), and the review actions pin / unpin / move / status (approve) / reoptimize |

- **Login:** `POST /api/auth/token` (OAuth2 password flow, form fields `username` and `password`) returns a JWT (HS256). Send it as `Authorization: Bearer <token>`. `GET /api/auth/me` returns the user; `GET /api/auth/config` returns `public_demo`, the user (if a token was sent), `guest_mode` and the guest limits. In Swagger UI (`/docs`) use the **Authorize** button.
- **Guest mode** (`backend/app/auth/guest.py`): an anonymous visitor who sends an `X-Workspace-Id` gets a guest workspace for that id. It is kept in memory only (dropped after 2 hours idle or on restart), is never written to the database, and is separate from the saved workspace a planner logging in with the same id uses. Guest solves (`/api/plans/optimize` and what-if / contingency, incl. their CSV exports) are limited per client IP (first `X-Forwarded-For` address) and, separately, per workspace: past the limit the API returns `429` with a `Retry-After` header and a message such as "Guest limit reached: 6 plan solves per 10 minutes. Please try again in N s, or log in as a planner." Each guest solve's CP-SAT time (both passes together) is capped. A client can forge `X-Forwarded-For`, so the per-IP limit stops casual over-use rather than a determined attacker; the per-workspace limit and the time cap still bound each solve. Baseline plans and resets are not counted. Download links send `guest=1` with `workspace_id` when there is no login, so a guest's link reads the guest workspace. A `VIEWER` login is read-only and does not get guest rights.
- **Errors:** a change without a login gets `401` (with `WWW-Authenticate: Bearer`), apart from the guest actions above in public demo mode; a `VIEWER` gets `403`. A bad or expired token gets `401` on every endpoint. A planner still needs a private workspace (`X-Workspace-Id`): the shared default workspace stays read-only (`403`) for everyone.
- **Users** are stored in the `users` table with bcrypt password hashes (cost 12). There is no sign-up: the demo planner is created (or updated, e.g. after a password change) at startup from `IBPS_DEMO_PLANNER_USERNAME` / `IBPS_DEMO_PLANNER_PASSWORD` (optional `IBPS_DEMO_PLANNER_NAME`, used as `approved_by`), and an optional read-only account from `IBPS_DEMO_VIEWER_USERNAME` / `IBPS_DEMO_VIEWER_PASSWORD`. No credentials are in the repository. The role is read from the database on every request, so changing a user's role takes effect at once.
- **Web app:** a **Log in** link in the sidebar opens `/login`; the token is kept in `localStorage` (`ibps.authToken`). A guest sees **Guest mode: changes are not saved** in the top bar and can use **Generate Plan** (Fixed Windows profile), the what-if re-plan and **Reset to Demo Fixture**. **Approve** stays disabled, with a tooltip saying a planner login is needed. Upload, pin, move and the other review actions are planner-only too. With public demo mode off, every page redirects to `/login` first.

| Env var | Default | Meaning |
|---|---|---|
| `IBPS_JWT_SECRET` | random per start | Token signing key, at least 32 characters. Unset = a new random key each start, so logins end on restart. `render.yaml` has Render generate one |
| `IBPS_JWT_EXPIRE_MINUTES` | 480 | Token lifetime (one 8-hour shift) |
| `IBPS_PUBLIC_DEMO` | `1` | `1` = anonymous visitors can read everything and use guest mode; `0` = reads need a `VIEWER` or `PLANNER` login, and there is no guest mode |
| `IBPS_GUEST_SOLVE_LIMIT` | 6 | Guest solves allowed per window, per client IP and per workspace |
| `IBPS_GUEST_SOLVE_WINDOW_SECONDS` | 600 | Length of that sliding window (10 minutes) |
| `IBPS_GUEST_SOLVE_TIME_LIMIT_SECONDS` | 20 | CP-SAT time of one guest solve, both passes together |
| `IBPS_DEMO_PLANNER_USERNAME` / `_PASSWORD` / `_NAME` | unset | Demo planner created at startup (both username and password needed) |
| `IBPS_DEMO_VIEWER_USERNAME` / `_PASSWORD` / `_NAME` | unset | Optional demo viewer |

```bash
TOKEN=$(curl -s -X POST https://ibps-api-1d5z.onrender.com/api/auth/token \
  -d "username=$PLANNER_USER" --data-urlencode "password=$PLANNER_PASSWORD" | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])")
```

---

## Persistence (Database)

Workspaces, their datasets (tasks, blocks, trains, goods), every plan version with its assignments, status, approver and pins, and each plan's audit log are stored in a database, so an approved plan and its audit log survive an API restart. The solver still runs in memory; the database is written after each change and read only when a workspace is not in memory (first request after a restart or after eviction), so a stored workspace is rebuilt without re-solving.

| Table | Contents |
|---|---|
| `workspaces` | One row per workspace id: active dataset type, plan counter, active and baseline plan ids, emergency task, latest cleaning report |
| `datasets` | The workspace's current tasks, blocks, trains and goods (JSON) |
| `plans` | Every plan version: `status`, `horizon`, `approved_by`, `approved_at`, the full plan as JSON (assignments, metrics, pins, block windows) and the task snapshot it was solved on |
| `plan_audit_log` | One row per planner action (`timestamp`, `actor`, `action`, `task_id`, `before`, `after`, `note`), in order |
| `users` | Login accounts: `username`, `display_name`, `role` (`PLANNER` or `VIEWER`), bcrypt `password_hash` |

JSON columns are `JSONB` on PostgreSQL and `JSON` on SQLite. The shared read-only default workspace (no `X-Workspace-Id`) is never stored.

**Times:** every datetime is timezone-aware Asia/Kolkata (IST). The API returns times with a `+05:30` offset (for example `2026-09-01T00:00:00+05:30`), and the web app shows them in IST whatever the browser's time zone. Uploaded CSV times without an offset are read as IST; times with an offset are converted. Timestamp columns store IST wall-clock time (`TIMESTAMP WITHOUT TIME ZONE`, so no migration was needed) and are read back as IST.

**Configuration** (environment variables, also read from `.env`):

| Env var | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | unset → SQLite file `ibps.db` at the repository root | SQLAlchemy URL. `postgres://…` and `postgresql://…` (as handed out by Render Postgres or Neon) are rewritten to the psycopg 3 driver; add `?sslmode=require` for Neon if it is not already in the URL |
| `IBPS_DB_AUTO_MIGRATE` | `1` | Apply pending Alembic migrations when the API starts. Set `0` to run them yourself |
| `IBPS_WORKSPACE_RETENTION_DAYS` | `30` | At startup, delete workspaces (and their plans and audit logs) not changed for this many days. `0` keeps them forever |

The API opens the database (and migrates it) on startup, so a wrong `DATABASE_URL` stops startup with an error instead of failing later requests. If a single write fails while running, the error is logged and the request still succeeds from memory.

**Migrations** (Alembic, in [`backend/migrations`](backend/migrations)): the API applies them itself on startup. To run them by hand, from `backend/`:

```bash
cd backend
../.venv/bin/alembic upgrade head        # create / upgrade the schema at DATABASE_URL
../.venv/bin/alembic current             # show the applied revision
../.venv/bin/alembic revision -m "..."   # new migration after changing app/db/models.py
```

**PostgreSQL locally:** [`docker-compose.yml`](docker-compose.yml) runs the API and PostgreSQL 16:

```bash
docker compose up --build    # API on http://localhost:8000, Postgres on localhost:5432 (ibps/ibps)
docker compose down          # stop; data stays in the ibps-pgdata volume (down -v deletes it)
```

To run the API outside Docker against that database: `DATABASE_URL=postgresql://ibps:ibps@localhost:5432/ibps`.

---

## API Reference

Full OpenAPI specification: [`/docs`](https://ibps-api-1d5z.onrender.com/docs)

### Workspaces (per-visitor state)

Each visitor works in their own workspace, so one visitor's upload, reset or dataset switch never changes what another visitor sees. Workspaces are kept in memory while in use and saved to the database (see [Persistence](#persistence-database)).

- The web app creates a random id on first load, keeps it in `localStorage` (`ibps.workspaceId`) and sends it as the `X-Workspace-Id` header on every API call. Download links that cannot set headers pass it as the `workspace_id` query parameter instead.
- Ids are 8–64 characters of letters, digits, `-` or `_`; anything else gets `400`. A new id starts from the demo fixture.
- The server keeps at most **50** workspaces in memory (least recently used is dropped first) and drops a workspace from memory after **2 hours** idle. A dropped workspace is reloaded from the database on its next request, with its dataset, plans, approvals and audit logs; so is every workspace after an API restart. Workspaces not changed for `IBPS_WORKSPACE_RETENTION_DAYS` (default 30) are deleted from the database at startup.
- Every endpoint that changes state also needs a `PLANNER` login, except the guest actions in public demo mode, which go to the visitor's unsaved guest workspace (see [Login and Roles](#login-and-roles)).
- Requests **without** the header read a shared **read-only** default workspace (the demo fixture). Every endpoint that changes state returns `403` there, even for a planner: `POST /api/ingest/csv`, `/api/ingest/upload-files`, `/api/ingest/reset-demo`, `/api/datasets/switch`, `/api/plans/baseline`, `/api/plans/optimize`, `/api/plans/what-if`, `/api/plans/contingency`, the two contingency CSV exports and the review actions `/api/plans/{id}/pin`, `/unpin`, `/move`, `/status` and `/reoptimize`.

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health` | System health check |
| `POST` | `/api/health/warm` | Start one tiny background CP-SAT solve to warm the solver (once per server process; open, like `/api/health`) |
| `POST` | `/api/auth/token` | Log in (form `username`, `password`); returns a bearer token |
| `GET` | `/api/auth/me` | The logged-in user (`401` without a valid token) |
| `GET` | `/api/auth/config` | `public_demo` flag, the logged-in user (if any), `guest_mode` and the guest solve limits |
| `GET` | `/api/dashboard` | Aggregated KPI dashboard |
| `GET` | `/api/tasks` | List all maintenance tasks |
| `GET` | `/api/blocks` | List all block windows, with the active plan's possession in each (`possession_start_time`, `possession_end_time`, `possession_hours`, `timing_chosen_by_solver`) and its `traffic_gaps` |
| `GET` | `/api/trains` | Timetabled train paths (optional `?corridor=`), for drawing blocks over train paths |
| `POST` | `/api/plans/baseline` | Generate the siloed greedy baseline plan (the one stored and exported) (`?horizon=WEEKLY` or `MONTHLY`, optional `plan_start`) |
| `POST` | `/api/plans/optimize` | Run CP-SAT optimizer (`objective_profile`: `balanced` (default), `high_safety`, `high_traffic_penalty`, `fixed_windows`, `pure_csp`; `horizon`: `WEEKLY` (default) or `MONTHLY`; optional `plan_start`); the plan includes `block_timing`, `block_windows`, `plan_start` and `horizon_end`. With `rolling: true` (optional `freeze_days`, default 2, and `source_plan_id`) it rolls the latest approved plan forward, see [Planning Horizon and Rolling Re-plans](#planning-horizon-and-rolling-re-plans) |
| `GET` | `/api/plans/comparison` | Optimized plan vs the strongest of three greedy baselines per KPI: each row's `baseline_value` is the best baseline value, `baseline_name` says which baseline, `baseline_values` lists all three; `baselines` summarises each; `possession_hours_saved` = fewest baseline block hours − optimized block hours. `baseline_plan_id` / `baseline_metrics` are the stored siloed baseline. For a plan with flexible block timing, every baseline is compared with trimmed possessions (`baseline_possessions: "trimmed"`: each block possessed only from its first task start to its last task end, 15-minute grid, at least 1 h, inside a traffic gap); for a fixed-window plan with whole windows (`"whole_window"`). The dashboard's baseline possession hours follow the same rule |
| `POST` | `/api/plans/what-if` | Emergency task replanning with diff. `task.department` must be `ENGINEERING`, `S&T` or `TRD` (enum names such as `S_AND_T` are also accepted, case-insensitive) and `task.severity` one of `CRITICAL`, `MAJOR`, `MINOR`, `ROUTINE`; anything else returns `422` |
| `POST` | `/api/plans/contingency` | Contingency scenario simulation (same payload and validation as `/api/plans/what-if`) |
| `GET` | `/api/joint-plan` | The Durg-Nagpur sections and windows and, once loaded in the workspace, the joint weekly plan: blocks with their jobs, jobs left out with the reason, and the totals if departments plan alone |
| `POST` | `/api/joint-plan/load` | Replace the workspace's data with the Durg-Nagpur week and plan it (planner, or a guest in their own workspace) |
| `GET` | `/api/plans/diagnostics` | Full solver diagnostic report |
| `GET` | `/api/plans/{id}/review` | One plan version with review status, approver, pins and audit log |
| `GET` | `/api/plans/{id}/audit` | Plan audit log (who, what, when, before/after) |
| `GET` | `/api/plans/{id}/tasks/{task_id}/feasible-blocks` | Every block with `feasible` and the reasons a move there would be rejected |
| `POST` | `/api/plans/{id}/pin` | Pin a task (`task_id`, optional `block_id`, `note`) |
| `POST` | `/api/plans/{id}/unpin` | Remove a pin (`task_id`) |
| `POST` | `/api/plans/{id}/move` | Move a task (`task_id`, `new_block_id`); `422` with reasons if infeasible |
| `POST` | `/api/plans/{id}/status` | Change status (`status`: `REVIEWED`, `APPROVED`, `REJECTED`, `DRAFT`) |
| `POST` | `/api/plans/{id}/reoptimize` | Re-solve with pins as hard constraints; returns a new `DRAFT` version |
| `POST` | `/api/ingest/csv` | Upload tasks/blocks/trains, and optionally crew pools and machines, via CSV (JSON body) |
| `POST` | `/api/ingest/upload-files` | Upload tasks/blocks/trains as multipart `.csv` files |
| `GET` | `/api/ingest/templates/{type}` | Download CSV input templates |
| `GET` | `/api/plans/export/csv` | Export schedule as CSV (includes plan status and approver) |
| `GET` | `/api/plans/export/json` | Export schedule as JSON (includes plan status, approver, pins and audit log) |
| `GET` | `/api/plans/{id}/export/rbp/csv` | Rolling Block Programme as CSV: one row per used block and track section with section, date, block time (possession taken, IST), duration, corridor, block ID, departments, tasks and approver (`Not approved (<status>)` until the plan is `APPROVED`) |
| `GET` | `/api/plans/{id}/export/rbp/pdf` | The same Rolling Block Programme as a landscape A4 PDF (built-in writer, no extra dependency) |

**CSV ingestion limits and responsiveness:**

- Each CSV (tasks, blocks, trains) may be at most **2 MB** and **5,000 data rows**. Larger input gets `413` with a message naming the file and the limit it broke. The Ingestion page checks the same limits before sending.
- The ingest routes run in FastAPI's threadpool (plain `def` routes), so the parse and CP-SAT solve never block the event loop: `/api/health` and other reads keep answering while an ingest runs (`tests/api/test_api_ingest_limits_and_responsiveness.py` checks health answers within 1 s during a full-dataset ingest). The Ingestion page shows a progress panel with elapsed time while the solve runs.

**Quick test** (with `$TOKEN` from a planner login, see [Login and Roles](#login-and-roles)):

```bash
curl -s -X POST \
  https://ibps-api-1d5z.onrender.com/api/plans/optimize \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -H "X-Workspace-Id: my-curl-workspace" \
  -d '{"horizon": "WEEKLY", "objective_profile": "balanced"}' | python3 -m json.tool
```

---

## AI Approach: Constraint Programming vs Machine Learning

### What Powers IBPS Today

IBPS uses **Google OR-Tools CP-SAT** — a form of combinatorial AI / Operations Research that does not require training data. It takes the mathematical rules of the problem (safety constraints, crew limits, train timetables, task deadlines, department dependencies) and finds a **provably globally optimal** solution across all of them simultaneously.

This is the correct tool for this problem class. Scheduling under hard constraints is a combinatorial optimization problem — not a prediction problem. ML models predict; they do not guarantee. CP-SAT guarantees that no safety constraint is violated, no block exceeds crew capacity, and no critical task is skipped — by mathematical proof.

### Why ML Is Not Used Yet

Supervised ML modules — demand forecasting, risk scoring, conflict prediction — require **real historical data**: maintenance logs, failure records, sensor readings, inspection histories. This data is held by Indian Railways and is not yet available to the project.

Claiming ML without real training data would be dishonest. So we didn't.

### ML Roadmap (Phase 2)

Once operational data becomes available, six ML modules are architected to feed directly into the existing CP-SAT pipeline as enhanced inputs:

| Module | Technique | Data Required |
|---|---|---|
| Task Priority Scorer | XGBoost Ranker | Maintenance logs + failure records |
| Maintenance Demand Forecaster | LSTM / Prophet | Historical task-submission time series |
| Train Conflict Classifier | Random Forest | Block × train incident history |
| Asset Health Scorer | Autoencoder + Regression | OMS sensor data, relay/catenary logs |
| Block Slot Recommender | Multi-output Regression | Historical block utilization records |
| Inspection Report Parser | Fine-tuned BERT (NER) | Scanned PDF inspection registers |

ML enhances the *quality of inputs*. CP-SAT guarantees the *correctness and constraint-safety of outputs*.

---

## Deployment

### Backend — Render (free web service)

The API runs as a Python 3.11 web service on Render, defined by the Blueprint in [`render.yaml`](render.yaml):

- **Build:** `pip install -r requirements.txt`
- **Start (from the repo root):** `uvicorn --app-dir backend app.main:app --host 0.0.0.0 --port $PORT`
- **Health check:** `/api/health`
- **Env:** `PYTHON_VERSION=3.11.9`; `IBPS_SOLVER_WORKERS=2` and `IBPS_POSSESSION_TIME_LIMIT_SECONDS=10` (free-tier CPU; one plan request is capped at about 40 s of solver time); `CORS_ORIGINS=https://ibps-railway-planner.vercel.app` (only the Vercel frontend may call the API from a browser; Vercel's `/api` proxy is server-side and unaffected); `IBPS_JWT_SECRET` generated by Render; `IBPS_PUBLIC_DEMO=1`. `DATABASE_URL`, `IBPS_DEMO_PLANNER_USERNAME` and `IBPS_DEMO_PLANNER_PASSWORD` are entered in the Render dashboard
- **Database:** set `DATABASE_URL` to a PostgreSQL connection string, e.g. a Render Postgres instance (its *Internal Database URL*) or a Neon free-tier database (its connection string, which includes `sslmode=require`). Migrations run on startup. Without `DATABASE_URL` the API falls back to a SQLite file on the instance's disk, which Render wipes on every deploy or restart.

To set it up: Render dashboard → **New → Blueprint** → select this repo → enter `DATABASE_URL`, `IBPS_DEMO_PLANNER_USERNAME` and `IBPS_DEMO_PLANNER_PASSWORD` → **Apply**. Render redeploys on every push to `main`.

Free instances sleep after about 15 minutes without traffic. The [`keep-alive`](.github/workflows/keep-alive.yml) GitHub Actions workflow pings `/api/health` every 10 minutes (and can be run manually), but GitHub can delay or skip scheduled runs. [docs/HOSTING.md](docs/HOSTING.md) explains how to add a free external uptime monitor (every 5 minutes), and the option of a paid Render instance for the judging window.

The [`Dockerfile`](Dockerfile) remains as a portable option for any container host (`docker build -t ibps-api . && docker run -p 8000:8000 -e DATABASE_URL=... ibps-api`); [`docker-compose.yml`](docker-compose.yml) runs it with PostgreSQL for local development. The image installs only prebuilt wheels (no compiler), runs as the unprivileged user `ibps` (uid 10001), and has a `HEALTHCHECK` that calls `GET /api/health` every 30 s (`docker inspect -f '{{.State.Health.Status}}' <container>` shows `healthy` once the API is up).

### Frontend — Vercel

The frontend deploys as a static SPA on Vercel's Edge CDN. [`frontend/vercel.json`](frontend/vercel.json) rewrites all `/api/*` requests to the Render backend, so the browser only ever talks to the Vercel origin.

```bash
cd frontend
vercel --prod
```

Leave `VITE_API_BASE_URL` **unset** in Vercel's environment variables: the app then calls `/api`, which the rewrite proxies to Render. Setting it would bypass the rewrite.

---

## Tech Stack

| Layer | Technology |
|---|---|
| **Optimization Engine** | Google OR-Tools CP-SAT 9.15 |
| **Backend Framework** | FastAPI 0.141 · Python 3.11 |
| **Data Validation** | Pydantic v2 |
| **Persistence** | SQLAlchemy 2 · Alembic · PostgreSQL (psycopg 3) / SQLite locally |
| **ASGI Server** | Uvicorn |
| **Frontend Framework** | React 19 · TypeScript |
| **Build Tool** | Vite 8 |
| **Styling** | Tailwind CSS v4 |
| **Charts** | Recharts |
| **Routing** | React Router v7 |
| **Testing** | pytest 9 · pytest-xdist · httpx (pinned in `requirements-dev.txt`) |
| **Backend Hosting** | Render (free web service) |
| **Frontend Hosting** | Vercel (Edge CDN) |

---

<div align="center">

Built for **Smart India Hackathon 2026** · Problem Statement SIH-26027  
*Integrated Block Planning System for Railway Maintenance Optimization*

</div>
