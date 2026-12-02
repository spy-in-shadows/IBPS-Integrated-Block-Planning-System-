import { defineConfig, devices } from '@playwright/test';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { PLANNER } from './planner';

// Runs the whole app locally: the FastAPI backend on :8000 (fresh SQLite file, a known
// planner account) and the Vite dev server on :5173, which proxies /api to the backend.
const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..', '..');
const python = process.env.PYTHON ?? 'python';
const apiPort = 8000;
const webPort = 5173;


const dbDir = mkdtempSync(path.join(tmpdir(), 'ibps-e2e-'));

export default defineConfig({
  testDir: './specs',
  // The specs share one backend; keep them serial so solve times stay predictable.
  fullyParallel: false,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  timeout: 120_000,
  expect: { timeout: 15_000 },
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: `http://127.0.0.1:${webPort}`,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'] }, testIgnore: /mobile\.spec\.ts/ },
    // Phone-width layout checks (item 5 of P18): Chromium with a Pixel 7 viewport.
    { name: 'phone', use: { ...devices['Pixel 7'] }, testMatch: /mobile\.spec\.ts/ },
  ],
  webServer: [
    {
      command: `"${python}" -m uvicorn --app-dir backend app.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: repoRoot,
      url: `http://127.0.0.1:${apiPort}/api/health`,
      // Start-up solves the demo plans; give a slow CI runner time.
      timeout: 180_000,
      reuseExistingServer: !process.env.CI,
      // Server logs only when asked for (E2E_SERVER_LOGS=1); Playwright shows failures either way.
      stdout: process.env.E2E_SERVER_LOGS ? 'pipe' : 'ignore',
      stderr: process.env.E2E_SERVER_LOGS ? 'pipe' : 'ignore',
      env: {
        DATABASE_URL: `sqlite:///${path.join(dbDir, 'ibps-e2e.db')}`,
        IBPS_JWT_SECRET: 'e2e-only-signing-key-0123456789-abcdefghijklmnop',
        IBPS_PUBLIC_DEMO: '1',
        IBPS_DEMO_PLANNER_USERNAME: PLANNER.username,
        IBPS_DEMO_PLANNER_PASSWORD: PLANNER.password,
        IBPS_DEMO_PLANNER_NAME: PLANNER.name,
        IBPS_SOLVER_WORKERS: '2',
        PYTHONUNBUFFERED: '1',
      },
    },
    {
      command: `npx vite --host 127.0.0.1 --port ${webPort} --strictPort`,
      cwd: path.join(repoRoot, 'frontend'),
      url: `http://127.0.0.1:${webPort}`,
      timeout: 60_000,
      reuseExistingServer: !process.env.CI,
    },
  ],
});
