import { fetchBlocks } from '../api/blocks';
import { fetchDashboard, fetchHealth } from '../api/dashboard';
import { fetchPlanComparison } from '../api/plans';
import { fetchTasks } from '../api/tasks';
import { MetricComparisonStrip } from '../components/MetricComparisonStrip';
import { Page, PageHeader, SummaryRow } from '../components/layout';
import { Card, CardHeader, DeptBadge, ErrorState, HeroMetric, InsightList, Loader, MetricStrip, PriorityBadge, StatusBadge, SystemIndicators, UtilBar } from '../components/ui';
import { useAsync } from '../hooks/useAsync';
import { formatDateTime, formatHorizon, formatTime } from '../lib/format';
import { humanizeDefect } from '../lib/labels';
import { buildInsights, changeVsBaseline, DEFERRED_RISK_FORMULA, getMetricItem, mergeMetrics, metricValue, TRACK_AVAILABILITY_FORMULA } from '../lib/metrics';

export default function DashboardPage() {
  const state = useAsync(() =>
    Promise.all([fetchDashboard(), fetchHealth(), fetchTasks(), fetchBlocks(), fetchPlanComparison()]).then(
      ([dashboard, health, tasks, blocks, comparison]) => ({ dashboard, health, tasks, blocks, comparison }),
    ),
  );

  if (state.loading) return <Loader label="Loading operational situation..." />;
  if (state.error || !state.data) return <ErrorState message={state.error ?? 'Dashboard data unavailable'} />;

  const { dashboard, health, tasks, blocks, comparison } = state.data;
  const criticalTasks = [...tasks]
    .sort((a, b) => (b.priority_score ?? 0) - (a.priority_score ?? 0))
    .slice(0, 7);
  const upcomingBlocks = [...blocks]
    .sort((a, b) => new Date(a.start_time).getTime() - new Date(b.start_time).getTime())
    .slice(0, 6);

  const metrics = mergeMetrics(dashboard.metrics_summary, comparison.comparisons);
  const trackAvail = metrics.find((m) => m.metric_name === 'track_availability_pct');
  const deferredRisk = metrics.find((m) => m.metric_name === 'deferred_risk_pct');
  const blockHours = metrics.find((m) => m.metric_name === 'total_block_hours');
  const trackChange = trackAvail && changeVsBaseline(trackAvail);
  const riskChange = deferredRisk && changeVsBaseline(deferredRisk);
  const hoursChange = blockHours && changeVsBaseline(blockHours);
  const trainDisruptions = metricValue(comparison.optimized_metrics, 'train_conflicts_count', 'train_conflict_count');

  const secondaryMetricItems = [
    getMetricItem(metrics, 'priority_score_completion_pct', 'Priority Fulfilled'),
    getMetricItem(metrics, 'multi_department_clubbed_blocks_count', 'Coordinated Blocks'),
    getMetricItem(metrics, 'critical_tasks_completed', 'Critical Defects Cleared'),
    getMetricItem(metrics, 'average_time_utilization_pct', 'Block Time Utilization'),
    {
      label: 'Train Disruptions',
      value: trainDisruptions,
      unit: 'conflicts',
      tone: trainDisruptions > 0 ? ('danger' as const) : ('default' as const),
    },
  ];

  return (
    <Page>
      <PageHeader
        eyebrow="Integrated Block Planning System"
        title="Overview"
        subtitle="Operational situation and high-priority maintenance block performance"
        right={<SystemIndicators dataset={dashboard.active_dataset} status={health.status} badge={dashboard.data_badge} />}
      />

      <div className="two-col wide-left">
        <div>
          <div title={trackAvail?.formula ?? TRACK_AVAILABILITY_FORMULA}>
            <HeroMetric
              label="Track Availability"
              value={trackAvail ? trackAvail.optimized_value.toFixed(2) : 'NA'}
              unit={trackAvail ? '%' : undefined}
              caption={trackChange ? trackChange.text : 'Generate a plan to measure availability'}
              captionTone={trackChange?.tone}
              captionTitle={trackChange?.title}
            />
            <p className="metric-formula">{trackAvail?.formula ?? TRACK_AVAILABILITY_FORMULA}</p>
          </div>
          <div title={deferredRisk?.formula ?? DEFERRED_RISK_FORMULA} style={{ marginTop: 16 }}>
            <HeroMetric
              label="Deferred Maintenance Risk"
              value={deferredRisk ? deferredRisk.optimized_value.toFixed(1) : 'NA'}
              unit={deferredRisk ? '%' : undefined}
              caption={riskChange ? `${riskChange.text}, lower is better` : 'Generate a plan to measure deferred risk'}
              captionTone={riskChange?.tone}
              captionTitle={riskChange?.title}
            />
            <p className="metric-formula">{deferredRisk?.formula ?? DEFERRED_RISK_FORMULA}</p>
          </div>
        </div>
        <div style={{ alignSelf: 'end' }}>
          <MetricStrip items={secondaryMetricItems} />
        </div>
      </div>

      <div className="two-col wide-left">
        <Card>
          <CardHeader title="Headline Plan Comparison" sub="IBPS against the best of three greedy baselines on each measure (hover a row to see which baseline); synthetic data" />
          <MetricComparisonStrip comparisons={comparison.comparisons} />
        </Card>
        <Card>
          <CardHeader title="Operating Summary" sub={`Planning horizon: ${formatHorizon(dashboard.last_plan_generated_at)}`} />
          <div className="summary-list">
            <SummaryRow label="Maintenance tasks" value={dashboard.tasks.total} detail={`${dashboard.tasks.scheduled_optimized} scheduled by IBPS`} />
            <SummaryRow label="Critical tasks" value={dashboard.tasks.critical} detail="CRITICAL priority band or CRITICAL severity (same rule as Critical Defects Cleared)" />
            <SummaryRow label="High priority tasks" value={dashboard.tasks.high} detail="HIGH priority band, not critical" />
            <SummaryRow label="Available blocks" value={dashboard.blocks.available} detail={`${dashboard.blocks.used_optimized} used in optimized plan`} />
            <SummaryRow
              label="Possession hours"
              value={`${dashboard.blocks.total_possession_hours_optimized.toFixed(1)} hrs`}
              detail={hoursChange ? `${hoursChange.text}, lower is better` : 'Generate a plan to compare possession hours'}
              detailTone={hoursChange?.tone}
              title={hoursChange?.title}
            />
          </div>
        </Card>
      </div>

      <div className="two-col">
        <Card>
          <CardHeader title="Highest Priority Tasks" sub="Sorted by priority score" />
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Task ID</th>
                  <th>Dept</th>
                  <th>Activity / Defect</th>
                  <th>Corridor</th>
                  <th>Priority</th>
                  <th>Status</th>
                  <th>Assigned Block</th>
                </tr>
              </thead>
              <tbody>
                {criticalTasks.map((task) => (
                  <tr key={task.task_id}>
                    <td className="mono">{task.task_id}</td>
                    <td><DeptBadge dept={task.department} /></td>
                    <td>
                      <div>{humanizeDefect(task.defect_type)}</div>
                      <div className="dim tiny">{task.asset_id} | {task.location}</div>
                    </td>
                    <td className="mono">{task.corridor_id}</td>
                    <td><PriorityBadge band={task.priority_band} /></td>
                    <td><StatusBadge status={task.status} /></td>
                    <td className="mono dim">{task.scheduled_block_id ?? 'Unassigned'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
        <Card>
          <CardHeader title="Upcoming Block Windows" sub="Optimized possession windows" />
          <div className="summary-list">
            {upcomingBlocks.map((block) => (
              <div className="summary-row" key={block.block_id}>
                <div>
                  <div className="mono strong">{block.block_id}</div>
                  <div className="dim">{block.corridor_id} | {formatDateTime(block.start_time)}-{formatTime(block.end_time)}</div>
                  <div className="dept-stack" style={{ marginTop: 4 }}>
                    {block.assigned_departments.map((dept) => <DeptBadge key={dept} dept={dept} />)}
                  </div>
                </div>
                <div style={{ textAlign: 'right' }}>
                  <UtilBar pct={block.slot_utilization_pct} />
                  <div className="dim tiny" style={{ marginTop: 4 }}>
                    {block.scheduled_tasks_count} tasks {block.train_disruption_cost > 0 ? `| train cost ${block.train_disruption_cost.toFixed(0)}` : ''}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader title="Operational Insight" sub="Generated from solver optimization outputs" />
        <InsightList items={buildInsights(comparison, dashboard)} />
      </Card>
    </Page>
  );
}
