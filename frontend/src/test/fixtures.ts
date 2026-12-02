import type { MetricDetail, PlanComparisonResponse, PlanMetrics, PlanResponse } from '../api/types';

export function metric(
  name: string, display: string, baseline: number, optimized: number, unit = '%', higherIsBetter = true,
): MetricDetail {
  // Like the service, percentage_change is signed by direction (positive = improvement).
  const change = baseline ? ((optimized - baseline) / Math.abs(baseline)) * 100 : 0;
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
    metric('track_availability_pct', 'Track Availability', 80.0, 87.5),
    metric('deferred_risk_pct', 'Deferred Maintenance Risk', 40.0, 25.0, '%', false),
    metric('priority_score_completion_pct', 'Priority Score Completion', 75.0, 91.2),
    metric('multi_department_clubbed_blocks_count', 'Coordinated Blocks', 1, 4, 'blocks'),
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
