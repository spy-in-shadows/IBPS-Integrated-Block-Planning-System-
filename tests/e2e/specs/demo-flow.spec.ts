import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import type { Download, Locator, Page } from '@playwright/test';
import { PLANNER } from '../planner';

/**
 * The judge's path through the live demo, in a real browser against a real backend:
 * open the app -> log in as a planner -> load the demo fixture -> Plan Comparison
 * (already the benchmark's demo-fixture row, no manual step) -> optimise ->
 * review and approve the plan -> export the schedule (CSV) and the Rolling Block
 * Programme (CSV and PDF).
 */

async function logIn(page: Page) {
  await page.goto('/login');
  await page.getByLabel('Username').fill(PLANNER.username);
  await page.getByLabel('Password').fill(PLANNER.password);
  await page.getByRole('button', { name: 'Log In' }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByText(`${PLANNER.name} · PLANNER`)).toBeVisible();
}

async function downloadText(page: Page, link: Locator): Promise<{ download: Download; text: string }> {
  const [download] = await Promise.all([page.waitForEvent('download'), link.click()]);
  const file = await download.path();
  return { download, text: readFileSync(file, 'latin1') };
}

function csvMeta(text: string): Record<string, string> {
  const meta: Record<string, string> = {};
  for (const line of text.split(/\r?\n/)) {
    const m = /^(# [^,]+),(.*)$/.exec(line);
    if (m) meta[m[1]] = m[2].replace(/^"|"$/g, '');
  }
  return meta;
}

test('load the demo, optimise, approve and export', async ({ page }) => {
  // 1. Open the app. The warm-up gate passes once /api/health answers.
  await page.goto('/');
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByText('INTEGRATED BLOCK PLANNING SYSTEM', { exact: true })).toBeVisible();

  // 2. Log in as the planner (anonymous visitors can only view).
  await logIn(page);

  // 3. Load the demo fixture.
  await page.getByRole('link', { name: /DATA INGESTION/ }).click();
  const reset = page.waitForResponse((r) => r.url().endsWith('/api/ingest/reset-demo') && r.request().method() === 'POST');
  await page.getByRole('button', { name: /Reset to Demo Fixture/ }).click();
  expect((await reset).status()).toBe(200);
  await expect(page.getByText(/Reset active state to standard demo fixture \(29 tasks/)).toBeVisible();

  // 4. The walkthrough opens on Plan Comparison. Loading the fixture already generated the
  // plan with the benchmark's setting (whole block windows), so no profile has to be chosen.
  const comparisonResponse = page.waitForResponse((r) => r.url().includes('/api/plans/comparison'));
  await page.getByRole('link', { name: /PLAN COMPARISON/ }).click();
  const comparison = (await (await comparisonResponse).json()) as {
    optimized_plan_id: string;
    optimized_metrics: { total_block_hours: number; critical_tasks_completed: number; multi_department_clubbed_blocks_count: number };
  };
  expect(comparison.optimized_metrics.total_block_hours).toBe(12);
  expect(comparison.optimized_metrics.critical_tasks_completed).toBe(5);
  expect(comparison.optimized_metrics.multi_department_clubbed_blocks_count).toBe(3);
  await expect(page.getByText(comparison.optimized_plan_id)).toBeVisible();
  // % KPIs change in percentage points, as in results/benchmark.md (demo fixture row: track
  // availability 95.27% -> 95.95%, +0.68 pts), against the named best of 3 baselines. Deferred
  // risk falls (44.6% -> 42.9%): a lower-is-better KPI that falls keeps its minus sign and is
  // coloured as an improvement.
  await expect(page.getByRole('columnheader', { name: 'Best of 3 baselines' })).toBeVisible();
  const availability = page.locator('tr[data-metric="track_availability_pct"]');
  await expect(availability.getByText('+0.68 pts')).toBeVisible();
  await expect(availability.getByText('+0.68 pts')).toHaveAttribute('data-tone', 'positive');
  const risk = page.locator('tr[data-metric="deferred_risk_pct"]');
  await expect(risk.locator('[data-tone]').first()).toHaveText(/^-\d+\.\d{2} pts$/);
  await expect(risk.locator('[data-tone]').first()).toHaveAttribute('data-tone', 'positive');

  // 5. Run an optimisation (baseline + CP-SAT) from the planning page. The profile selector
  // starts on the loaded plan's profile: Fixed Windows (benchmark settings).
  await page.getByRole('link', { name: /SCHEDULE PLANNING/ }).click();
  await expect(page.getByLabel('Objective Profile')).toHaveValue('fixed_windows');
  const optimise = page.waitForResponse((r) => r.url().endsWith('/api/plans/optimize'), { timeout: 90_000 });
  await page.getByRole('button', { name: 'Generate Plan' }).click();
  const optimiseResponse = await optimise;
  expect(optimiseResponse.status()).toBe(200);
  const optimised = (await optimiseResponse.json()) as {
    plan_id: string;
    scheduled_tasks_count: number;
    solver_status: string;
    blocks_used: string[];
    scheduled_tasks: { task_id: string; block_id: string }[];
    metrics: { total_block_hours: number; track_availability_pct: number; critical_tasks_completed: number };
  };
  // The demo-fixture row of results/benchmark.md, quoted in docs/DEMO_SCRIPT.md:
  // IBPS schedules 17 tasks in 8 blocks, 12.0 h of possession, 95.95% availability, 5 critical tasks.
  // TASK-SNT-009 (the critical point machine every greedy baseline misses) is in BLK-CK-NIGHT-04-UP.
  expect(optimised.solver_status).toBe('OPTIMAL');
  expect(optimised.scheduled_tasks_count).toBe(17);
  expect(optimised.blocks_used).toHaveLength(8);
  expect(optimised.metrics.total_block_hours).toBe(12);
  expect(optimised.metrics.track_availability_pct).toBeCloseTo(95.95, 2);
  expect(optimised.metrics.critical_tasks_completed).toBe(5);
  const blockOf = Object.fromEntries(optimised.scheduled_tasks.map((t) => [t.task_id, t.block_id]));
  // The two examples the walkthrough points at.
  expect(blockOf['TASK-SNT-009']).toBe('BLK-CK-NIGHT-04-UP');
  expect(blockOf['TASK-ENG-012']).toBe('BLK-CK-NIGHT-04-UP');
  // Engineering, S&T and TRD at CSTM-KYN KM 30-40 share one DN-line block (which night is a solver tie-break).
  const dnBlock = blockOf['TASK-ENG-007'];
  expect(dnBlock).toMatch(/^BLK-CK-NIGHT-0\d-DN$/);
  for (const id of ['TASK-SNT-005', 'TASK-TRD-006']) expect(blockOf[id]).toBe(dnBlock);
  // P30: KYN-PUN's windows are its timetable's gaps, which never clear both lines for an hour, so the KM 100-110
  // TRD power block (both lines) and the S&T job there (longer than the gaps) fit no window; no planner does them.
  for (const id of ['TASK-SNT-001', 'TASK-TRD-001']) expect(blockOf[id]).toBeUndefined();

  const planCard = page.locator('section.panel', { hasText: 'IBPS Optimized Plan' });
  await expect(planCard.getByText(optimised.plan_id)).toBeVisible();
  const review = page.locator('section.panel', { hasText: 'Planner Review & Approval' });
  await expect(review.getByText(optimised.plan_id)).toBeVisible();

  // 6. Review and approve.
  await review.getByRole('button', { name: /Mark Reviewed/ }).click();
  await review.getByRole('button', { name: /^Approve$/ }).click();
  await expect(review.getByText(/This plan is read-only/)).toBeVisible();
  await expect(review.getByText(PLANNER.name).first()).toBeVisible();

  // 7. Export the approved schedule as CSV.
  const schedule = await downloadText(page, planCard.getByRole('link', { name: /Download Schedule \(CSV\)/ }));
  expect(schedule.download.suggestedFilename()).toBe(`ibps_schedule_${optimised.plan_id.toLowerCase()}.csv`);
  const meta = csvMeta(schedule.text);
  expect(meta['# Plan ID']).toBe(optimised.plan_id);
  expect(meta['# Plan Status']).toBe('APPROVED');
  expect(meta['# Approved By']).toBe(PLANNER.name);
  const taskRows = schedule.text.split(/\r?\n/).filter((line) => line.startsWith('TASK-') && line.includes(',SCHEDULED,'));
  expect(taskRows).toHaveLength(optimised.scheduled_tasks_count);

  // 8. The Rolling Block Programme names the approver on every row.
  const rbp = await downloadText(page, planCard.getByRole('link', { name: /Rolling Block Programme \(CSV\)/ }));
  expect(rbp.download.suggestedFilename()).toBe(`ibps_rolling_block_programme_${optimised.plan_id.toLowerCase()}.csv`);
  const lines = rbp.text.split(/\r?\n/).filter(Boolean);
  const headerAt = lines.findIndex((line) => line.startsWith('S.No,'));
  expect(lines[headerAt]).toBe('S.No,Section,Date,Block Time,Duration (min),Corridor,Block ID,Departments,Tasks,Approver');
  const programme = lines.slice(headerAt + 1);
  expect(programme.length).toBeGreaterThan(0);
  for (const row of programme) expect(row.endsWith(`,${PLANNER.name}`)).toBe(true);

  const pdf = await downloadText(page, planCard.getByRole('link', { name: /Rolling Block Programme \(PDF\)/ }));
  expect(pdf.download.suggestedFilename()).toMatch(/\.pdf$/);
  expect(pdf.text.startsWith('%PDF-')).toBe(true);
  expect(pdf.text).toContain('IBPS Rolling Block Programme');
});

test('a sleeping API shows the cold-start screen, then the app', async ({ page }) => {
  // Simulate Render waking up: the first health checks fail, then the real API answers.
  let healthCalls = 0;
  await page.route('**/api/health', async (route) => {
    healthCalls += 1;
    if (healthCalls <= 2) {
      await route.fulfill({ status: 503, body: 'Service Unavailable' });
    } else {
      await route.continue();
    }
  });

  await page.goto('/dashboard');
  await expect(page.getByRole('heading', { name: 'Waking up the planning server' })).toBeVisible();
  await expect(page.getByText(/sleeps after about 15 minutes/)).toBeVisible();

  // The gate retries on its own (every 3 s) and opens the app once /api/health is OK.
  await expect(page.getByText('INTEGRATED BLOCK PLANNING SYSTEM', { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('heading', { name: 'Waking up the planning server' })).toHaveCount(0);
  expect(healthCalls).toBeGreaterThanOrEqual(3);
});
