import type { MetricDetail } from '../api/types';

export function MetricComparisonStrip({ comparisons }: { comparisons: MetricDetail[] }) {
  const keyMetrics = comparisons.filter((m) =>
    ['priority_score_completion_pct', 'track_availability_pct', 'deferred_risk_pct', 'average_time_utilization_pct', 'multi_department_clubbed_blocks_count'].includes(m.metric_name),
  );

  return (
    <div className="summary-list">
      {keyMetrics.map((m) => (
        <div className="summary-row" key={m.metric_name} title={m.formula ?? undefined}>
          <div>
            <label>{m.display_name}</label>
            <p>Baseline: {m.baseline_value.toFixed(m.unit === '%' ? 1 : 0)}{m.unit} → IBPS: {m.optimized_value.toFixed(m.unit === '%' ? 1 : 0)}{m.unit}</p>
          </div>
          <strong className="mono" style={{ color: m.percentage_change >= 0 ? 'var(--ink)' : 'var(--accent)' }}>
            {m.percentage_change >= 0 ? '+' : ''}{m.percentage_change.toFixed(1)}%
          </strong>
        </div>
      ))}
    </div>
  );
}
