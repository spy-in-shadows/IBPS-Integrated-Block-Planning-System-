# IBPS Architecture

This file describes the code as it is. Every `backend/...` and `frontend/...` path named
here exists (`tests/unit/test_architecture_doc.py` checks that). The older design notes in
`docs/04_ARCHITECTURE.md` describe the planned target, not the current code.

## Deployment

```mermaid
flowchart LR
    browser["Browser<br/>(React 19 SPA)"]
    vercel["Vercel<br/>frontend/dist + /api/* rewrite"]
    api["FastAPI on Render or Docker<br/>backend/app/main.py"]
    db[("PostgreSQL<br/>(SQLite file ibps.db when DATABASE_URL is unset)")]

    browser -- "static files" --> vercel
    browser -- "/api/* + X-Workspace-Id<br/>+ Bearer token" --> vercel
    vercel -- "proxy /api/*" --> api
    api -- "SQLAlchemy 2 + Alembic" --> db
```

- `frontend/vercel.json` serves the built SPA and rewrites `/api/*` to the Render API.
- `render.yaml` runs `uvicorn --app-dir backend app.main:app`; the `Dockerfile` runs the
  same command as a non-root user with a `HEALTHCHECK` on `GET /api/health`.
- `docker-compose.yml` runs that image next to PostgreSQL 16 for local development.

## Backend layers

```mermaid
flowchart TD
    subgraph http["HTTP layer"]
        main["main.py<br/>create_app, lifespan, CORS"]
        ws["api/workspace.py<br/>resolve_workspace"]
        routes["api/routes/*<br/>health, auth, dashboard, tasks, blocks,<br/>plans, what_if, diagnostics, datasets, ingestion"]
        authdep["auth/dependencies.py<br/>require_reader, require_planner"]
        schemas["schemas/*<br/>request / response models"]
    end

    subgraph services["Services"]
        state["services/state_service.py<br/>StateService per workspace,<br/>WorkspaceRegistry"]
        plan["services/plan_service.py<br/>baseline, optimise, rolling horizon"]
        review["services/plan_review_service.py<br/>pin, move, status, re-optimise"]
        whatif["services/what_if_service.py<br/>emergency replans"]
        other["services/task, block, dashboard,<br/>diagnostic, export, data_ingestion"]
    end

    subgraph engine["Planning engine (pure Python, no I/O)"]
        scoring["scoring/priority_engine.py"]
        baseline["optimization/baseline.py"]
        optimizer["optimization/optimizer.py<br/>CP-SAT, two passes"]
        cand["optimization/candidate_model.py,<br/>traffic_gaps.py, block_timing.py, horizon.py"]
        metrics["metrics/evaluator.py"]
    end

    subgraph data["Data and persistence"]
        domain["domain/models.py, enums.py, location.py, lines.py"]
        gen["data/generator.py, loader.py, sections.py<br/>adapters/synthetic.py"]
        store["db/store.py WorkspaceStore<br/>db/models.py, migrations/"]
        users["auth/users.py, security.py"]
    end

    config["config.py<br/>ServerSettings + AppConfig"]
    clock["core/clock.py<br/>IST helpers"]

    main --> ws --> state
    main --> routes
    routes --> authdep --> users
    routes --> schemas
    routes --> plan & review & whatif & other
    plan & review & whatif & other --> state
    plan & review & whatif --> optimizer
    plan --> baseline
    state --> gen
    state --> store
    state --> scoring & baseline & optimizer & metrics
    optimizer --> cand
    review --> cand
    engine --> domain
    store --> domain
    main --> config
    optimizer --> config
    domain --> clock
    store --> clock
```

Paths are relative to `backend/app/`. Arrows point from caller to callee.

## Request flow

1. `backend/app/main.py` builds the app. On startup (`lifespan`) it opens the database
   (`backend/app/db/store.py`, migrating with Alembic unless `IBPS_DB_AUTO_MIGRATE=0`),
   deletes idle workspaces, seeds demo users (`backend/app/auth/users.py`) and solves the
   shared demo workspace. After a cold start the frontend calls `POST /api/health/warm`,
   which runs one tiny background solve once per process
   (`backend/app/services/warmup_service.py`).
2. Every request goes through `resolve_workspace` (`backend/app/api/workspace.py`). The
   `X-Workspace-Id` header picks the visitor's private `StateService`; no header means the
   shared, read-only demo workspace. An anonymous visitor in public demo mode (a guest,
   `backend/app/auth/guest.py`) gets a guest workspace for that id instead: in memory only,
   never written to the database. `WorkspaceRegistry` keeps recent workspaces in memory
   and rebuilds others from the database.
3. Data routers require `require_reader`; routes that change data also require a PLANNER
   login (`backend/app/auth/dependencies.py`, JWT from `backend/app/auth/security.py`).
   Generating plans, what-if re-plans and resetting to the demo fixture accept a guest too
   (`require_planner_or_guest`); for guests, `require_solve_workspace` in
   `backend/app/api/workspace.py` applies the solve rate limit (`429`) and caps the CP-SAT
   time through a per-request context variable in `backend/app/config.py`.
4. Route handlers call a service. Services read and change the bound `StateService`, run
   the planning engine in memory and call `StateService.save_plan` / dataset writes, which
   persist through `WorkspaceStore`.

## Planning engine

- `backend/app/scoring/priority_engine.py`: explainable 0-100 priority score and band.
- `backend/app/optimization/baseline.py`: greedy baseline strategies used for comparison, and `trim_possessions`, which possesses each used baseline block only around its tasks (15-minute grid, at least 1 h, inside a traffic gap) so flexible IBPS is compared with baselines that also end a possession when their work is done.
- `backend/app/optimization/resources.py`: department crew pools and named machines shared by
  all blocks and corridors (P28): which pool and machines a task uses, a timeline of their uses
  for the greedy baselines, planner moves and reported task times, clash checks and the
  "unscheduled because of a pool or machine" diagnostics. The optimiser states the same rules
  as one cumulative per pool and one no-overlap per machine.
- `backend/app/domain/lines.py`: lines of a double-line corridor (P29). A block takes the UP
  line, the DN line or BOTH; a train conflicts only with blocks on its line or BOTH; a block
  covers a task when it takes the task's line; only work on compatible lines shares a
  possession (clubbing); a single-line block takes half the corridor (`line_share`, used by
  block-hours, track availability and the optimiser's possession terms). `track_clashes` and
  `full_closures`: among blocks that name their sections, no two close the same track at once,
  and both lines are closed only for a job that needs both.
- `backend/app/data/sections.py`: real railway sections with a public timetable
  (`data/sections/<section>.json`, built by `tools/sections/`): validation, train paths as
  `TrainMovement`s for a planning week, and the power-block rule (TRD work takes BOTH lines
  where the section's OHE is common). The demo fixture's KYN-PUN trains come from
  `data/sections/KYN-KJT.json`.
- `backend/app/data/durg_nagpur.py`: the Durg-Nagpur planning week: real maintenance windows
  (`data/corridor_windows/`) as block windows, made-up jobs, gangs and machines. Every section
  is a corridor of its own. `backend/app/services/joint_plan_service.py` describes the
  workspace's plan of that week as proposed blocks and explains the jobs left out;
  `frontend/src/pages/JointPlanPage.tsx` shows it. `backend/app/joint_plan_check.py` compares it
  with departments planning alone over many made-up weeks (`results/joint_plan_check.json`).
- `backend/app/optimization/candidate_model.py`: which task can go in which block (corridor,
  line, section, department, duration, time window, premium-train conflicts on the block's line).
- `backend/app/optimization/optimizer.py`: OR-Tools CP-SAT model. Pass 1 maximises the
  weighted objective; pass 2 minimises possession hours while keeping most of pass 1.
- `backend/app/optimization/work_floor.py`: same-work mode (`work_floor="best_baseline"`):
  work floors taken from the best of the three greedy baselines; pass 2 then minimises
  possession hours under those floors.
- `backend/app/optimization/traffic_gaps.py` and `block_timing.py`: flexible possessions
  inside traffic gaps.
- `backend/app/optimization/horizon.py`: weekly / monthly horizons and the frozen window
  for rolling replans.
- `backend/app/metrics/evaluator.py`: plan metrics and baseline comparisons.

## Configuration and time

- `backend/app/config.py` is the only settings module. `ServerSettings` (pydantic-settings)
  reads `HOST`, `PORT` and `CORS_ORIGINS`; `AppConfig` holds weights and solver settings
  (`IBPS_SOLVER_*` env vars). Importing it loads `.env` and `backend/.env`.
  `backend/app/db/config.py` (`DATABASE_URL`) and `backend/app/auth/settings.py`
  (`IBPS_JWT_*`, demo accounts) read the same environment.
- `backend/app/core/clock.py`: all datetimes are timezone-aware Asia/Kolkata. Domain models
  and schemas use `ISTDatetime`, the database uses `ISTDateTime` columns, and the API returns
  times with a `+05:30` offset. The frontend shows them in IST
  (`frontend/src/lib/format.ts`).

## Frontend

```mermaid
flowchart LR
    main["main.tsx / App.tsx<br/>routes, lazy pages"]
    authp["auth/AuthProvider.tsx"]
    pages["pages/*<br/>Dashboard, Tasks, Blocks, Planning,<br/>Comparison, WhatIf, Diagnostics, Ingestion, Login"]
    comps["components/*"]
    apic["api/client.ts<br/>fetch, workspace id, token"]
    apim["api/*.ts per resource"]
    main --> authp --> pages
    pages --> comps
    pages --> apim --> apic
```

Paths are relative to `frontend/src/`. `frontend/src/api/client.ts` adds the workspace
header and bearer token to every call; `frontend/src/hooks/useAsync.ts` loads data per page.
