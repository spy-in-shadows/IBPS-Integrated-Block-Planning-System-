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
| Cross-department clubbed blocks (blocks; higher is better) | 2.7 | 5.9 | +3.2 blocks | 97 / 2 / 1 |
| Block-hours (track possession) (h; lower is better) | 63.1 | 64.5 | +1.4 h | 3 / 64 / 33 |
| Track availability (%; higher is better) | 82.75 | 82.38 | -0.37 pts | 3 / 64 / 33 |
| Deferred maintenance risk (%; lower is better) | 1.8 | 0.9 | -0.9 pts | 86 / 5 / 9 |
| Block time utilisation (%; higher is better) | 32.5 | 33.0 | +0.4 pts | 68 / 3 / 29 |
| Priority score fulfilled (%; higher is better) | 96.3 | 98.1 | +1.8 pts | 88 / 5 / 7 |
| Solve time (s; lower is better) | 0.003 | 3.468 | +3.465 s | n/a (timing) |

These are IBPS at the default **0% work slack**: it gives up no work to save track time. From the table "Trade-off:
work slack against track time": at 3% work slack IBPS frees 9.1 h of possession on average (55.4 h) for 3.4 pts of
priority score (94.7%); at 5% it frees 12.1 h (52.4 h) for 5.6 pts (92.5%).

Demo fixture (the data the app loads, "Illustrative scenario: demo fixture" in `results/benchmark.md`): 21 tasks,
7 block windows, 4 critical tasks. IBPS schedules 19 tasks in 6 blocks; 18.0 h of possession against 16.0 h for the
strongest baseline; 68.70% track availability against 72.17%; deferred maintenance risk 0.8% against 3.1%; 4
cross-department clubbed blocks against 5; block time utilisation 53.2% against 52.5%; priority score fulfilled 95.9%
against 92.9%; solve time 0.956 s on the benchmark machine.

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

- Priority score fulfilled rises from **96.3% to 98.1%** (**+1.8 pts**), better in **88** of 100.
- Deferred maintenance risk falls from **1.8% to 0.9%** (**-0.9 pts**), better in **86** of 100.
- Cross-department clubbed blocks rise from **2.7 to 5.9** (**+3.2**), better in **97**, equal in **2**.
- Critical tasks: **9.1** for both. IBPS completes as many critical tasks as the best baseline in every scenario
  (**0 / 100 / 0**: never better, never worse).

Say the trade-off out loud. Judges trust it more:

> "At the default setting IBPS gives up no work, so it does more work in about the same track time: **64.5 h**
> against **63.1 h** for the best baseline (**+1.4 h**), equal in **64** scenarios and worse in **33**. If the
> planner allows **3%** work slack, IBPS frees **9.1 h** of possession per scenario (**55.4 h**) for **3.4 pts** of
> priority score. The planner chooses the setting. And it takes seconds, not milliseconds: **3.468 s** on average
> against **0.003 s** for a greedy pass. That is still interactive."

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

- **19 tasks** scheduled in **6 blocks**, solver status **OPTIMAL**.
- All **4 critical tasks** done.
- Priority score fulfilled **95.9%** against **92.9%** for the best baseline; deferred maintenance risk **0.8%**
  against **3.1%**.

Be honest about the fixture:

> "On this small fixture IBPS keeps two more tasks than the siloed plan, so it needs one more block: **18.0 h** of
> possession against **16.0 h**, and **4** clubbed blocks against **5**. The track-time gains show across the 100
> larger scenarios when the planner allows some work slack, not on one small example."

The solve time on screen is measured live; the benchmark machine needed **0.956 s** for this fixture.

### [3:20–4:20] Review, approve and export

1. Scroll to **Planner Review & Approval**. A planner can pin or move a task; a move into a block that breaks a rule
   is rejected with the reasons.
2. Click **Mark Reviewed**, then **Approve**. The plan becomes read-only; the audit log records who approved it and when.
3. On the **IBPS Optimized Plan** card, click **Rolling Block Programme (PDF)**: one row per block and section with
   date, block time, departments, tasks and the approver's name. **Rolling Block Programme (CSV)** and
   **Download Schedule (CSV)** give the same data for spreadsheets.

> "IBPS recommends; the planner decides. The approved programme carries the approver's name."

### [4:20–5:00] Close

> "Three departments, one plan. Across 100 scenarios: **1.8 pts** more priority score and half the deferred
> maintenance risk of the best greedy planner, as many critical tasks done, and a planner who can trade a little
> work for **9.1 h** less track time. A planner signs off every plan."

Questions to expect:

- *Is this real railway data?* No: synthetic data and a hand-built fixture. Adapters for real feeds are future work.
- *Why doesn't track time go down by default?* At 0% work slack IBPS keeps every piece of work it can and only then
  saves possession time. With **3%** slack it frees **9.1 h** per scenario; with **5%**, **12.1 h**.
- *Doesn't track availability go up just by skipping work?* That is why deferred maintenance risk sits beside it:
  the priority-weighted days of risk left by unscheduled tasks. IBPS leaves **0.9%** against **1.8%** for the best
  baseline (better in **86** of 100); on the demo fixture it leaves **0.8%** against **3.1%**.
- *How fast is it?* **3.468 s** mean per scenario on the benchmark machine; **0.956 s** for the demo fixture.

## If something goes wrong

- **Cold-start screen stays up**: it keeps retrying by itself. After a couple of minutes it says the server may be
  redeploying. Keep talking through slide 4 while it wakes up.
- **"Log in as a planner"**: you are not logged in, or your login expired. Log in again from the sidebar.
- **Approve is missing**: the plan is still a draft. Click **Mark Reviewed** first.
