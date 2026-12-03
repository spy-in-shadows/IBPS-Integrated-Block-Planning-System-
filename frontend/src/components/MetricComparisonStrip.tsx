import type { MetricDetail } from '../api/types';
import { changeTone, formatChange, formatMetric } from '../lib/format';
import { baselineLabel, baselineValuesTitle } from '../lib/metrics';

export function MetricComparisonStrip({ comparisons }: { comparisons: MetricDetail[] }) {
  const keyMetrics = comparisons.filter((m) =>
    ['priority_score_completion_pct', 'track_availability_pct', 'deferred_risk_pct', 'average_time_utilization_pct', 'multi_department_clubbed_blocks_count'].includes(m.metric_name),
  );

  return (
    <div className="summary-list">
      {keyMetrics.map((m) => {
        const tone = changeTone(m);
        const title = [m.formula, baselineValuesTitle(m)].filter(Boolean).join('\n\n');
        return (
          <div className="summary-row" key={m.metric_name} title={title || undefined} data-metric={m.metric_name}>
            <div>
              <label>{m.display_name}{m.higher_is_better ? '' : ' (lower is better)'}</label>
              <p>
                <span className="baseline-label">{baselineLabel(m)}</span>: {formatMetric(m.baseline_value, m.unit)} → IBPS: {formatMetric(m.optimized_value, m.unit)}
              </p>
            </div>
            <strong className={`mono change-${tone}`} data-tone={tone}>{formatChange(m)}</strong>
          </div>
        );
      })}
    </div>
  );
}
