# IBPS live demo script (5-minute walkthrough)

Every number in this script comes from [`results/benchmark.md`](../results/benchmark.md), the output of
`python -m app.benchmark --scenarios 100 --seed 42`. A test (`tests/unit/test_demo_script_numbers.py`) fails if a
number appears here that is not in that file, or if a row of the table below stops matching it. Timestamps in square
brackets are stage directions, not results.

If the benchmark is re-run and its numbers change, update this script and [`docs/DECK_SLIDE_4.md`](DECK_SLIDE_4.md)
in the same commit.

## Before you start

- Open the live site a minute or two early. The API runs on a free hosting plan that sleeps when nobody uses it.
  The first visit shows a **"Waking up the planning server"** screen that explains this and keeps checking
  `/api/health`; the app opens by itself when the server answers. Do not reload.
- Log in with the planner account (sidebar, **Log in**). Anonymous visitors can look but not change anything.
- Have this script and slide 4 ([`docs/DECK_SLIDE_4.md`](DECK_SLIDE_4.md)) open.
- On a phone, the navigation is the scrolling strip at the top of the page.

## The numbers you will quote

From the table "IBPS vs the strongest baseline" in `results/benchmark.md`: 100 seeded synthetic scenarios, each with
60 maintenance tasks on 6 corridors (36 block windows over 3 days), master seed 42. Each KPI is compared with the
**best of three** greedy baselines on that KPI (siloed departments, global priority-first, department round-robin).

| KPI | Strongest baseline mean | IBPS mean | Change: mean | IBPS better / equal / worse |
|---|---:|---:|---:|---:|
| Critical tasks done (tasks; higher is better) | 9.1 | 9.1 | 0.0 tasks | 0 / 100 / 0 |
| Cross-department clubbed blocks (blocks; higher is better) | 2.7 | 5.8 | +3.1 blocks | 97 / 3 / 0 |
| Block-hours (track possession) (h; lower is better) | 63.1 | 55.4 | -7.7 h | 100 / 0 / 0 |
| Track availability (%; higher is better) | 82.75 | 84.86 | +2.11 pts | 100 / 0 / 0 |
| Deferred maintenance risk (%; lower is better) | 1.8 | 2.4 | +0.6 pts | 20 / 0 / 80 |
| Block time utilisation (%; higher is better) | 32.5 | 35.7 | +3.2 pts | 99 / 0 / 1 |
| Priority score fulfilled (%; higher is better) | 96.3 | 94.7 | -1.6 pts | 19 / 0 / 81 |
| Solve time (s; lower is better) | 0.003 | 3.910 | +3.907 s | n/a (timing) |

Demo fixture (the data the app loads, "Illustrative scenario: demo fixture" in `results/benchmark.md`): 21 tasks,
7 block windows, 4 critical tasks. IBPS schedules 17 tasks in 5 blocks; 16.0 h of possession; 72.17% track
availability; deferred maintenance risk 2.4% against 3.1% for the strongest baseline; 5 cross-department clubbed
blocks; block time utilisation 51.1% against 52.5% for the strongest baseline; priority score fulfilled 90.8% against
92.9%; solve time 0.794 s on the benchmark machine.

## Walkthrough

### [0:00–0:40] The problem

> "Engineering, S&T and TRD each ask for their own maintenance blocks. Every block takes the track away from trains.
> IBPS plans all three departments together, so one possession serves several departments and the railway gives up
> less track time."

Show the **Overview** page. Point at the synthetic-data badge: this is a prototype on synthetic data, and a planner
always approves the final plan.

### [0:40–1:40] The headline result (slide 4)

> "We did not test against a weak opponent. On 100 seeded scenarios we ran three greedy baselines and took the best
> of the three on every KPI separately."

- Track possession drops from **63.1 h to 55.4 h** on average (**-7.7 h**), and IBPS is better in **all 100** scenarios.
- Track availability rises from **82.75% to 84.86%** (**+2.11 pts**), better in **100 of 100**.
- Cross-department clubbed blocks rise from **2.7 to 5.8** (**+3.1**), better in **97**, equal in **3**, never worse.
- Block time utilisation rises from **32.5% to 35.7%** (**+3.2 pts**), better in **99 of 100**.
- Critical tasks: **9.1** for both. IBPS completes as many critical tasks as the best baseline in every scenario
  (**0 / 100 / 0**: never better, never worse).

Say the trade-off out loud. Judges trust it more:

> "The price is priority score: **94.7%** against **96.3%** for the best baseline (**-1.6 pts**), worse in **81** of
> the 100 scenarios, because IBPS gives up some low-priority work to free whole blocks. The work it leaves undone
> shows up as deferred maintenance risk: **2.4%** against **1.8%** (**+0.6 pts**), worse in **80** of the 100. And it
> takes seconds, not milliseconds: **3.910 s** on average against **0.003 s** for a greedy pass. That is still
> interactive."

### [1:40–2:20] Load the demo data

1. Sidebar: **Data Ingestion & Audit**, then **Reset to Demo Fixture**.
2. The message confirms the hand-built fixture is loaded: **21 tasks** on Central Railway corridors. It also has
   **7 block windows** and **4 critical tasks** (see the Maintenance Workbank and Block Timetable pages).

> "Real inputs come from TMS, SMMS and the timetable through adapters; here we load a hand-built fixture."

### [2:20–3:20] Optimise

1. Sidebar: **Schedule Planning**.
2. Objective Profile: **Fixed Windows (benchmark settings)**. This is the setting the benchmark uses, so the screen
   shows the same numbers as `results/benchmark.md`.
3. Click **Generate Plan**. It runs the siloed baseline and the CP-SAT optimiser.

Read from the **IBPS Optimized Plan** card:

- **17 tasks** scheduled in **5 blocks**, solver status **OPTIMAL**.
- All **4 critical tasks** done.
- **5 cross-department clubbed blocks**: one possession, several departments.
- **16.0 h** of possession and **72.17%** track availability (shown rounded to one decimal).

Be honest about the fixture:

> "On this small fixture the best greedy plan already reaches 16.0 h and 5 clubbed blocks, so IBPS ties on those.
> It gives up a little utilisation, 51.1% against 52.5%, and priority score, 90.8% against 92.9%. The gains show
> across the 100 larger scenarios, not on one small example."

The solve time on screen is measured live; the benchmark machine needed **0.794 s** for this fixture.

### [3:20–4:20] Review, approve and export

1. Scroll to **Planner Review & Approval**. A planner can pin or move a task; a move into a block that breaks a rule
   is rejected with the reasons.
2. Click **Mark Reviewed**, then **Approve**. The plan becomes read-only; the audit log records who approved it and when.
3. On the **IBPS Optimized Plan** card, click **Rolling Block Programme (PDF)**: one row per block and section with
   date, block time, departments, tasks and the approver's name. **Rolling Block Programme (CSV)** and
   **Download Schedule (CSV)** give the same data for spreadsheets.

> "IBPS recommends; the planner decides. The approved programme carries the approver's name."

### [4:20–5:00] Close

> "Three departments, one plan. Across 100 scenarios: **7.7 fewer possession hours** on average, **better in every
> one**, as many critical tasks done as the best baseline, and a planner signs off every plan."

Questions to expect:

- *Is this real railway data?* No: synthetic data and a hand-built fixture. Adapters for real feeds are future work.
- *Why does priority score go down?* IBPS frees whole blocks and so drops some low-priority tasks; on average
  **-1.6 pts** against the best baseline. The weights can favour priority instead.
- *Doesn't track availability go up just by skipping work?* That is why deferred maintenance risk sits beside it:
  the priority-weighted days of risk left by unscheduled tasks. IBPS leaves **2.4%** against **1.8%** for the best
  baseline (worse in **80** of 100); on the demo fixture it leaves **2.4%** against **3.1%**.
- *How fast is it?* **3.910 s** mean per scenario on the benchmark machine; **0.794 s** for the demo fixture.

## If something goes wrong

- **Cold-start screen stays up**: it keeps retrying by itself. After a couple of minutes it says the server may be
  redeploying. Keep talking through slide 4 while it wakes up.
- **"Log in as a planner"**: you are not logged in, or your login expired. Log in again from the sidebar.
- **Approve is missing**: the plan is still a draft. Click **Mark Reviewed** first.
