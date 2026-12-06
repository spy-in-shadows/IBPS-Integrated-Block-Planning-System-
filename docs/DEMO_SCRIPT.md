# IBPS live demo script (5-minute walkthrough)

Every number in this script comes from [`results/benchmark.md`](../results/benchmark.md), the output of
`python -m app.benchmark --scenarios 100 --seed 42`. A test (`tests/unit/test_demo_script_numbers.py`) fails if a
number appears here that is not in that file, or if a row of the table below stops matching it. Timestamps in square
brackets are stage directions, not results.

If the benchmark is re-run and its numbers change, update this script and [`docs/DECK_SLIDE_4.md`](DECK_SLIDE_4.md)
in the same commit.

All data is synthetic, with one exception: the demo fixture's KYN-PUN trains are the real Kalyan-Karjat timetable,
built by hand from public train timings (`data/sections/KYN-KJT.json`; source and approximations in the README). The
fixture's tasks and blocks and every generated scenario are synthetic. No live railway system is connected.

## Before you start

- Open the live site a minute or two early. The API runs on a free hosting plan that sleeps when nobody uses it.
  The first visit shows a **"Waking up the planning server"** screen that explains this and keeps checking
  `/api/health`; the app opens by itself when the server answers. Do not reload.
- Log in with the planner account (sidebar, **Log in**). Without a login you are a guest (**Guest mode: changes are
  not saved** in the top bar): a guest can generate plans and run what-if re-plans, but cannot approve. The walkthrough
  approves a plan, so it needs the planner login. A judge trying the live link alone does not; see
  [HOSTING.md](HOSTING.md).
- Sidebar: **Data Ingestion & Audit**, then **Reset to Demo Fixture**. Loading the demo fixture also generates its
  plan with **Fixed Windows (benchmark settings)**, so nothing else has to be chosen: the screens now show the
  benchmark's demo-fixture row.
- Sidebar: **Plan Comparison**. Check the **Full KPI comparison** table against the list below (the page may round
  differently). If a number differs, click **Reset to Demo Fixture** again.

| On screen | Strongest baseline | IBPS |
|---|---:|---:|
| Critical Safety Defects Cleared | 6 | 7 |
| Cross-Department Coordinated Blocks | 2 | 3 |
| Total Track Possession Hours Used | 37.0 | 13.2 |
| Track Availability | 88.85% | 95.52% |
| Deferred Maintenance Risk | 1.7% | 28.5% |
| Average Block Time Utilization | 24.9% | 40.0% |
| Priority Score Fulfilled | 95.7% | 69.9% |

- Have this script and slide 4 ([`docs/DECK_SLIDE_4.md`](DECK_SLIDE_4.md)) open.
- On a phone, the navigation is the scrolling strip at the top of the page.

## The numbers you will quote

From the table "IBPS vs the strongest baseline" in `results/benchmark.md`: 100 seeded synthetic scenarios, each with
60 maintenance tasks on 6 corridors (36 block windows over 3 days), master seed 42. Each KPI is compared with the
**best of three** greedy baselines on that KPI (siloed departments, global priority-first, department round-robin).

| KPI | Strongest baseline mean | IBPS mean | Change: mean | IBPS better / equal / worse |
|---|---:|---:|---:|---:|
| Critical tasks done (tasks; higher is better) | 9.1 | 9.1 | 0.0 tasks | 0 / 100 / 0 |
| Cross-department clubbed blocks (blocks; higher is better) | 2.7 | 6.0 | +3.3 blocks | 97 / 3 / 0 |
| Block-hours (track possession) (h; lower is better) | 63.0 | 64.3 | +1.2 h | 11 / 54 / 35 |
| Track availability (%; higher is better) | 82.78 | 82.44 | -0.34 pts | 11 / 54 / 35 |
| Deferred maintenance risk (%; lower is better) | 2.8 | 1.5 | -1.3 pts | 91 / 3 / 6 |
| Block time utilisation (%; higher is better) | 31.9 | 32.7 | +0.9 pts | 75 / 2 / 23 |
| Priority score fulfilled (%; higher is better) | 95.6 | 97.6 | +2.1 pts | 94 / 3 / 3 |
| Solve time (s; lower is better) | 0.003 | 2.988 | +2.985 s | n/a (timing) |

These are IBPS at the default **0% work slack**: it gives up no work to save track time. From the table "Trade-off:
work slack against track time": at 3% work slack IBPS frees 9.3 h of possession on average (55.0 h) for 3.5 pts of
priority score (94.1%); at 5% it frees 12.0 h (52.2 h) for 5.5 pts (92.1%).

Demo fixture (the data the app loads, "Illustrative scenario: demo fixture" in `results/benchmark.md`): one week on
two corridors, 29 tasks, 38 block windows, 7 critical tasks. Blocks are per line: every night an UP-line and a DN-line
block on each corridor, and on KYN-PUN also a full traffic block on both lines, which its power blocks need. KYN-PUN
carries the real Kalyan-Karjat timetable, and its trains run inside every KYN-PUN night block on both lines. The siloed
baseline schedules 28 tasks in 15 blocks; IBPS schedules 19 tasks in 7 blocks. Train conflicts (a train running
through a used possession on its line): 96, 90 and 96 for the three baselines, 12 for IBPS. Against the strongest
baseline on each KPI: 7 critical tasks done against 6; 3 cross-department clubbed blocks against 2; 13.2 h of
possession against 37.0 h (-23.8 h); track availability 95.52% against 88.85%; block time utilisation 40.0% against
24.9%; but priority score fulfilled 69.9% against 95.7% and deferred maintenance risk 28.5% against 1.7%; solve time
2.720 s on the benchmark machine.

Say it plainly: on this week IBPS does **less** work than the greedy planners. Every possession on KYN-PUN now runs
through real trains, so at the benchmark settings IBPS leaves the low-value KYN-PUN work for a later week instead of
blocking those trains; the greedy planners book it anyway. With flexible timing (the app's default profile, section
"Flexible timing (trimmed baselines)") IBPS fits more of it between the trains: 25 tasks in 9 blocks, 11.50 h of
possession, priority score fulfilled 92.0%, and 9 train conflicts against 57 to 62 for the trimmed baselines.

The examples you will point at (`tests/api/test_api_demo_path.py` checks them on the demo path):

- **The critical task greedy planning misses: `TASK-SNT-009`**, a burnt point-machine motor at `CSTM-KYN KM 41/2`
  on the UP line. The spare arrives on the fourth day and the temporary clamp is cleared only until the end of that
  day, so the only possible block is that night's UP-line block, `BLK-CK-NIGHT-04-UP`. The rail renewal
  `TASK-ENG-010` on the same section and line is ready the same night and comes first in every greedy queue; the two
  together need more crew and time than one night possession has. All three baselines give `BLK-CK-NIGHT-04-UP` to
  the rail renewal and leave `TASK-SNT-009` unscheduled. IBPS does `TASK-SNT-009` that night, together with the
  Engineering job `TASK-ENG-012` on the same section, and moves the rail renewal to a later night, before its
  deadline (which night can differ between runs; the test checks that it starts after `BLK-CK-NIGHT-04-UP` and ends
  before the deadline).
- **Clubbing on one line:** the Engineering (`TASK-ENG-007`), S&T (`TASK-SNT-005`) and TRD (`TASK-TRD-006`) work at
  `CSTM-KYN KM 30-40`, all on the DN line, shares one DN-line possession (which night is a solver tie-break). Work on
  the UP and DN lines of one section would not count as clubbed: they cannot share a possession.
- **Traffic-aware: what IBPS leaves out.** The S&T job `TASK-SNT-001` and the TRD power block `TASK-TRD-001` at
  `KYN-PUN KM 100-110` need the full traffic block on both lines (the OHE there is common to both lines), and every
  such night has trains on both lines. The greedy planners book them into two different full traffic blocks; the
  fixed-window IBPS plan leaves both unscheduled rather than stop those trains.

## Walkthrough

### [0:00–1:30] Open on the Plan Comparison page

The app is already on **Plan Comparison** with the demo fixture loaded (see *Before you start*).

> "Engineering, S&T and TRD each ask for their own maintenance blocks, and every block takes the track away from
> trains. This is one week of block requests on two corridors, synthetic but built like a real weekly programme.
> On the left is the best greedy planner on each measure; on the right, IBPS planning all three departments
> together."

Read from the **Full KPI comparison** table:

- **7** critical tasks done against **6**.
- **13.2 h** of track possession against **37.0 h**, so track availability **95.52%** against **88.85%**.
- And the cost: priority score fulfilled **69.9%** against **95.7%**, deferred maintenance risk **28.5%** against
  **1.7%**.

> "On this week IBPS clears every critical defect and takes far less track, but it does less work than the greedy
> planners. That is the traffic: these are real Kalyan-Karjat trains, and they run through every night block on that
> section. The greedy planners book 90 or more train conflicts to get their work in; IBPS books 12 and leaves the
> low-value work for a later week. The planner can choose otherwise."

Point at the data badge: this is a prototype on synthetic planning data with a real timetable on one section, and a
planner always approves the plan.

### [1:30–2:30] Three places where planning together shows

1. Sidebar: **Block Timetable**. The **Line** column shows UP, DN or UP+DN (a full traffic block) for every block.
   Click **`BLK-CK-NIGHT-04-UP`**: the critical point machine and Engineering work on the same section, UP line.

   > "This point machine can only be done on one night. A greedy planner fills that night with the rail renewal
   > that comes first in its queue, and the critical task is left out. IBPS sees the whole week, so it does the
   > point machine that night and moves the rail renewal to a later night, before its deadline."

2. Sidebar: **Schedule Planning**. In **Planner Review & Approval** (with its **Line** column), find **`TASK-ENG-007`**,
   **`TASK-SNT-005`** and **`TASK-TRD-006`** in one DN-line block, and **`TASK-SNT-001`** and **`TASK-TRD-001`** under
   unscheduled. The **Siloed Departments Baseline Plan** card above shows the siloed plan's one unscheduled task:
   `TASK-SNT-009`.

   > "Three departments, one possession, on one line. And the KYN-PUN power block that needs both lines through real
   > trains: IBPS leaves it for a later week; the greedy plans stop the trains."

### [2:30–3:20] The headline result (slide 4)

> "One week is one example, so we did not stop there. On 100 seeded scenarios we ran three greedy
> baselines and took the best of the three on every KPI separately."

- Priority score fulfilled rises from **95.6% to 97.6%** (**+2.1 pts**), better in **94** of 100.
- Deferred maintenance risk falls from **2.8% to 1.5%** (**-1.3 pts**), better in **91** of 100.
- Cross-department clubbed blocks rise from **2.7 to 6.0** (**+3.3**), better in **97**, equal in **3**.
- Critical tasks: **9.1** for both. IBPS completes as many critical tasks as the best baseline in every scenario
  (**0 / 100 / 0**: never better, never worse).

Say the trade-off out loud. Judges trust it more:

> "At the default setting IBPS gives up no work, so it does more work in about the same track time: **64.3 h**
> against **63.0 h** for the best baseline (**+1.2 h**), equal in **54** scenarios and worse in **35**. If the
> planner allows **3%** work slack, IBPS frees **9.3 h** of possession per scenario (**55.0 h**) for **3.5 pts** of
> priority score. The planner chooses the setting. And it takes seconds, not milliseconds: **2.988 s** on average
> against **0.003 s** for a greedy pass. That is still interactive."

### [3:20–4:20] Review, approve and export

1. Still on **Schedule Planning**, in **Planner Review & Approval**: a planner can pin or move a task; a move into
   a block that breaks a rule is rejected with the reasons. The profile selector already says **Fixed Windows
   (benchmark settings)**; clicking **Generate Plan** gives the same numbers.
2. Click **Mark Reviewed**, then **Approve**. The plan becomes read-only; the audit log records who approved it and when.
3. On the **IBPS Optimized Plan** card, click **Rolling Block Programme (PDF)**: one row per block and section with
   date, block time, departments, tasks and the approver's name. **Rolling Block Programme (CSV)** and
   **Download Schedule (CSV)** give the same data for spreadsheets.

> "IBPS recommends; the planner decides. The approved programme carries the approver's name."

### [4:20–5:00] Close

> "Three departments, one plan, on the right line. On this week: the critical point machine done, and track and
> trains spared where the greedy planners stop real trains for low-value work. Across 100 scenarios: **2.1 pts** more priority score and about half the deferred maintenance risk
> of the best greedy planner, as many critical tasks done, and a planner who can trade a little work for **9.3 h**
> less track time. A planner signs off every plan."

Questions to expect:

- *Is this real railway data?* The planning data is synthetic. The demo fixture's KYN-PUN trains are the real
  Kalyan-Karjat timetable, built by hand from public train timings; the README lists the source, the date read and
  the approximations. Adapters for real feeds are future work.
- *Was the fixture built for IBPS to win?* It was built to contain situations every division sees: work from
  several departments on the same section in one week, a defect that can only be fixed on one night, and since the
  real timetable was added, night blocks that real trains run through. The weights and solver settings are the ones
  the 100-scenario benchmark uses. On this week IBPS does less work than the greedy planners (priority score
  fulfilled **69.9%** against **95.7%**), and the script says so.
- *Is the fixture typical?* Against 100 capacity-tight scenarios (one week, more work than the windows hold; "Capacity-tight scenarios" in `results/benchmark.md`) it is not: its block-hours change sits at the **100.0** percentile (it flatters IBPS), and its priority and deferred-risk changes at the **0.0** percentile (it is IBPS's worst case: the typical tight scenario shows IBPS ahead on both). In those scenarios the change against the best baseline is **+5.5 pts** of priority score (better in **99** of 100), deferred risk **-5.0 pts** (better in **98**) and block-hours **-1.6 h** (better in **71**), but the solver stops at its fixed budget in most of them (FEASIBLE, gap up to **15.4%**), not at a proven optimum.
- *Why doesn't track time go down by default across the 100 scenarios?* At 0% work slack IBPS keeps every piece of
  work it can and only then saves possession time. With **3%** slack it frees **9.3 h** per scenario; with **5%**,
  **12.0 h**.
- *Doesn't track availability go up just by skipping work?* That is why deferred maintenance risk sits beside it:
  the priority-weighted days of risk left by unscheduled tasks. IBPS leaves **1.5%** against **2.8%** for the best
  baseline (better in **91** of 100). On the demo fixture it is the other way round: IBPS leaves **28.5%** against
  **1.7%**, because it leaves KYN-PUN work out rather than stop the trains.
- *How fast is it?* **2.988 s** mean per scenario on the benchmark machine; **2.720 s** for the demo fixture.

## If something goes wrong

- **Cold-start screen stays up**: it keeps retrying by itself. After a couple of minutes it says the server may be
  redeploying. Keep talking through slide 4 while it wakes up.
- **Comparison numbers differ from the list above**: the plan in this browser's workspace was changed. Click
  **Data Ingestion & Audit**, then **Reset to Demo Fixture**, and open **Plan Comparison** again.
- **"Log in as a planner"** or **Guest mode** in the top bar: you are not logged in, or your login expired. Log in
  again from the sidebar.
- **"Guest limit reached"**: guests can only run a few solves in a row. Log in as the planner, or wait the time the
  message gives.
- **Approve is missing**: the plan is still a draft. Click **Mark Reviewed** first.
