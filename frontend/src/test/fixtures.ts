import type { MetricDetail, PlanComparisonResponse, PlanMetrics, PlanResponse, TradeoffResponse } from '../api/types';

export function metric(
  name: string, display: string, baseline: number, optimized: number, unit = '%', higherIsBetter = true,
  baselineValues?: Record<string, number>,
): MetricDetail {
  // Like the service, percentage_change is signed by direction (positive = improvement).
  const change = baseline ? ((optimized - baseline) / Math.abs(baseline)) * 100 : 0;
  // Like the service, baseline_value is the best of the three baselines and baseline_name
  // names the one that supplied it (the first on ties).
  const values = baselineValues ?? { siloed: baseline, priority_first: baseline, round_robin: baseline };
  const supplier = Object.entries(values).find(([, v]) => v === baseline)?.[0] ?? 'siloed';
  return {
    metric_name: name,
    display_name: display,
    baseline_value: baseline,
    optimized_value: optimized,
    delta: optimized - baseline,
    percentage_change: higherIsBetter ? change : -change,
    unit,
    higher_is_better: higherIsBetter,
    label: display,
    baseline_name: supplier,
    baseline_values: values,
  };
}

export const METRICS: PlanMetrics = {
  total_tasks: 21,
  critical_tasks_completed: 6,
  priority_score_completion_pct: 91.2,
  multi_department_clubbed_blocks_count: 4,
  average_block_utilization_pct: 70,
  total_block_hours: 30,
  train_conflicts_count: 0,
  track_availability_pct: 87.5,
  average_time_utilization_pct: 64.3,
  deferred_risk: 1250,
  deferred_risk_pct: 25,
  deferred_critical_tasks: 1,
};

export const COMPARISON: PlanComparisonResponse = {
  baseline_plan_id: 'PLAN-BASE-1',
  optimized_plan_id: 'PLAN-OPT-1',
  baseline_metrics: METRICS,
  optimized_metrics: METRICS,
  comparisons: [
    metric('track_availability_pct', 'Track Availability', 80.0, 87.5, '%', true, { siloed: 80.0, priority_first: 78.0, round_robin: 79.0 }),
    metric('deferred_risk_pct', 'Deferred Maintenance Risk', 40.0, 25.0, '%', false, { siloed: 55.0, priority_first: 40.0, round_robin: 41.0 }),
    metric('priority_score_completion_pct', 'Priority Score Completion', 75.0, 91.2),
    metric('multi_department_clubbed_blocks_count', 'Coordinated Blocks', 1, 4, 'blocks'),
    metric('total_block_hours', 'Total Track Possession Hours Used', 36.0, 30.0, 'hrs', false, { siloed: 36.0, priority_first: 38.0, round_robin: 38.0 }),
    // IBPS worse than the best baseline on a lower-is-better measure.
    metric('train_conflicts_count', 'Train Conflicts / Disruptions', 0, 2, 'conflicts', false),
  ],
  baselines: [],
  possession_hours_saved: 5,
  human_in_the_loop_positioning: 'Planner approval required.',
};

export function plan(overrides: Partial<PlanResponse> = {}): PlanResponse {
  return {
    plan_id: 'PLAN-OPT-1',
    plan_type: 'optimized',
    horizon: 'WEEKLY',
    generated_at: '2026-12-01T06:00:00Z',
    solver_status: 'OPTIMAL',
    objective_value: 1234,
    blocks_used: ['BLK-1'],
    scheduled_tasks_count: 1,
    unscheduled_tasks_count: 0,
    scheduled_tasks: [],
    unscheduled_tasks: [],
    metrics: METRICS,
    objective_breakdown: null,
    warnings: [],
    status: 'DRAFT',
    approved_by: null,
    approved_at: null,
    status_note: null,
    pinned_assignments: {},
    audit_log: [],
    ...overrides,
  };
}

/** Shape of results/tradeoff.json (made-up numbers; the real ones come from the benchmark). */
export const TRADEOFF: TradeoffResponse = {
  description: 'Synthetic benchmark results (seeded generated scenarios, not live railway data).',
  synthetic: true,
  command: 'python -m app.benchmark --scenarios 4 --seed 42',
  source: 'results/benchmark.json (python -m app.benchmark)',
  scenarios: 4,
  seed: 42,
  tasks_per_scenario: 60,
  work_slack_pct: [0, 1, 3, 5],
  block_hours_non_increasing_scenarios: 4,
  points: [
    { key: 'ibps_0', label: 'IBPS, 0% work slack', kind: 'ibps', work_slack_pct: 0, block_hours: 64, tasks_scheduled: 57, priority_fulfilled_pct: 97.3, deferred_risk_pct: 1.1, clubbed_blocks: 4.5, block_hours_freed: 0, priority_given_up_pts: 0, optimal_runs: 4 },
    { key: 'ibps_1', label: 'IBPS, 1% work slack', kind: 'ibps', work_slack_pct: 1, block_hours: 58, tasks_scheduled: 55.2, priority_fulfilled_pct: 95.8, deferred_risk_pct: 1.8, clubbed_blocks: 4.8, block_hours_freed: 6, priority_given_up_pts: 1.5, optimal_runs: 4 },
    { key: 'ibps_3', label: 'IBPS, 3% work slack', kind: 'ibps', work_slack_pct: 3, block_hours: 53, tasks_scheduled: 52, priority_fulfilled_pct: 93.2, deferred_risk_pct: 2.9, clubbed_blocks: 4.5, block_hours_freed: 11, priority_given_up_pts: 4.1, optimal_runs: 4 },
    { key: 'ibps_5', label: 'IBPS, 5% work slack', kind: 'ibps', work_slack_pct: 5, block_hours: 51, tasks_scheduled: 50.8, priority_fulfilled_pct: 92.1, deferred_risk_pct: 3.6, clubbed_blocks: 4.2, block_hours_freed: 13, priority_given_up_pts: 5.2, optimal_runs: 4 },
    { key: 'ibps_same_work', label: 'IBPS, same work as best baseline', kind: 'ibps_same_work', work_floor: 'best_baseline', block_hours: 58.4, tasks_scheduled: 55.1, priority_fulfilled_pct: 96.4, deferred_risk_pct: 1.6, clubbed_blocks: 3.1, block_hours_freed: 5.6, priority_given_up_pts: 0.9, block_hours_freed_vs_best_baseline: 5.2, optimal_runs: 4, scenarios: 4 },
    { key: 'siloed', label: 'Siloed departments', kind: 'baseline', block_hours: 64, tasks_scheduled: 55.2, priority_fulfilled_pct: 94, deferred_risk_pct: 4.1, clubbed_blocks: 0.5 },
    { key: 'priority_first', label: 'Global priority-first', kind: 'baseline', block_hours: 64, tasks_scheduled: 55.2, priority_fulfilled_pct: 95.7, deferred_risk_pct: 1.9, clubbed_blocks: 2 },
    { key: 'round_robin', label: 'Department round-robin', kind: 'baseline', block_hours: 64, tasks_scheduled: 55.5, priority_fulfilled_pct: 95.9, deferred_risk_pct: 1.8, clubbed_blocks: 1.5 },
  ],
};
