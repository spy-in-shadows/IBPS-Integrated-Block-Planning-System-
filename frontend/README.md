# IBPS frontend

React 19 + TypeScript single-page app for the Integrated Block Planning System. It is built with Vite 8, styled with Tailwind v4 plus `src/App.css`, and talks only to the FastAPI backend under `/api`.

## Setup

Requirements: Node.js 22.12+ (or 24+) and npm.

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173
```

Start the backend first (see the root [README](../README.md#quick-start)). The dev server proxies `/api` to `http://127.0.0.1:8000` (`vite.config.ts`); in production Vercel rewrites `/api/*` to the hosted backend (`vercel.json`).

`VITE_API_BASE_URL` can point the app at another backend; leave it unset in almost all cases. See [`.env.example`](.env.example). Do not put secrets in `VITE_` variables: they end up in the browser bundle.

## Scripts

| Command | What it does |
| --- | --- |
| `npm run dev` | Vite dev server with hot reload |
| `npm run build` | Type-check (`tsc -b`) and build to `dist/` |
| `npm run preview` | Serve the built `dist/` locally |
| `npm run lint` | `oxlint` (config in `.oxlintrc.json`) |
| `npm test` | `vitest run`: smoke tests in jsdom, API mocked |

CI (`.github/workflows/ci.yml`) runs `npx tsc -b`, `npx oxlint`, `npx vitest run` and `npx vite build` on Node 22. Keep all four clean: no type errors, no lint warnings, and no chunk over Vite's 500 kB warning limit.

## Layout

```
src/
├── main.tsx              # Router + AuthProvider + App
├── App.tsx               # Shell (sidebar, top bar) and routes; every page is React.lazy-loaded
├── App.css, index.css    # Styles
├── pages/                # One default-exported component per route
│   ├── DashboardPage.tsx     /dashboard
│   ├── IngestionPage.tsx     /ingestion
│   ├── TasksPage.tsx         /tasks
│   ├── BlocksPage.tsx        /blocks
│   ├── ComparisonPage.tsx    /comparison
│   ├── PlanningPage.tsx      /planning
│   ├── WhatIfPage.tsx        /contingency (/what-if redirects here)
│   ├── DiagnosticsPage.tsx   /diagnostics
│   └── LoginPage.tsx         /login
├── components/           # Shared pieces: ui.tsx (cards, badges, metric strips), layout.tsx
│                         # (Page, PageHeader, Drawer, Select, ...), Sidebar, AppTopbar,
│                         # PlanReview, ReadOnlyNotice, MetricComparisonChart (recharts),
│                         # ServerWarmup (cold-start screen: holds the app until /api/health answers)
├── hooks/useAsync.ts     # Load data on mount / when a key changes
├── api/                  # Typed fetch wrappers, one file per backend area; types.ts mirrors the API
├── auth/                 # Auth context: who is logged in, canEdit
├── lib/                  # Pure helpers: labels, formatting, metrics, collections
└── test/                 # Vitest setup, fixtures and smoke tests
```

### Code splitting

Each page is its own chunk, fetched the first time its route opens (a spinner shows meanwhile). `recharts` is only used by `components/MetricComparisonChart.tsx`, which the Planning page lazy-loads, so the charting library is not downloaded until that chart appears. When adding a page, export it as `default` from `pages/` and register it with `lazy()` in `App.tsx`.

### Loading data

`useAsync(loader, key?)` runs `loader` on mount and again whenever `key` changes (pass a string such as an id or `JSON.stringify(filters)`). It returns `{ data, loading, error }`; while a new key loads, the previous data stays visible.

## Tests

`src/test/*.test.tsx` use Vitest, jsdom and React Testing Library. Each test mocks the `src/api/*` modules it needs with `vi.mock`, so no backend is required. `renderPage()` in `src/test/renderPage.tsx` wraps a page in a router and a logged-in planner session; pass auth overrides to test read-only views.
