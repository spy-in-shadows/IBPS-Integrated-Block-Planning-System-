import type { DashboardSummaryResponse, MetricDetail, PlanComparisonResponse } from '../api/types';
import { changeTone, formatChange, formatMetric, type ChangeTone } from '../lib/format';

export const BASELINE_SHORT_NAMES: Record<string, string> = {
  siloed: 'Siloed departments',
  priority_first: 'Priority-first',
  round_robin: 'Round-robin',
};

/** Full name of a baseline strategy as the API names it (siloed, priority_first, round_robin). */
export function baselineName(name: string | null | undefined): string {
  if (!name) return 'Siloed departments';
  return BASELINE_SHORT_NAMES[name] ?? name;
}

/**
 * Which baseline a KPI's baseline_value comes from. With several baselines the value is the
 * best of them on that KPI (the rule of results/benchmark.md): "best of 3 baselines".
 */
export function baselineLabel(metric: Pick<MetricDetail, 'baseline_name' | 'baseline_values'>): string {
  const count = Object.keys(metric.baseline_values ?? {}).length;
  if (count > 1) return `best of ${count} baselines`;
  return `${baselineName(metric.baseline_name)} baseline`;
}

/** Tooltip: which baseline supplied the value, then every baseline's value. */
export function baselineValuesTitle(metric: MetricDetail): string | undefined {
  const values = Object.entries(metric.baseline_values ?? {});
  if (values.length === 0) return metric.baseline_name ? `From the ${baselineName(metric.baseline_name)} baseline` : undefined;
  const lines = values.map(([name, value]) => `${baselineName(name)}: ${formatMetric(value, metric.unit)}`);
  const supplier = metric.baseline_name ? `Best: ${baselineName(metric.baseline_name)} (${metric.higher_is_better ? 'highest' : 'lowest'})` : undefined;
  return [supplier, ...lines].filter(Boolean).join('\n');
}

/** "+2.03 pts vs best of 3 baselines (85.81%)", with the tone for colouring. */
export function changeVsBaseline(metric: MetricDetail): { text: string; tone: ChangeTone; title?: string } {
  return {
    text: `${formatChange(metric)} vs ${baselineLabel(metric)} (${formatMetric(metric.baseline_value, metric.unit)})`,
    tone: changeTone(metric),
    title: baselineValuesTitle(metric),
  };
}

export const TRACK_AVAILABILITY_FORMULA =
  '(corridor-hours in horizon - possession hours of blocks used) / corridor-hours x 100; horizon per corridor = earliest block start to latest block end';

export const DEFERRED_RISK_FORMULA =
  'sum over unscheduled tasks of priority score x days at risk / same sum over all tasks x 100; days at risk = max(1, days from max(earliest start, horizon start) to horizon end) + overdue days; horizon = earliest block start to latest block end over all candidate blocks';

/** Strip item for a comparison metric: IBPS value plus its change against the named baseline. */
export function getMetricItem(metrics: MetricDetail[], name: string, label: string) {
  const metric = metrics.find((item) => item.metric_name === name);
  if (!metric) return { label, value: 'NA' };
  return {
    label,
    value: metric.optimized_value.toFixed(metric.unit === '%' ? 1 : 0),
    unit: metric.unit,
    change: { text: formatChange(metric), tone: changeTone(metric), title: `vs ${baselineLabel(metric)}\n${baselineValuesTitle(metric) ?? ''}`.trim() },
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
  const hours = byName.get('total_block_hours');
  return [
    clubbing && `IBPS coordinated ${clubbing.optimized_value.toFixed(0)} cross-department blocks against ${clubbing.baseline_value.toFixed(0)} for the ${baselineLabel(clubbing)} (${baselineName(clubbing.baseline_name)}).`,
    priority && `Priority score fulfilled: ${priority.optimized_value.toFixed(1)}% against ${priority.baseline_value.toFixed(1)}% for the ${baselineLabel(priority)} (${formatChange(priority)}).`,
    availability && `Track availability (corridor-hours not under possession): ${availability.optimized_value.toFixed(2)}% against ${availability.baseline_value.toFixed(2)}% for the ${baselineLabel(availability)} (${formatChange(availability)}), on synthetic data.`,
    hours
      ? `The optimized plan schedules ${dashboard.tasks.scheduled_optimized} of ${dashboard.tasks.total} maintenance tasks using ${hours.optimized_value.toFixed(1)} possession hours (${baselineLabel(hours)}: ${hours.baseline_value.toFixed(1)}, ${baselineName(hours.baseline_name)}).`
      : `The optimized plan schedules ${dashboard.tasks.scheduled_optimized} of ${dashboard.tasks.total} maintenance tasks.`,
    'Emergency replanning can displace lower-priority work while preserving unaffected commitments.',
  ].filter(Boolean) as string[];
}
