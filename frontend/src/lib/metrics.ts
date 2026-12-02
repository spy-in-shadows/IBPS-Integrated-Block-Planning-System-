import type { DashboardSummaryResponse, MetricDetail, PlanComparisonResponse } from '../api/types';
import { formatMetric } from '../lib/format';

export const BASELINE_SHORT_NAMES: Record<string, string> = {
  siloed: 'Siloed departments',
  priority_first: 'Priority-first',
  round_robin: 'Round-robin',
};

export function baselineValuesTitle(metric: MetricDetail): string | undefined {
  const values = Object.entries(metric.baseline_values ?? {});
  if (values.length === 0) return undefined;
  return values.map(([name, value]) => `${BASELINE_SHORT_NAMES[name] ?? name}: ${formatMetric(value, metric.unit)}`).join('\n');
}

export const TRACK_AVAILABILITY_FORMULA =
  '(corridor-hours in horizon - possession hours of blocks used) / corridor-hours x 100; horizon per corridor = earliest block start to latest block end';

export const DEFERRED_RISK_FORMULA =
  'sum over unscheduled tasks of priority score x days at risk / same sum over all tasks x 100; days at risk = max(1, days from max(earliest start, horizon start) to horizon end) + overdue days; horizon = earliest block start to latest block end over all candidate blocks';

/** Strip item for a comparison metric. `delta` is the service's percentage_change, which is
 * already signed by direction (positive = moved the intended way, also for lower-is-better). */
export function getMetricItem(metrics: MetricDetail[], name: string, label: string) {
  const metric = metrics.find((item) => item.metric_name === name);
  if (!metric) return { label, value: 'NA' };
  return {
    label,
    value: metric.optimized_value.toFixed(metric.unit === '%' ? 1 : 0),
    unit: metric.unit,
    delta: metric.percentage_change,
  };
}

export function mergeMetrics(a: MetricDetail[], b: MetricDetail[]) {
  const map = new Map<string, MetricDetail>();
  [...a, ...b].forEach((metric) => map.set(metric.metric_name, metric));
  return [...map.values()];
}

export function metricValue(metrics: object, primary: string, fallback: string) {
  const values = metrics as Record<string, unknown>;
  const value = values[primary] ?? values[fallback];
  return typeof value === 'number' ? value : 0;
}

export function buildInsights(comparison: PlanComparisonResponse, dashboard: DashboardSummaryResponse) {
  const byName = new Map(comparison.comparisons.map((metric) => [metric.metric_name, metric]));
  const priority = byName.get('priority_score_completion_pct');
  const clubbing = byName.get('multi_department_clubbed_blocks_count');
  const availability = byName.get('track_availability_pct');
  return [
    clubbing && `IBPS coordinated ${clubbing.optimized_value.toFixed(0)} cross-department blocks compared with ${clubbing.baseline_value.toFixed(0)} in the fragmented baseline.`,
    priority && `Priority score fulfillment increased from ${priority.baseline_value.toFixed(1)}${priority.unit} to ${priority.optimized_value.toFixed(1)}${priority.unit}.`,
    availability && `Track availability (corridor-hours not under possession) moved from ${availability.baseline_value.toFixed(1)}${availability.unit} to ${availability.optimized_value.toFixed(1)}${availability.unit} within the synthetic demo.`,
    `The optimized plan schedules ${dashboard.tasks.scheduled_optimized} of ${dashboard.tasks.total} maintenance tasks using ${dashboard.blocks.total_possession_hours_optimized.toFixed(1)} possession hours (baseline: ${dashboard.blocks.total_possession_hours_baseline.toFixed(1)}).`,
    'Emergency replanning can displace lower-priority work while preserving unaffected commitments.',
  ].filter(Boolean) as string[];
}
