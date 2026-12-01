import { useNavigate } from 'react-router-dom';
import { fetchDiagnostics } from '../api/diagnostics';
import { Page, PageHeader, SummaryRow } from '../components/layout';
import { Card, CardHeader, DeptBadge, ErrorState, LabeledBarList, Loader, MetricStrip, SystemIndicators } from '../components/ui';
import { useAsync } from '../hooks/useAsync';
import { formatUnscheduledReason, humanizePruneReason, titleStatus } from '../lib/labels';

export default function DiagnosticsPage() {
  const navigate = useNavigate();
  const state = useAsync(fetchDiagnostics);

  if (state.loading) return <Loader label="Loading solver diagnostics..." />;
  if (state.error || !state.data) return <ErrorState message={state.error ?? 'Diagnostics unavailable'} />;

  const diagnostics = state.data;

  const status = diagnostics.solver_status ?? 'UNKNOWN';
  const hasSolution = status === 'OPTIMAL' || status === 'FEASIBLE';
  const gap = diagnostics.optimality_gap_pct;
  const wallTime = diagnostics.wall_time_seconds ?? diagnostics.solver_wall_time_seconds;
  const items = [
    { label: 'Optimization Status', value: titleStatus(status), tone: status === 'OPTIMAL' ? ('success' as const) : ('warning' as const) },
    { label: 'Optimality Gap', value: gap == null ? 'NA' : `${gap.toFixed(2)}%`, tone: gap === 0 ? ('success' as const) : ('default' as const) },
    { label: 'Hard Constraints', value: hasSolution ? 'Satisfied' : 'No solution' },
    { label: 'Candidate Pairs', value: diagnostics.total_candidate_pairs },
    { label: 'Wall Time', value: `${wallTime.toFixed(2)}s` },
  ];
  const timingDetail = [
    diagnostics.model_build_seconds != null ? `model build ${diagnostics.model_build_seconds.toFixed(3)}s` : null,
    `CP-SAT ${diagnostics.solver_wall_time_seconds.toFixed(2)}s`,
    diagnostics.num_search_workers != null ? `${diagnostics.num_search_workers} worker${diagnostics.num_search_workers === 1 ? '' : 's'}` : null,
    diagnostics.time_limit_seconds != null ? `${diagnostics.time_limit_seconds.toFixed(0)}s first-pass limit` : null,
  ].filter(Boolean).join(' · ');

  return (
    <Page>
      <PageHeader
        eyebrow="Explainability and Audit"
        title="Diagnostics"
        subtitle="Solver status, candidate pruning, objective terms, and unscheduled task reasons"
        right={<SystemIndicators />}
      />

      <MetricStrip items={items} />

      <Card>
        <CardHeader
          title="Objective Function Contributions"
          sub="Primary objective decomposition and penalty terms"
          right={
            <button className="secondary-action" type="button" style={{ height: 28, fontSize: 11 }} onClick={() => navigate('/planning')}>
              View Full Breakdown on Planning Page →
            </button>
          }
        />
        <div className="explain-text">
          Objective Score: <strong>{diagnostics.objective_value != null ? diagnostics.objective_value.toLocaleString(undefined, { maximumFractionDigits: 0 }) : 'NA'}</strong>
          {gap != null && <> ({gap === 0 ? 'proven optimal' : `within ${gap.toFixed(2)}% of the proven bound`})</>}
          {' '}— Solver objective decomposition terms and profile parameters are managed on the Planning page.
        </div>
        <div className="explain-text dim tiny">Timing: {timingDetail}</div>
      </Card>

      <div className="two-col">
        <Card>
          <CardHeader title="Candidate Pairs Analysis" sub="Feasible vs pruned task-block opportunities" />
          <div className="summary-list">
            <SummaryRow label="Feasible candidate pairs" value={diagnostics.feasible_pairs_count} detail="Passed spatial, temporal, safety, and operational checks" />
            <SummaryRow label="Pruned candidate pairs" value={diagnostics.rejected_pairs_count} detail="Rejected during candidate model evaluation" />
            <SummaryRow label="Blocks selected" value={diagnostics.blocks_used_count} detail="Possession windows selected in final plan" />
          </div>
        </Card>
        <Card>
          <CardHeader title="Pruning Reasons Tally" sub="Candidate model rejection reasons" />
          <LabeledBarList values={diagnostics.rejected_reasons_tally} humanize={humanizePruneReason} />
        </Card>
      </div>

      <div className="two-col">
        <Card>
          <CardHeader title="Department Coordination by Block" sub="Departments participating in joint blocks" />
          <div className="summary-list">
            {Object.entries(diagnostics.department_combinations_by_block).map(([block, depts]) => (
              <div className="summary-row" key={block}>
                <span className="mono strong">{block}</span>
                <div className="dept-stack">{depts.map((dept) => <DeptBadge key={dept} dept={dept} />)}</div>
              </div>
            ))}
          </div>
        </Card>
        <Card>
          <CardHeader title="Human-in-the-Loop Safeguards" sub="Operational boundaries" />
          <div className="explain-text">
            {diagnostics.human_in_the_loop_positioning}
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader title="Unscheduled Task Diagnostics" sub="Why lower-priority tasks were not scheduled" />
        <div className="unscheduled-grid">
          {Object.entries(diagnostics.unscheduled_tasks_diagnostics).map(([taskId, reasons]) => {
            const formatted = formatUnscheduledReason(reasons[0] ?? '');
            return (
              <div className="unscheduled-card" key={taskId}>
                <div className="mono strong">{taskId}</div>
                <p>
                  {formatted.text}{' '}
                  {formatted.blocks.length > 0 && (
                    <span className="mono bold">({formatted.blocks.join(', ')})</span>
                  )}
                </p>
              </div>
            );
          })}
        </div>
      </Card>
    </Page>
  );
}
