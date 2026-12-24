# Hosting the live demo

Goal: a judge who opens the live link, without logging in, can generate a plan on the demo
fixture within 60 seconds of opening it. All data in the demo is synthetic.

## How the live demo is hosted

- **Frontend:** Vercel serves the built single-page app and forwards `/api/*` to the API
  (`frontend/vercel.json`).
- **API:** a free Render web service (`render.yaml`). Free instances **sleep after about
  15 minutes without traffic**. The next visit wakes the server, which takes roughly 30 to 60 s:
  it starts Python, opens the database and solves the demo plans before `/api/health` answers.
- **What a visitor sees during a cold start:** the "Waking up the planning server" screen,
  with the elapsed time, retries `GET /api/health` until it answers
  (`frontend/src/components/ServerWarmup.tsx`). Once the server answers, the app opens and asks
  the server for one tiny background solve (`POST /api/health/warm`) to warm up the solver.
- **Guest mode:** with `IBPS_PUBLIC_DEMO=1` (the default), a visitor who has not logged in is a
  guest. Guests can generate plans, run what-if re-plans and reset to the demo fixture. Their
  changes are kept in memory only and are not saved. Approving plans and uploading data need a
  planner login. Guest solves are limited per IP address and per workspace: 6 solves per
  10 minutes by default (`IBPS_GUEST_SOLVE_LIMIT`, `IBPS_GUEST_SOLVE_WINDOW_SECONDS`). Each
  guest solve uses the Fixed Windows profile and is capped at 20 s of solver time by default
  (`IBPS_GUEST_SOLVE_TIME_LIMIT_SECONDS`). See "Login and Roles" in the README.

A cold start alone can use up most of the 60 s budget. The way to meet the goal reliably is
to stop the API from sleeping during the judging window.

## Keeping the API awake

### 1. Wake it by hand (GitHub Actions)

Run the **Wake Render API** workflow (`.github/workflows/keep-alive.yml`) from the repository's
Actions tab. It requests `/api/health` and retries for up to 8 minutes.

- It has no schedule. It used to run "every 10 minutes", but in December 2026 GitHub usually
  started it 3 to 8 hours apart, far past the 15 minutes after which the API sleeps.
- Waking takes over a minute, and sometimes the API cannot be woken for a while: Render answers
  `429`, or `502` with the header `x-render-routing: no-deploy`. On 24 December 2026 this lasted
  more than 10 minutes, then cleared without a redeploy. The cause is not known: check
  **Events** and **Logs** in the Render dashboard for those times, in case the app is failing
  to start.

### 2. Add an external uptime monitor (recommended, free)

Any free service that can make an HTTP request every 5 minutes will do, for example
[cron-job.org](https://cron-job.org). A team member sets this up with their own account.

1. Create a free account.
2. Add a new job (or **HTTP(S)** monitor):
   - **URL:** `https://ibps-api-1d5z.onrender.com/api/health`
   - **Method:** `GET` (the endpoint answers `405` to `HEAD`, which some monitors use)
   - **Interval:** every **5 minutes**
   - **Timeout:** the longest the service allows (30 s on cron-job.org). The first ping may time
     out while the API wakes; later ones answer in under a second.
   - **Expected result:** status `200`. If the service can check the response body, look for
     the keyword `"status":"ok"`.
3. Optional: turn on email alerts, so the team hears if the API is down before a judge does.
4. Check it works: after an hour, the monitor's history should show regular successful
   checks, and the Render dashboard's **Events** / **Logs** should show no new cold starts.

Pinging `/api/health` is cheap: it does not touch the database or run the solver. Render's
free plan allows 750 instance hours a month per workspace, and one API that never sleeps uses up
to 744. That fits only if no other free Render service runs in the same workspace; otherwise
Render suspends them all until the next month.

### 3. Option for the judging window: a paid Render instance

Paid Render instances do not sleep, and they have more CPU than the free tier, so solves are
faster too. For the judging window only:

1. Render dashboard → the `ibps-api` service → **Settings** → **Instance Type**.
2. Pick the smallest paid instance type, and check its current price on Render's pricing page
   first.
3. Save. Render redeploys the service on the new instance type.
4. With more CPU you can raise `IBPS_SOLVER_WORKERS` (currently `2`, set in `render.yaml` for
   the free tier). Leave the guest limits as they are.
5. After judging, switch the instance type back to **Free** the same way.

This needs a payment method on the Render account; decide as a team before doing it.

## Checking the 60-second path before judging

1. Open the live link in a private browser window (no login, no saved workspace).
2. If the warm-up screen appears, note its elapsed time when the app opens.
3. The top bar shows **Guest mode: changes are not saved**.
4. Sidebar: **Schedule Planning** → **Generate Plan**. The plan appears with the Fixed Windows
   profile. **Approve** stays disabled, with a tooltip saying a planner login is needed.
5. Sidebar: **Plan Comparison**. The IBPS column shows the benchmark's demo-fixture row
   (`results/benchmark.md`, "Illustrative scenario: demo fixture").

`tests/e2e/specs/guest-demo.spec.ts` runs the same path against a local server and checks that
it finishes within 60 s and shows the benchmark row's KPIs. A local run does not include a
Render cold start.
