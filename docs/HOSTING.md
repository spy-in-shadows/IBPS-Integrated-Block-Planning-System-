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

### 1. GitHub Actions keep-alive (already set up, not enough on its own)

`.github/workflows/keep-alive.yml` pings `https://ibps-api-1d5z.onrender.com/api/health`
every 10 minutes. Do not rely on it alone:

- Waking the API takes over a minute, and sometimes Render refuses to wake it at all for a
  while: it answers `429`, or `502` with the header `x-render-routing: no-deploy`. On
  24 December 2026 this lasted more than 10 minutes, then cleared without a redeploy. Each
  run retries for up to 8 minutes, so a longer refusal still shows as a failed run. The cause
  is not known: check **Events** and **Logs** in the Render dashboard for those times, in case
  the app is failing to start.
- GitHub runs scheduled workflows on a best-effort basis. Runs can start late or be skipped
  when GitHub is busy. In December 2026 the gap between runs was usually 3 to 8 hours, far
  past the 15 minutes after which the free instance sleeps.
- GitHub turns off scheduled workflows in a public repository after 60 days without
  repository activity.

### 2. Add an external uptime monitor (recommended, free)

Any free uptime-monitoring service that can make an HTTP request every 5 minutes will do.
Many monitoring services have a free plan with a 5-minute interval. Nothing has been signed
up for: a team member does this with their own account.

1. Create a free account with an uptime-monitoring service of your choice.
2. Add a new **HTTP(S)** monitor:
   - **URL:** `https://ibps-api-1d5z.onrender.com/api/health`
   - **Method:** `GET`
   - **Interval:** every **5 minutes**
   - **Timeout:** the longest the service allows, ideally 60 s or more. A ping that arrives
     while the server is asleep waits for the cold start.
   - **Expected result:** status `200`. If the service can check the response body, look for
     the keyword `"status":"ok"`.
3. Optional: turn on email alerts, so the team hears if the API is down before a judge does.
4. Check it works: after an hour, the monitor's history should show regular successful
   checks, and the Render dashboard's **Events** / **Logs** should show no new cold starts.

Pinging `/api/health` is cheap: it does not touch the database or run the solver. Before
leaving a monitor on all month, check Render's current free-tier terms (for example, the
monthly limit on free instance hours), because an instance that never sleeps uses hours all
the time. One option is to turn the monitor on only for the days around judging.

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
