import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { Download, Play, RefreshCcw } from 'lucide-react';
import { getPlanExportJsonUrl, getRollingBlockProgrammeUrl, getSpecificPlanScheduleCsvUrl } from '../api/ingestion';
import { fetchLatestPlan, fetchPlanComparison, generateBaseline, generateOptimized } from '../api/plans';
import type { PlanHorizon, WorkFloor } from '../api/plans';
import type { PlanComparisonResponse, PlanResponse } from '../api/types';
import { profileOfPlan } from '../lib/planProfile';
import { PLANNER_ONLY_HINT, useAuth } from '../auth/context';
import { PlanReviewPanel } from '../components/PlanReview';
import { ReadOnlyNotice } from '../components/ReadOnlyNotice';
import { Page, PageHeader, Select, SummaryRow } from '../components/layout';
import { Card, CardHeader, EmptyState, LabeledBarList, Loader, MetricStrip, SystemIndicators } from '../components/ui';
import { formatDateTime } from '../lib/format';
import { DEFERRED_RISK_FORMULA, metricValue, TRACK_AVAILABILITY_FORMULA } from '../lib/metrics';

// recharts is large; load it only when the comparison chart is actually shown.
const MetricComparisonChart = lazy(() => import('../components/MetricComparisonChart'));

const HORIZON_DAYS: Record<PlanHorizon, number> = { WEEKLY: 7, MONTHLY: 30 };
/** Work slack levels the planner can choose (the benchmark's trade-off levels). */
const WORK_SLACK_CHOICES = [0, 1, 3, 5];

const workSlackHint = (pct: number) =>
  `Allow IBPS to skip up to ${pct}% of priority value to free whole blocks.`;

const SAME_WORK_LABEL = "Match greedy's work, use least track";
const SAME_WORK_HINT =
  'Runs the three greedy planners first, then finds the plan with the fewest block-hours that still does at least '
  + 'the best of them: as many critical tasks, at least as much priority-weighted work, and every critical task all '
  + 'three schedule. Work slack does not apply.';

export default function PlanningPage() {
  const { canSolve, isGuest, guestLimits } = useAuth();
  const [horizon, setHorizon] = useState<PlanHorizon>('WEEKLY');
  const [profile, setProfile] = useState('balanced');
  const [mode, setMode] = useState<'full' | 'rolling'>('full');
  const [freezeDays, setFreezeDays] = useState(2);
  const [workSlack, setWorkSlack] = useState(0);
  const [workFloor, setWorkFloor] = useState<WorkFloor>('none');
  // The latest plan's profile and work target are loaded on mount; if the user picks either
  // before that load answers, their choice wins (the load must not reset it).
  const userChoseSettings = useRef(false);
  const effectiveProfile = isGuest ? 'fixed_windows' : profile;
  // Same-work mode needs an objective, so it is not offered with Pure Feasibility.
  const sameWork = workFloor === 'best_baseline' && effectiveProfile !== 'pure_csp';
  const floor: WorkFloor = sameWork ? 'best_baseline' : 'none';
  const slack = sameWork ? 0 : workSlack;
  const [baseline, setBaseline] = useState<PlanResponse | null>(null);
  const [optimized, setOptimized] = useState<PlanResponse | null>(null);
  const [comparison, setComparison] = useState<PlanComparisonResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.allSettled([fetchLatestPlan('baseline'), fetchLatestPlan('optimized'), fetchPlanComparison()]).then((results) => {
      if (results[0].status === 'fulfilled') setBaseline(results[0].value);
      if (results[1].status === 'fulfilled') {
        setOptimized(results[1].value);
        if (!userChoseSettings.current) {
          setProfile(profileOfPlan(results[1].value));
          setWorkFloor(results[1].value.work_floor === 'best_baseline' ? 'best_baseline' : 'none');
        }
      }
      if (results[2].status === 'fulfilled') setComparison(results[2].value);
    });
  }, []);

  // Review actions change the plan (moves recompute its metrics; re-optimise makes a new
  // active version), so refresh the comparison too.
  const handleReviewChange = (plan: PlanResponse) => {
    setOptimized(plan);
    fetchPlanComparison().then(setComparison).catch(() => undefined);
  };

  const generate = async () => {
    setLoading(true);
    setError(null);
    try {
      if (mode === 'rolling') {
        // Rolling re-plan: the latest APPROVED plan's first days stay frozen; the baseline is kept.
        const optPlan = await generateOptimized({
          horizon, objective_profile: profile, rolling: true, freeze_days: freezeDays, work_slack_pct: slack,
          work_floor: floor,
        });
        setOptimized(optPlan);
        setComparison(await fetchPlanComparison());
        return;
      }
      const [basePlan, optPlan] = await Promise.all([
        generateBaseline(horizon),
        // Guests always solve with fixed_windows (the server enforces it too).
        generateOptimized({ horizon, objective_profile: effectiveProfile, work_slack_pct: slack, work_floor: floor }),
      ]);
      const compare = await fetchPlanComparison();
      setBaseline(basePlan);
      setOptimized(optPlan);
      setComparison(compare);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <Page>
      <PageHeader
        eyebrow="Plan Generation"
        title="Planning"
        subtitle="Compare fragmented departmental planning with coordinated CP-SAT optimization"
        right={<SystemIndicators />}
      />
      {!canSolve && <ReadOnlyNotice what="generate plans" />}
      {isGuest && (
        <div className="alert-box" style={{ marginBottom: 16 }} data-testid="guest-planning-note">
          Guest mode: plans use the Fixed Windows profile (the benchmark&apos;s setting)
          {guestLimits.guest_solve_time_limit_seconds ? `, each solve is capped at ${guestLimits.guest_solve_time_limit_seconds} s` : ''}
          {guestLimits.guest_solve_limit && guestLimits.guest_solve_window_seconds
            ? ` and you can run ${guestLimits.guest_solve_limit} solves every ${Math.round(guestLimits.guest_solve_window_seconds / 60)} minutes`
            : ''}
          . Your plans are not saved; approving needs a planner login.
        </div>
      )}
      <div className="two-col">
        <Card>
          <CardHeader title="Planning Options" sub="Parameters exposed by the backend API" />
          <div className="form-grid">
            <Select
              label="Planning Horizon"
              value={horizon}
              options={[
                { label: 'Weekly Horizon (7 days)', value: 'WEEKLY' },
                { label: 'Monthly Horizon (30 days)', value: 'MONTHLY' },
              ]}
              onChange={(value) => {
                const next = value as PlanHorizon;
                setHorizon(next);
                setFreezeDays((days) => Math.min(days, HORIZON_DAYS[next]));
              }}
            />
            <Select
              label="Planning Mode"
              value={mode}
              options={[
                { label: 'Full Plan (whole horizon)', value: 'full' },
                // Rolling re-plans start from an approved plan, and only planners approve.
                ...(isGuest ? [] : [{ label: 'Rolling Re-plan (freeze approved plan)', value: 'rolling' }]),
              ]}
              onChange={(value) => setMode(value as 'full' | 'rolling')}
            />
            {mode === 'rolling' && (
              <label className="field">
                <span>Frozen Days (from plan start)</span>
                <input
                  type="number"
                  min={0}
                  max={HORIZON_DAYS[horizon]}
                  value={freezeDays}
                  onChange={(event) => {
                    const days = Math.round(Number(event.target.value));
                    setFreezeDays(Number.isFinite(days) ? Math.max(0, Math.min(HORIZON_DAYS[horizon], days)) : 0);
                  }}
                />
              </label>
            )}
            <Select
              label="Objective Profile"
              value={isGuest ? 'fixed_windows' : profile}
              disabled={isGuest}
              options={[
                { label: 'Balanced Optimization', value: 'balanced' },
                { label: 'High Safety Priority', value: 'high_safety' },
                { label: 'High Traffic Penalty', value: 'high_traffic_penalty' },
                { label: 'Pure Feasibility (CSP)', value: 'pure_csp' },
                // Whole block windows, balanced weights: the setting results/benchmark.md uses (docs/DEMO_SCRIPT.md).
                { label: 'Fixed Windows (benchmark settings)', value: 'fixed_windows' },
              ]}
              onChange={(value) => {
                userChoseSettings.current = true;
                setProfile(value);
              }}
            />
            <Select
              label="Work Target"
              value={floor}
              disabled={effectiveProfile === 'pure_csp'}
              options={[
                { label: 'Best weighted plan (default)', value: 'none' },
                { label: SAME_WORK_LABEL, value: 'best_baseline' },
              ]}
              onChange={(value) => {
                userChoseSettings.current = true;
                setWorkFloor(value as WorkFloor);
              }}
            />
            <Select
              label="Work Slack (work IBPS may give up to save track time)"
              value={String(slack)}
              disabled={sameWork}
              options={WORK_SLACK_CHOICES.map((pct) => ({
                label: pct === 0 ? '0% (give up nothing, default)' : `${pct}%`,
                value: String(pct),
              }))}
              onChange={(value) => setWorkSlack(Number(value))}
            />
            <button
              className="primary-action"
              type="button"
              onClick={generate}
              disabled={loading || !canSolve}
              title={canSolve ? undefined : PLANNER_ONLY_HINT}
            >
              {loading ? <RefreshCcw size={15} className="spin" /> : <Play size={15} />}
              {mode === 'rolling' ? 'Roll Approved Plan' : 'Generate Plan'}
            </button>
          </div>
          <p className="dim" style={{ marginTop: 10 }} data-testid="work-slack-hint">
            {sameWork ? SAME_WORK_HINT : workSlackHint(workSlack)}
          </p>
          <p className="dim" style={{ marginTop: 6 }}>
            {mode === 'rolling'
              ? `Blocks starting in the first ${freezeDays} day(s) of the latest approved plan stay exactly as approved; the rest of the ${HORIZON_DAYS[horizon]}-day horizon is re-optimised into a new draft.`
              : `Only blocks inside the ${HORIZON_DAYS[horizon]}-day horizon from the plan start are used; tasks that cannot start before it ends wait for a later plan.`}
          </p>
          {error && <div className="state-shell">{error}</div>}
        </Card>
        <Card>
          <CardHeader title="Planning Methodology" sub="Decision support positioning" />
          <div className="summary-list">
            <div className="summary-row">
              <div>
                <label>Siloed Departments Baseline</label>
                <p>First-fit scheduling by each department in turn (Engineering, then S&amp;T, then TRD) without clubbing; the stored and exported baseline plan. The comparison below uses the best of three greedy baselines on each measure.</p>
              </div>
            </div>
            <div className="summary-row">
              <div>
                <label>IBPS Coordinated CP-SAT Optimization</label>
                <p>Multi-objective constraint optimization balancing tasks, trains, crews, and safety checks</p>
              </div>
            </div>
          </div>
        </Card>
      </div>

      <div className="two-col wide-left">
        <PlanCard title="Siloed Departments Baseline Plan" plan={baseline} />
        <PlanCard title="IBPS Optimized Plan" plan={optimized} rollingBlockProgramme />
      </div>

      <PlanReviewPanel plan={optimized} onPlanChange={handleReviewChange} />

      {comparison && (
        <Card>
          <CardHeader title="Plan Comparison Analysis" sub={`Best of ${comparison.baselines.length || 1} baselines on each measure vs ${comparison.optimized_plan_id}${comparison.baseline_possessions === 'trimmed' ? ' (baseline possessions trimmed to their tasks, as flexible timing does)' : ''}`} />
          <Suspense fallback={<Loader label="Loading chart..." />}>
            <MetricComparisonChart comparisons={comparison.comparisons} />
          </Suspense>
        </Card>
      )}
    </Page>
  );
}

/** Same-work plans: the mode, and block-hours against the best greedy baseline. */
function sameWorkItems(plan: PlanResponse) {
  const best = plan.objective_breakdown?.best_baseline_block_hours;
  const items: { label: string; value: string; tone?: 'success' | 'default' }[] = [{ label: 'Work Target', value: 'Same work, least track' }];
  if (best != null && (plan.solver_status === 'OPTIMAL' || plan.solver_status === 'FEASIBLE')) {
    const freed = best - plan.metrics.total_block_hours;
    items.push({
      label: 'Track Freed vs Best Greedy',
      value: `${freed >= 0 ? '' : '-'}${Math.abs(freed).toFixed(1)} h (${plan.metrics.total_block_hours.toFixed(1)} h vs ${best.toFixed(1)} h)`,
      tone: freed > 0 ? 'success' : 'default',
    });
  }
  return items;
}

function PlanCard({ title, plan, rollingBlockProgramme = false }: { title: string; plan: PlanResponse | null; rollingBlockProgramme?: boolean }) {
  if (!plan) {
    return (
      <Card>
        <CardHeader title={title} sub="No plan loaded" />
        <EmptyState label="Generate or load a plan to view results." />
      </Card>
    );
  }

  const items = [
    { label: 'Status', value: plan.solver_status, tone: plan.solver_status === 'OPTIMAL' ? ('success' as const) : ('default' as const) },
    {
      label: 'Review',
      value: plan.status,
      tone: plan.status === 'APPROVED' ? ('success' as const) : plan.status === 'REJECTED' ? ('danger' as const) : ('default' as const),
    },
    { label: 'Objective Score', value: plan.objective_value?.toFixed(0) ?? 'NA' },
    ...(plan.plan_type === 'optimized' ? [{ label: 'Work Slack', value: `${plan.work_slack_pct ?? 0}%` }] : []),
    ...(plan.work_floor === 'best_baseline' ? sameWorkItems(plan) : []),
    { label: 'Scheduled Tasks', value: plan.scheduled_tasks_count },
    { label: 'Unscheduled Tasks', value: plan.unscheduled_tasks_count },
    ...(plan.optimality_gap_pct != null ? [{ label: 'Optimality Gap', value: `${plan.optimality_gap_pct.toFixed(2)}%` }] : []),
    ...(plan.wall_time_seconds != null ? [{ label: 'Solve Time', value: `${plan.wall_time_seconds.toFixed(2)}s` }] : []),
  ];

  return (
    <Card>
      <CardHeader title={title} sub={`${plan.plan_id} | ${formatDateTime(plan.generated_at)}`} />
      <MetricStrip items={items} compact />
      <div className="action-row" style={{ marginTop: 14 }}>
        <a className="secondary-action" href={getSpecificPlanScheduleCsvUrl(plan.plan_id)} download>
          <Download size={13} /> Download Schedule (CSV)
        </a>
        <a className="secondary-action" href={getPlanExportJsonUrl(plan.plan_id)} download>
          <Download size={13} /> Export Plan (JSON)
        </a>
        {rollingBlockProgramme && (
          <>
            <a
              className="secondary-action"
              href={getRollingBlockProgrammeUrl(plan.plan_id, 'csv')}
              download
              title="One row per block and section: date, block time, departments, tasks, approver"
            >
              <Download size={13} /> Rolling Block Programme (CSV)
            </a>
            <a className="secondary-action" href={getRollingBlockProgrammeUrl(plan.plan_id, 'pdf')} download>
              <Download size={13} /> Rolling Block Programme (PDF)
            </a>
          </>
        )}
      </div>

      <div className="summary-list" style={{ marginTop: 12 }}>
        {plan.plan_start && plan.horizon_end && (
          <SummaryRow
            label="Planning Horizon"
            value={plan.horizon}
            detail={`${formatDateTime(plan.plan_start)} to ${formatDateTime(plan.horizon_end)}`}
          />
        )}
        {plan.rolled_from_plan_id && plan.frozen_until && (
          <SummaryRow
            label="Frozen Blocks"
            value={plan.frozen_block_ids?.length ?? 0}
            detail={`Kept from ${plan.rolled_from_plan_id} (blocks starting before ${formatDateTime(plan.frozen_until)})`}
          />
        )}
        <SummaryRow label="Priority Score Fulfilled" value={`${plan.metrics.priority_score_completion_pct.toFixed(1)}%`} detail="Sum of scheduled task priority scores" />
        <SummaryRow label="Critical Defects Cleared" value={plan.metrics.critical_tasks_completed} detail="Urgent safety tasks scheduled" />
        <SummaryRow label="Coordinated Blocks" value={metricValue(plan.metrics, 'multi_department_clubbed_blocks_count', 'cross_department_clubbed_blocks')} detail="Cross-department joint blocks" />
        <SummaryRow label="Track Availability" value={`${plan.metrics.track_availability_pct.toFixed(1)}%`} detail="Corridor-hours not under possession" title={TRACK_AVAILABILITY_FORMULA} />
        <SummaryRow
          label="Deferred Maintenance Risk"
          value={`${(plan.metrics.deferred_risk_pct ?? 0).toFixed(1)}%`}
          detail={`Risk left by unscheduled work, lower is better (${plan.metrics.deferred_critical_tasks ?? 0} critical deferred)`}
          title={DEFERRED_RISK_FORMULA}
        />
        <SummaryRow label="Block Time Utilization" value={`${plan.metrics.average_time_utilization_pct.toFixed(1)}%`} detail="Task minutes / (block minutes x capacity)" />
      </div>

      {plan.objective_breakdown && (
        <div style={{ marginTop: 16 }}>
          <div className="panel-title" style={{ marginBottom: 10 }}>Objective Terms Breakdown</div>
          <LabeledBarList values={plan.objective_breakdown} signed />
        </div>
      )}
    </Card>
  );
}
