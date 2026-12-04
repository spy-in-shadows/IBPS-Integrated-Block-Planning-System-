import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '@playwright/test';

/**
 * P24: a judge opens the live link without logging in and generates a plan on the demo
 * fixture within 60 s. Guest mode (public demo mode, no login): the plan is solved with
 * the fixed_windows profile, so the screen shows the KPIs of the benchmark's
 * demo-fixture row (results/benchmark.json, "illustrative_scenario"). Synthetic data.
 */

const here = path.dirname(fileURLToPath(import.meta.url));
const benchmark = JSON.parse(readFileSync(path.resolve(here, '..', '..', '..', 'results', 'benchmark.json'), 'utf8')) as {
  illustrative_scenario: { optimiser: Record<string, number | string> };
  same_work: { illustrative: { same_work_block_hours: number; baseline_block_hours: number; hours_freed: number; tasks_scheduled: number; critical_tasks_done: number; solver_status: string } };
};
const row = benchmark.illustrative_scenario.optimiser;
const sameWorkRow = benchmark.same_work.illustrative;

// Benchmark KPI key -> metric_name of the comparison API / the Comparison page rows.
const KPI_METRICS: Record<string, string> = {
  critical_tasks_done: 'critical_tasks_completed',
  clubbed_blocks: 'multi_department_clubbed_blocks_count',
  block_hours: 'total_block_hours',
  track_availability_pct: 'track_availability_pct',
  deferred_risk_pct: 'deferred_risk_pct',
  time_utilisation_pct: 'average_time_utilization_pct',
  priority_fulfilled_pct: 'priority_score_completion_pct',
};

// Same as formatMetric in frontend/src/lib/format.ts.
function formatMetric(value: number, unit: string) {
  const decimals = unit === '%' || unit === 'hrs' ? 1 : 0;
  return `${value.toFixed(decimals)}${unit === '%' ? '%' : unit ? ` ${unit}` : ''}`;
}

test('a guest generates a plan on the demo fixture within 60 s and sees the benchmark row', async ({ page }) => {
  const opened = Date.now();

  // 1. Open the app with no login: guest mode.
  await page.goto('/');
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByText('Guest mode: changes are not saved')).toBeVisible();

  // 2. Schedule Planning: Generate Plan is enabled for guests, on the Fixed Windows profile.
  await page.getByRole('link', { name: /SCHEDULE PLANNING/ }).click();
  await expect(page.getByLabel('Objective Profile')).toHaveValue('fixed_windows');
  await expect(page.getByLabel('Objective Profile')).toBeDisabled();
  const generate = page.getByRole('button', { name: 'Generate Plan' });
  await expect(generate).toBeEnabled();
  const optimise = page.waitForResponse((r) => r.url().endsWith('/api/plans/optimize'), { timeout: 60_000 });
  await generate.click();
  const response = await optimise;
  expect(response.status()).toBe(200);
  const plan = (await response.json()) as { plan_id: string; block_timing: string; scheduled_tasks_count: number; solver_status: string };
  expect(plan.block_timing).toBe('fixed');
  expect(plan.scheduled_tasks_count).toBe(row.tasks_scheduled);
  expect(plan.solver_status).toBe(row.solver_status);

  // Approve stays locked for guests.
  const approve = page.getByRole('button', { name: /Approve/ });
  await expect(approve).toBeDisabled();
  await expect(page.getByTestId('approve-locked')).toHaveAttribute('title', /planner login is needed/);

  // 3. Plan Comparison: the generated plan, with the benchmark demo-fixture row's KPIs.
  const comparisonResponse = page.waitForResponse((r) => r.url().includes('/api/plans/comparison'));
  await page.getByRole('link', { name: /PLAN COMPARISON/ }).click();
  const comparison = (await (await comparisonResponse).json()) as {
    optimized_plan_id: string;
    comparisons: { metric_name: string; optimized_value: number; unit: string }[];
  };
  expect(comparison.optimized_plan_id).toBe(plan.plan_id);
  const byName = new Map(comparison.comparisons.map((m) => [m.metric_name, m]));
  for (const [key, metricName] of Object.entries(KPI_METRICS)) {
    const metric = byName.get(metricName);
    expect(metric, metricName).toBeDefined();
    expect(metric!.optimized_value, key).toBeCloseTo(Number(row[key]), 2);
    await expect(page.locator(`tr[data-metric="${metricName}"] .ibps-value`)).toHaveText(formatMetric(Number(row[key]), metric!.unit));
  }

  expect(Date.now() - opened).toBeLessThan(60_000);
});

test('a guest can ask for the same work as the best greedy plan with the least track (P25)', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByText('Guest mode: changes are not saved')).toBeVisible();
  await page.getByRole('link', { name: /SCHEDULE PLANNING/ }).click();

  // "Match greedy's work, use least track": work slack is fixed at 0 in this mode.
  const workTarget = page.getByLabel('Work Target');
  await expect(workTarget).toBeEnabled();
  await workTarget.selectOption('best_baseline');
  await expect(page.getByLabel(/Work Slack/)).toBeDisabled();
  await expect(page.getByLabel(/Work Slack/)).toHaveValue('0');

  const optimise = page.waitForResponse((r) => r.url().endsWith('/api/plans/optimize'), { timeout: 60_000 });
  await page.getByRole('button', { name: 'Generate Plan' }).click();
  const response = await optimise;
  expect(response.status()).toBe(200);
  const plan = (await response.json()) as {
    work_floor: string;
    block_timing: string;
    solver_status: string;
    scheduled_tasks_count: number;
    metrics: { total_block_hours: number; critical_tasks_completed: number };
    objective_breakdown: Record<string, number>;
  };
  // The demo-fixture line of the benchmark's "Same work, less track" section.
  expect(plan.work_floor).toBe('best_baseline');
  expect(plan.block_timing).toBe('fixed');
  expect(plan.solver_status).toBe(sameWorkRow.solver_status);
  expect(plan.scheduled_tasks_count).toBe(sameWorkRow.tasks_scheduled);
  expect(plan.metrics.critical_tasks_completed).toBe(sameWorkRow.critical_tasks_done);
  expect(plan.metrics.total_block_hours).toBeCloseTo(sameWorkRow.same_work_block_hours, 2);
  expect(plan.objective_breakdown.best_baseline_block_hours).toBeCloseTo(sameWorkRow.baseline_block_hours, 2);
  const freed = `${sameWorkRow.hours_freed.toFixed(1)} h (${sameWorkRow.same_work_block_hours.toFixed(1)} h vs ${sameWorkRow.baseline_block_hours.toFixed(1)} h)`;
  await expect(page.getByText(freed)).toBeVisible();

  // Plan Comparison: the trade-off chart has the same-work point.
  await page.getByRole('link', { name: /PLAN COMPARISON/ }).click();
  const point = page.getByTestId('tradeoff-point-ibps_same_work');
  await expect(point).toBeVisible();
  await expect(point).toContainText('Same work');
});
