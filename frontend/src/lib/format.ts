export function formatMetric(value: number, unit: string) {
  const decimals = unit === '%' || unit === 'hrs' ? 1 : 0;
  return `${value.toFixed(decimals)}${unit === '%' ? '%' : unit ? ` ${unit}` : ''}`;
}

/** Direction of a KPI change: improvement, worse or unchanged. */
export type ChangeTone = 'positive' | 'negative' | 'neutral';

type MetricChange = { delta: number; unit: string; higher_is_better: boolean; baseline_value: number };

/**
 * Change IBPS - baseline as shown to the user. % KPIs are compared in percentage points
 * ("+2.03 pts"), the way results/benchmark.md reports them; other KPIs in their own unit.
 * The sign is the real direction of the change, so a fall is always shown with a minus,
 * also for lower-is-better KPIs.
 */
export function formatChange(metric: Pick<MetricChange, 'delta' | 'unit'>) {
  if (metric.unit === '%') {
    const pts = metric.delta.toFixed(2);
    if (Number(pts) === 0) return '0.00 pts';
    return `${metric.delta > 0 ? '+' : ''}${pts} pts`;
  }
  const text = formatMetric(metric.delta, metric.unit);
  if (Number(metric.delta.toFixed(metric.unit === 'hrs' ? 1 : 0)) === 0) return formatMetric(0, metric.unit);
  return `${metric.delta > 0 ? '+' : ''}${text}`;
}

/** Improvement when a higher-is-better KPI rises or a lower-is-better KPI falls. */
export function changeTone(metric: Pick<MetricChange, 'delta' | 'higher_is_better'>): ChangeTone {
  if (metric.delta === 0) return 'neutral';
  return (metric.higher_is_better ? metric.delta > 0 : metric.delta < 0) ? 'positive' : 'negative';
}

/**
 * Relative change (IBPS - baseline) / baseline, with its real sign. Only for count and hour
 * KPIs: for % KPIs the change is given in percentage points instead, so this returns null.
 */
export function formatRelativeChange(metric: MetricChange): string | null {
  if (metric.unit === '%') return null;
  if (metric.delta === 0) return '0.0%';
  if (metric.baseline_value === 0) return null;
  const pct = (metric.delta / Math.abs(metric.baseline_value)) * 100;
  return `${pct > 0 ? '+' : ''}${pct.toFixed(1)}%`;
}

// The API sends Asia/Kolkata times (with a +05:30 offset). Show them in IST whatever
// the browser's own time zone is, so planners everywhere see railway time.
export const RAILWAY_TIME_ZONE = 'Asia/Kolkata';

export function formatDateTime(value: string) {
  const date = new Date(value);
  return date.toLocaleString('en-IN', {
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: RAILWAY_TIME_ZONE,
  });
}

export function formatTime(value: string) {
  return new Date(value).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', timeZone: RAILWAY_TIME_ZONE });
}

/** YYYY-MM-DD of the IST calendar day ('en-CA' formats dates that way). */
export function formatDate(value: string) {
  return new Date(value).toLocaleDateString('en-CA', { timeZone: RAILWAY_TIME_ZONE });
}

export function formatHorizon(value: string | null) {
  return value ? `generated ${formatDateTime(value)}` : 'latest synthetic planning horizon';
}
