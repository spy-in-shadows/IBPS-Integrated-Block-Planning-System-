import React from 'react';
import { CheckCircle2, Info as InfoIcon, TrendingDown, TrendingUp } from 'lucide-react';
import { fetchTradeoff } from '../api/benchmark';
import { fetchPlanComparison } from '../api/plans';
import type { MetricDetail } from '../api/types';
import { Page, PageHeader } from '../components/layout';
import TradeoffChart from '../components/TradeoffChart';
import { Card, CardHeader, EmptyState, ErrorState, Loader, SystemIndicators } from '../components/ui';
import { useAsync } from '../hooks/useAsync';
import { changeTone, formatChange, formatMetric, formatRelativeChange } from '../lib/format';
import { baselineLabel, baselineName, baselineValuesTitle } from '../lib/metrics';

export default function ComparisonPage() {
  const state = useAsync(fetchPlanComparison);
  const tradeoff = useAsync(fetchTradeoff);

  if (state.loading) return <Loader label="Loading plan comparison evidence..." />;
  if (state.error || !state.data) return <ErrorState message={state.error ?? 'Plan comparison unavailable'} />;

  const comparison = state.data;
  const favorable = comparison.comparisons.filter((metric) => changeTone(metric) === 'positive');
  const unfavorable = comparison.comparisons.filter((metric) => changeTone(metric) === 'negative');
  const baselineCount = comparison.baselines.length || Object.keys(comparison.comparisons[0]?.baseline_values ?? {}).length || 1;
  const groupedMetrics = [
    {
      title: 'Maintenance outcomes',
      description: 'How much high-priority and critical work the plan clears.',
      keys: ['critical_tasks_completed', 'priority_score_completion_pct', 'deferred_critical_tasks'],
    },
    {
      title: 'Possession efficiency',
      description: 'How the plan uses available track time and block capacity.',
      keys: ['track_availability_pct', 'deferred_risk_pct', 'total_block_hours', 'average_time_utilization_pct', 'average_block_utilization_pct'],
    },
    {
      title: 'Coordination and disruption',
      description: 'The operational trade-offs created by coordinated work.',
      keys: ['multi_department_clubbed_blocks_count', 'train_conflicts_count'],
    },
  ];

  return (
    <Page>
      <PageHeader
        eyebrow="Evidence workspace"
        title="Plan comparison"
        subtitle="IBPS against the best of three greedy baselines on each measure, on the active synthetic dataset."
        right={<SystemIndicators />}
      />

      <section className="comparison-hero">
        <div>
          <span className="section-kicker">Decision summary</span>
          <h2>What changes when departments plan together?</h2>
          <p>
            Three greedy first-fit baselines (siloed departments, global priority-first, department round-robin) follow the same hard rules; on every measure IBPS is compared with whichever baseline does best on it. IBPS evaluates the same synthetic workbank against shared corridor, possession, crew, safety, train, and precedence constraints.
          </p>
        </div>
        <div className="comparison-score">
          <span className="metric-label">Favorable measures</span>
          <strong>{favorable.length}<small> / {comparison.comparisons.length}</small></strong>
          <span className="comparison-score-note">based on the direction of improvement for each KPI</span>
        </div>
      </section>

      <div className="comparison-meta-grid">
        <Card className="comparison-plan-card baseline-card">
          <div className="plan-card-topline"><span className="plan-dot baseline-dot" /> Reference case</div>
          <h3>Best of {baselineCount} greedy baselines</h3>
          <p>On each measure, the best value of the {baselineCount} first-fit baselines (hover a value to see which one supplied it). The stored plan below is the siloed departments baseline.</p>
          <div className="plan-id mono">{comparison.baseline_plan_id}</div>
        </Card>
        <Card className="comparison-plan-card ibps-card">
          <div className="plan-card-topline"><span className="plan-dot ibps-dot" /> Recommended case</div>
          <h3>Integrated IBPS plan</h3>
          <p>CP-SAT optimization across the full corridor planning horizon.</p>
          <div className="plan-id mono">{comparison.optimized_plan_id}</div>
        </Card>
        <Card className="comparison-verdict-card">
          <div className="plan-card-topline"><InfoIcon size={14} /> How to read this</div>
          <p>Green means the metric moved in its intended direction (a fall counts as an improvement for lower-is-better measures). Amber means IBPS is worse than the best baseline on that measure. % measures change in percentage points (pts).</p>
          <div className="verdict-footnote"><CheckCircle2 size={14} /> Human approval remains required</div>
        </Card>
      </div>

      <Card className="comparison-matrix-card">
        <CardHeader title="Full KPI comparison" sub="Every metric returned by the planning service: the best of the baselines on it (the one that supplied it is named under the value), IBPS, the change (percentage points for % measures) and, for counts and hours, the relative change." />
        <div className="comparison-table-wrap">
          <table className="comparison-table">
            <thead>
              <tr>
                <th>Measure</th>
                <th>Best of {baselineCount} baselines</th>
                <th>IBPS</th>
                <th>Change</th>
                <th>Relative change</th>
                <th>Assessment</th>
              </tr>
            </thead>
            <tbody>
              {groupedMetrics.map((group) => (
                <React.Fragment key={group.title}>
                  <tr className="comparison-group-row"><td colSpan={6}><strong>{group.title}</strong><span>{group.description}</span></td></tr>
                  {group.keys.map((key) => {
                    const metric = comparison.comparisons.find((item) => item.metric_name === key);
                    return metric ? <ComparisonMetricRow key={metric.metric_name} metric={metric} /> : null;
                  })}
                </React.Fragment>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Card>
        <CardHeader
          title="Track time against work done (synthetic benchmark results)"
          sub="Each IBPS point is one work-slack level: how much priority value IBPS may give up to free whole blocks. Squares are the three greedy baselines; the diamond is IBPS with at least the best baseline's work and the fewest block-hours. From the committed benchmark, not the active dataset."
        />
        {tradeoff.loading ? (
          <Loader label="Loading benchmark trade-off..." />
        ) : tradeoff.data ? (
          <TradeoffChart data={tradeoff.data} />
        ) : (
          <EmptyState label="Benchmark trade-off unavailable." detail={tradeoff.error ?? undefined} />
        )}
      </Card>

      <div className="comparison-lower-grid">
        <Card>
          <CardHeader title="Where IBPS leads" sub={`${favorable.length} measures improved in their intended direction`} />
          <div className="comparison-signal-list">
            {favorable.map((metric) => (
              <div className="comparison-signal positive" key={metric.metric_name}>
                <TrendingUp size={16} />
                <div><strong>{metric.display_name}</strong><span title={baselineValuesTitle(metric)}>{formatMetric(metric.optimized_value, metric.unit)} versus {formatMetric(metric.baseline_value, metric.unit)}, {baselineLabel(metric)} ({baselineName(metric.baseline_name)})</span></div>
                <b>{formatChange(metric)}</b>
              </div>
            ))}
          </div>
        </Card>
        <Card>
          <CardHeader title="Trade-offs to review" sub={`${unfavorable.length} measures need operational interpretation`} />
          <div className="comparison-signal-list">
            {unfavorable.length === 0 ? <EmptyState label="No adverse movement detected in this comparison." /> : unfavorable.map((metric) => (
              <div className="comparison-signal caution" key={metric.metric_name}>
                <TrendingDown size={16} />
                <div><strong>{metric.display_name}</strong><span title={baselineValuesTitle(metric)}>{formatMetric(metric.optimized_value, metric.unit)} versus {formatMetric(metric.baseline_value, metric.unit)}, {baselineLabel(metric)} ({baselineName(metric.baseline_name)})</span></div>
                <b>{formatChange(metric)}</b>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <Card className="comparison-method-card">
        <div className="method-icon"><InfoIcon size={18} /></div>
        <div>
          <h3>What this comparison does and does not claim</h3>
          <p>This is a transparent simulation against the strongest of three greedy baselines on the active dataset. It shows how the optimizer behaves on the active dataset; it is not a measured claim about live Indian Railways performance.</p>
        </div>
      </Card>
    </Page>
  );
}

function ComparisonMetricRow({ metric }: { metric: MetricDetail }) {
  const tone = changeTone(metric);
  const relative = formatRelativeChange(metric);
  return (
    <tr data-metric={metric.metric_name}>
      <td title={metric.formula ?? undefined}>
        <strong>{metric.display_name}</strong>
        <span className="metric-subtext">{metric.higher_is_better ? 'Higher is better' : 'Lower is better'}</span>
        {metric.formula && <span className="metric-formula">= {metric.formula}</span>}
      </td>
      <td className="mono" title={baselineValuesTitle(metric)}>
        {formatMetric(metric.baseline_value, metric.unit)}
        <span className="metric-subtext">{baselineName(metric.baseline_name)}</span>
      </td>
      <td className="mono ibps-value">{formatMetric(metric.optimized_value, metric.unit)}</td>
      <td className={`mono movement change-${tone}`} data-tone={tone}>{tone === 'neutral' ? 'No change' : formatChange(metric)}</td>
      <td className={`mono movement change-${tone}`}>{relative ?? 'n/a (pts)'}</td>
      <td><span className={`assessment ${tone === 'neutral' ? 'assessment-stable' : tone === 'positive' ? 'assessment-positive' : 'assessment-caution'}`}>{tone === 'neutral' ? 'Stable' : tone === 'positive' ? 'Favorable' : 'Review trade-off'}</span></td>
    </tr>
  );
}
