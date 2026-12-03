import React from 'react';
import { CheckCircle2, Info as InfoIcon, TrendingDown, TrendingUp } from 'lucide-react';
import { fetchTradeoff } from '../api/benchmark';
import { fetchPlanComparison } from '../api/plans';
import type { MetricDetail } from '../api/types';
import { Page, PageHeader } from '../components/layout';
import TradeoffChart from '../components/TradeoffChart';
import { Card, CardHeader, EmptyState, ErrorState, Loader, SystemIndicators } from '../components/ui';
import { useAsync } from '../hooks/useAsync';
import { formatMetric, formatRelative } from '../lib/format';
import { BASELINE_SHORT_NAMES, baselineValuesTitle } from '../lib/metrics';

export default function ComparisonPage() {
  const state = useAsync(fetchPlanComparison);
  const tradeoff = useAsync(fetchTradeoff);

  if (state.loading) return <Loader label="Loading plan comparison evidence..." />;
  if (state.error || !state.data) return <ErrorState message={state.error ?? 'Plan comparison unavailable'} />;

  const comparison = state.data;
  const favorable = comparison.comparisons.filter((metric) => (
    metric.higher_is_better ? metric.delta > 0 : metric.delta < 0
  ));
  const unfavorable = comparison.comparisons.filter((metric) => (
    metric.higher_is_better ? metric.delta < 0 : metric.delta > 0
  ));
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
        subtitle="A transparent baseline comparison of fragmented departmental scheduling versus the integrated IBPS recommendation."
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
          <h3>Strongest greedy baseline</h3>
          <p>Best of {comparison.baselines.length || 1} first-fit baselines on each measure; the stored plan below is the siloed one.</p>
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
          <p>Green means the metric moved in its intended direction. Amber means the improvement came with an operational trade-off worth reviewing.</p>
          <div className="verdict-footnote"><CheckCircle2 size={14} /> Human approval remains required</div>
        </Card>
      </div>

      <Card className="comparison-matrix-card">
        <CardHeader title="Full KPI comparison" sub="Every metric returned by the planning service, with the strongest baseline's value (named under it), IBPS value, absolute movement, and relative change." />
        <div className="comparison-table-wrap">
          <table className="comparison-table">
            <thead>
              <tr>
                <th>Measure</th>
                <th>Strongest baseline</th>
                <th>IBPS</th>
                <th>Movement</th>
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
          sub="Each IBPS point is one work-slack level: how much priority value IBPS may give up to free whole blocks. Squares are the three greedy baselines. From the committed benchmark, not the active dataset."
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
                <div><strong>{metric.display_name}</strong><span>{formatMetric(metric.optimized_value, metric.unit)} versus {formatMetric(metric.baseline_value, metric.unit)} baseline</span></div>
                <b>{formatRelative(metric.percentage_change)}</b>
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
                <div><strong>{metric.display_name}</strong><span>{formatMetric(metric.optimized_value, metric.unit)} versus {formatMetric(metric.baseline_value, metric.unit)} baseline</span></div>
                <b>{formatRelative(metric.percentage_change)}</b>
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
  const unchanged = metric.delta === 0;
  const favorable = !unchanged && (metric.higher_is_better ? metric.delta > 0 : metric.delta < 0);
  const movement = metric.delta === 0 ? 'No movement' : `${metric.delta > 0 ? '+' : ''}${formatMetric(metric.delta, metric.unit)}`;
  return (
    <tr data-metric={metric.metric_name}>
      <td title={metric.formula ?? undefined}>
        <strong>{metric.display_name}</strong>
        <span className="metric-subtext">{metric.higher_is_better ? 'Higher is better' : 'Lower is better'}</span>
        {metric.formula && <span className="metric-formula">= {metric.formula}</span>}
      </td>
      <td className="mono" title={baselineValuesTitle(metric)}>
        {formatMetric(metric.baseline_value, metric.unit)}
        {metric.baseline_name && <span className="metric-subtext">{BASELINE_SHORT_NAMES[metric.baseline_name] ?? metric.baseline_name}</span>}
      </td>
      <td className="mono ibps-value">{formatMetric(metric.optimized_value, metric.unit)}</td>
      <td className={`mono movement ${favorable ? 'positive-text' : 'caution-text'}`}>{movement}</td>
      <td className={`mono movement ${favorable ? 'positive-text' : 'caution-text'}`}>{formatRelative(metric.percentage_change)}</td>
      <td><span className={`assessment ${unchanged ? 'assessment-stable' : favorable ? 'assessment-positive' : 'assessment-caution'}`}>{unchanged ? 'Stable' : favorable ? 'Favorable' : 'Review trade-off'}</span></td>
    </tr>
  );
}
