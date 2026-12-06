import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ComparisonPage from '../pages/ComparisonPage';
import DashboardPage from '../pages/DashboardPage';
import IngestionPage from '../pages/IngestionPage';
import PlanningPage from '../pages/PlanningPage';
import BlocksPage from '../pages/BlocksPage';
import * as blocksApi from '../api/blocks';
import * as benchmarkApi from '../api/benchmark';
import * as dashboardApi from '../api/dashboard';
import * as ingestionApi from '../api/ingestion';
import * as plansApi from '../api/plans';
import type { BlockItemResponse, DashboardSummaryResponse } from '../api/types';
import { COMPARISON, plan, TRADEOFF } from './fixtures';
import { renderPage } from './renderPage';

// No test talks to the backend: every API module the pages use is mocked.
vi.mock('../api/dashboard', () => ({ fetchDashboard: vi.fn(), fetchHealth: vi.fn() }));
vi.mock('../api/benchmark', () => ({ fetchTradeoff: vi.fn() }));
vi.mock('../api/tasks', () => ({ fetchTasks: vi.fn().mockResolvedValue([]), fetchTaskDetail: vi.fn() }));
vi.mock('../api/blocks', () => ({
  fetchBlocks: vi.fn().mockResolvedValue([]),
  fetchBlockDetail: vi.fn(),
  fetchTrainPaths: vi.fn().mockResolvedValue([]),
}));
vi.mock('../api/plans', () => ({
  fetchPlanComparison: vi.fn(),
  fetchLatestPlan: vi.fn(),
  generateBaseline: vi.fn(),
  generateOptimized: vi.fn(),
  setPlanStatus: vi.fn(),
  fetchFeasibleBlocks: vi.fn(),
  moveTask: vi.fn(),
  pinTask: vi.fn(),
  unpinTask: vi.fn(),
  reoptimizePlan: vi.fn(),
}));
vi.mock('../api/ingestion', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api/ingestion')>()),
  ingestCsv: vi.fn(),
  fetchCleaningReport: vi.fn(),
  resetToDemo: vi.fn(),
}));

const DASHBOARD: DashboardSummaryResponse = {
  data_badge: 'SYNTHETIC',
  positioning_statement: '',
  active_dataset: 'Central Railway demo',
  tasks: {
    total: 21, critical: 6, high: 5, medium: 6, routine: 4,
    scheduled_baseline: 14, scheduled_optimized: 19, unscheduled_optimized: 2,
  },
  blocks: {
    available: 12, used_baseline: 9, used_optimized: 7,
    total_possession_hours_baseline: 36, total_possession_hours_optimized: 30,
  },
  metrics_summary: [],
  departments: [],
  corridors: [],
  last_plan_generated_at: null,
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(plansApi.fetchPlanComparison).mockResolvedValue(COMPARISON);
});

describe('DashboardPage', () => {
  it('renders KPIs from the mocked API', async () => {
    vi.mocked(dashboardApi.fetchDashboard).mockResolvedValue(DASHBOARD);
    vi.mocked(dashboardApi.fetchHealth).mockResolvedValue({
      status: 'ok', system: 'IBPS', version: 'test', data_mode: 'synthetic', description: '', human_in_the_loop_notice: '',
    });

    renderPage(<DashboardPage />);

    expect(await screen.findByRole('heading', { name: 'Overview' })).toBeInTheDocument();
    // Hero KPI: track availability with its change in percentage points against the best
    // of the three baselines, coloured as an improvement.
    expect(screen.getByText('87.50')).toBeInTheDocument();
    const avail = screen.getByText('+7.50 pts vs best of 3 baselines (80.0%)');
    expect(avail).toHaveAttribute('data-tone', 'positive');
    expect(avail.getAttribute('title')).toContain('Best: Siloed departments (highest)');
    // Deferred maintenance risk (lower is better): the fall keeps its minus sign and is
    // coloured as an improvement.
    expect(screen.getAllByText('Deferred Maintenance Risk').length).toBeGreaterThan(0);
    expect(screen.getByText('25.0')).toBeInTheDocument();
    const risk = screen.getByText('-15.00 pts vs best of 3 baselines (40.0%), lower is better');
    expect(risk).toHaveAttribute('data-tone', 'positive');
    expect(risk.getAttribute('title')).toContain('Best: Priority-first (lowest)');
    expect(screen.queryByText(/\+\d+(\.\d+)?% vs/)).not.toBeInTheDocument();
    // Metric strip and operating summary come from the comparison and dashboard payloads.
    expect(screen.getByText('Priority Fulfilled')).toBeInTheDocument();
    expect(screen.getByText('91.2')).toBeInTheDocument();
    for (const el of screen.getAllByText('+16.20 pts')) expect(el).toHaveAttribute('data-tone', 'positive');
    expect(screen.getByText('19 scheduled by IBPS')).toBeInTheDocument();
    // Critical and high priority are counted separately, with the one critical rule.
    expect(screen.getByText('Critical tasks').parentElement?.parentElement).toHaveTextContent('6');
    expect(screen.getByText(/CRITICAL priority band or CRITICAL severity/)).toBeInTheDocument();
    expect(screen.getByText('High priority tasks').parentElement?.parentElement).toHaveTextContent('5');
    expect(screen.queryByText('Critical / High priority')).not.toBeInTheDocument();
    // Possession hours (lower is better) against the named best baseline: a fall is green.
    const hours = screen.getByText('-6.0 hrs vs best of 3 baselines (36.0 hrs), lower is better');
    expect(hours).toHaveAttribute('data-tone', 'positive');
    // Headline strip: % KPIs in points, baseline named.
    expect(screen.getAllByText('best of 3 baselines').length).toBeGreaterThan(0);
    expect(screen.getByText('+7.50 pts')).toHaveAttribute('data-tone', 'positive');
    expect(screen.getByText('-15.00 pts')).toHaveAttribute('data-tone', 'positive');
  });
});

describe('PlanningPage', () => {
  it('approves a reviewed plan through the Approve button', async () => {
    const reviewed = plan({ status: 'REVIEWED' });
    const approved = plan({ status: 'APPROVED', approved_by: 'Test Planner', approved_at: '2026-12-01T08:00:00Z' });
    vi.mocked(plansApi.fetchLatestPlan).mockImplementation(async (type) =>
      type === 'baseline' ? plan({ plan_id: 'PLAN-BASE-1', plan_type: 'baseline' }) : reviewed,
    );
    vi.mocked(plansApi.setPlanStatus).mockResolvedValue(approved);

    renderPage(<PlanningPage />);

    const approve = await screen.findByRole('button', { name: /Approve/ });
    await userEvent.click(approve);

    expect(plansApi.setPlanStatus).toHaveBeenCalledWith('PLAN-OPT-1', { note: null, status: 'APPROVED' });
    expect(await screen.findByText(/This plan is read-only/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Approve/ })).not.toBeInTheDocument();
  });

  it('disables Approve-style controls for a viewer', async () => {
    vi.mocked(plansApi.fetchLatestPlan).mockResolvedValue(plan({ status: 'REVIEWED' }));

    renderPage(<PlanningPage />, {
      user: { username: 'viewer', display_name: 'Viewer', role: 'VIEWER', can_edit: false },
      canEdit: false,
      canSolve: false,
      publicDemo: true,
    });

    expect(await screen.findByText(/review, edit or approve plans/)).toBeInTheDocument();
    // Approve is shown but locked, with the reason as its tooltip; no other review control.
    expect(screen.getByRole('button', { name: /Approve/ })).toBeDisabled();
    expect(screen.getByTestId('approve-locked')).toHaveAttribute('title', 'A planner login is needed to review or approve plans');
    expect(screen.queryByRole('button', { name: /Mark Reviewed|Reject|Re-optimise/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Generate Plan/ })).toBeDisabled();
  });

  it('lets a guest generate a plan (Fixed Windows) but not approve it', async () => {
    vi.mocked(plansApi.fetchLatestPlan).mockImplementation(async (type) =>
      type === 'baseline' ? plan({ plan_id: 'PLAN-BASE-1', plan_type: 'baseline' }) : plan({ status: 'DRAFT' }),
    );
    vi.mocked(plansApi.generateBaseline).mockResolvedValue(plan({ plan_id: 'PLAN-BASE-2', plan_type: 'baseline' }));
    vi.mocked(plansApi.generateOptimized).mockResolvedValue(plan({ plan_id: 'PLAN-OPT-2', block_timing: 'fixed' }));

    renderPage(<PlanningPage />, {
      user: null,
      canEdit: false,
      isGuest: true,
      canSolve: true,
      publicDemo: true,
      guestLimits: { guest_solve_limit: 6, guest_solve_window_seconds: 600, guest_solve_time_limit_seconds: 20 },
    });

    expect(screen.getByTestId('guest-planning-note')).toHaveTextContent(
      "Guest mode: plans use the Fixed Windows profile (the benchmark's setting), each solve is capped at 20 s and you can run 6 solves every 10 minutes. Your plans are not saved; approving needs a planner login.",
    );
    const profile = screen.getByLabelText('Objective Profile');
    expect(profile).toHaveValue('fixed_windows');
    expect(profile).toBeDisabled();
    expect(screen.queryByRole('option', { name: /Rolling Re-plan/ })).not.toBeInTheDocument();

    const generate = screen.getByRole('button', { name: /Generate Plan/ });
    expect(generate).toBeEnabled();
    await userEvent.click(generate);
    expect(plansApi.generateOptimized).toHaveBeenCalledWith({ horizon: 'WEEKLY', objective_profile: 'fixed_windows', work_slack_pct: 0, work_floor: 'none' });

    expect(await screen.findByText(/Guest mode: you can generate plans/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Approve/ })).toBeDisabled();
    expect(screen.getByTestId('approve-locked')).toHaveAttribute('title', 'A planner login is needed to review or approve plans');
  });

  it('keeps a work target the user picked before the latest plan loaded', async () => {
    // The latest plan (work_floor 'none') answers only after the user has chosen same-work mode;
    // loading it must not reset that choice (seen in CI as a flaky end-to-end test).
    let answer: (value: ReturnType<typeof plan>) => void = () => undefined;
    vi.mocked(plansApi.fetchLatestPlan).mockImplementation((type) =>
      type === 'baseline'
        ? Promise.resolve(plan({ plan_id: 'PLAN-BASE-1', plan_type: 'baseline' }))
        : new Promise((resolve) => {
            answer = resolve;
          }),
    );

    renderPage(<PlanningPage />);

    await userEvent.selectOptions(screen.getByLabelText('Work Target'), 'best_baseline');
    expect(screen.getByLabelText(/Work Slack/)).toBeDisabled();
    answer(plan({ work_floor: 'none' }));
    await waitFor(() => expect(plansApi.fetchLatestPlan).toHaveBeenCalledTimes(2));
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.getByLabelText('Work Target')).toHaveValue('best_baseline');
    expect(screen.getByLabelText(/Work Slack/)).toBeDisabled();
  });

  it('sends the chosen work slack with the plan request and shows it on the plan', async () => {
    vi.mocked(plansApi.fetchLatestPlan).mockRejectedValue(new Error('none yet'));
    vi.mocked(plansApi.generateBaseline).mockResolvedValue(plan({ plan_id: 'PLAN-BASE-1', plan_type: 'baseline' }));
    vi.mocked(plansApi.generateOptimized).mockResolvedValue(plan({ work_slack_pct: 3 }));

    renderPage(<PlanningPage />);

    expect(screen.getByTestId('work-slack-hint')).toHaveTextContent(
      'Allow IBPS to skip up to 0% of priority value to free whole blocks.',
    );
    await userEvent.selectOptions(screen.getByLabelText(/Work Slack/), '3');
    expect(screen.getByTestId('work-slack-hint')).toHaveTextContent(
      'Allow IBPS to skip up to 3% of priority value to free whole blocks.',
    );
    await userEvent.click(screen.getByRole('button', { name: /Generate Plan/ }));

    expect(plansApi.generateOptimized).toHaveBeenCalledWith({ horizon: 'WEEKLY', objective_profile: 'balanced', work_slack_pct: 3, work_floor: 'none' });
    const slackLabel = await screen.findByText('Work Slack');
    expect(slackLabel.parentElement).toHaveTextContent('Work Slack3%');
  });

  it("sends same-work mode as \"Match greedy's work, use least track\" and shows the track freed", async () => {
    vi.mocked(plansApi.fetchLatestPlan).mockRejectedValue(new Error('none yet'));
    vi.mocked(plansApi.generateBaseline).mockResolvedValue(plan({ plan_id: 'PLAN-BASE-1', plan_type: 'baseline' }));
    const sameWorkPlan = plan({ work_floor: 'best_baseline', objective_breakdown: { best_baseline_block_hours: 42 } });
    sameWorkPlan.metrics = { ...sameWorkPlan.metrics, total_block_hours: 30 };
    vi.mocked(plansApi.generateOptimized).mockResolvedValue(sameWorkPlan);

    renderPage(<PlanningPage />);

    await userEvent.selectOptions(screen.getByLabelText(/Work Slack/), '3');
    await userEvent.selectOptions(screen.getByLabelText('Work Target'), "Match greedy's work, use least track");
    // Work slack does not apply in same-work mode: shown as 0 and locked.
    expect(screen.getByLabelText(/Work Slack/)).toBeDisabled();
    expect(screen.getByLabelText(/Work Slack/)).toHaveValue('0');
    expect(screen.getByTestId('work-slack-hint')).toHaveTextContent(/fewest block-hours that still does at least the best/);
    await userEvent.click(screen.getByRole('button', { name: /Generate Plan/ }));

    expect(plansApi.generateOptimized).toHaveBeenCalledWith({
      horizon: 'WEEKLY', objective_profile: 'balanced', work_slack_pct: 0, work_floor: 'best_baseline',
    });
    const freed = await screen.findByText('Track Freed vs Best Greedy');
    expect(freed.parentElement).toHaveTextContent('12.0 h (30.0 h vs 42.0 h)');
  });

  it('does not offer same-work mode with Pure Feasibility (no objective)', async () => {
    vi.mocked(plansApi.fetchLatestPlan).mockRejectedValue(new Error('none yet'));
    renderPage(<PlanningPage />);
    await userEvent.selectOptions(screen.getByLabelText('Work Target'), 'best_baseline');
    await userEvent.selectOptions(screen.getByLabelText('Objective Profile'), 'pure_csp');
    expect(screen.getByLabelText('Work Target')).toBeDisabled();
    expect(screen.getByLabelText('Work Target')).toHaveValue('none');
  });

  it('starts on the profile of the loaded plan, so the demo fixture plan is regenerated with Fixed Windows', async () => {
    // The plan made when the demo fixture loads uses whole-window possessions (benchmark settings).
    vi.mocked(plansApi.fetchLatestPlan).mockImplementation(async (type) =>
      type === 'baseline' ? plan({ plan_id: 'PLAN-BASE-1', plan_type: 'baseline' }) : plan({ block_timing: 'fixed' }),
    );
    vi.mocked(plansApi.generateBaseline).mockResolvedValue(plan({ plan_id: 'PLAN-BASE-2', plan_type: 'baseline' }));
    vi.mocked(plansApi.generateOptimized).mockResolvedValue(plan({ plan_id: 'PLAN-OPT-2', block_timing: 'fixed' }));

    renderPage(<PlanningPage />);

    await waitFor(() => expect(screen.getByLabelText('Objective Profile')).toHaveValue('fixed_windows'));
    await userEvent.click(screen.getByRole('button', { name: /Generate Plan/ }));
    expect(plansApi.generateOptimized).toHaveBeenCalledWith({ horizon: 'WEEKLY', objective_profile: 'fixed_windows', work_slack_pct: 0, work_floor: 'none' });
  });

  it('keeps a profile recorded in the plan audit log', async () => {
    const created = { timestamp: '2026-12-01T06:00:00Z', actor: 'planner', action: 'CREATED', task_id: null, before: {}, note: null };
    vi.mocked(plansApi.fetchLatestPlan).mockResolvedValue(
      plan({ block_timing: 'fixed', audit_log: [{ ...created, after: { objective_profile: 'pure_csp' } }] }),
    );

    renderPage(<PlanningPage />);

    await waitFor(() => expect(screen.getByLabelText('Objective Profile')).toHaveValue('pure_csp'));
  });

  it('offers the Rolling Block Programme as CSV and PDF for the optimised plan only', async () => {
    vi.mocked(plansApi.fetchLatestPlan).mockImplementation(async (type) =>
      type === 'baseline' ? plan({ plan_id: 'PLAN-BASE-1', plan_type: 'baseline' }) : plan(),
    );

    renderPage(<PlanningPage />);

    const csv = await screen.findByRole('link', { name: /Rolling Block Programme \(CSV\)/ });
    const pdf = screen.getByRole('link', { name: /Rolling Block Programme \(PDF\)/ });
    expect(csv.getAttribute('href')).toMatch(/^\/api\/plans\/PLAN-OPT-1\/export\/rbp\/csv\?workspace_id=/);
    expect(pdf.getAttribute('href')).toMatch(/^\/api\/plans\/PLAN-OPT-1\/export\/rbp\/pdf\?workspace_id=/);
    // The baseline card has the ordinary exports but no programme.
    expect(screen.getAllByRole('link', { name: /Rolling Block Programme/ })).toHaveLength(2);
    expect(screen.getAllByRole('link', { name: /Download Schedule \(CSV\)/ })).toHaveLength(2);
  });
  it('says when the baselines are compared with trimmed possessions (flexible plans)', async () => {
    vi.mocked(plansApi.fetchLatestPlan).mockImplementation(async (type) =>
      type === 'baseline' ? plan({ plan_id: 'PLAN-BASE-1', plan_type: 'baseline' }) : plan(),
    );
    vi.mocked(plansApi.fetchPlanComparison).mockResolvedValue({ ...COMPARISON, baseline_possessions: 'trimmed' });

    renderPage(<PlanningPage />);

    expect(await screen.findByText(/baseline possessions trimmed to their tasks/)).toBeInTheDocument();
  });

  it('adds no trimming note for whole-window baselines', async () => {
    vi.mocked(plansApi.fetchLatestPlan).mockImplementation(async (type) =>
      type === 'baseline' ? plan({ plan_id: 'PLAN-BASE-1', plan_type: 'baseline' }) : plan(),
    );
    vi.mocked(plansApi.fetchPlanComparison).mockResolvedValue({ ...COMPARISON, baseline_possessions: 'whole_window' });

    renderPage(<PlanningPage />);

    expect(await screen.findByText(/Plan Comparison Analysis/)).toBeInTheDocument();
    expect(screen.queryByText(/baseline possessions trimmed/)).not.toBeInTheDocument();
  });
});

function block(overrides: Partial<BlockItemResponse>): BlockItemResponse {
  return {
    block_id: 'BLK-X', corridor_id: 'KYN-PUN', line: 'BOTH',
    start_time: '2026-09-01T00:30:00+05:30', end_time: '2026-09-01T04:30:00+05:30',
    duration_minutes: 240, duration_hours: 4, available_capacity: 4, resource_capacity: 12,
    safety_constraints: [], permitted_departments: ['ENGINEERING'], traffic_density: 'LOW',
    used_slots: 0, used_crew: 0, slot_utilization_pct: 0, crew_utilization_pct: 0,
    assigned_departments: [], is_multi_department_clubbed: false, scheduled_tasks_count: 0,
    train_disruption_cost: 0,
    ...overrides,
  };
}

describe('Lines (P29)', () => {
  const BLOCKS = [
    block({ block_id: 'BLK-KP-NIGHT-01-UP', line: 'UP' }),
    block({ block_id: 'BLK-KP-NIGHT-01-DN', line: 'DN' }),
    block({ block_id: 'BLK-KP-NIGHT-01', line: 'BOTH' }),
  ];

  it('shows the line of each task\'s block on the Planning page', async () => {
    vi.mocked(blocksApi.fetchBlocks).mockResolvedValue(BLOCKS);
    const withTasks = plan({
      status: 'DRAFT',
      scheduled_tasks: [
        { task_id: 'TASK-A', block_id: 'BLK-KP-NIGHT-01-DN', scheduled_start: '2026-09-01T01:00:00+05:30', scheduled_end: '2026-09-01T02:00:00+05:30', explanation: '' },
        { task_id: 'TASK-B', block_id: 'BLK-KP-NIGHT-01', scheduled_start: '2026-09-01T01:00:00+05:30', scheduled_end: '2026-09-01T02:00:00+05:30', explanation: '' },
      ],
      unscheduled_tasks: ['TASK-C'],
    });
    vi.mocked(plansApi.fetchLatestPlan).mockImplementation(async (type) =>
      type === 'baseline' ? plan({ plan_id: 'PLAN-BASE-1', plan_type: 'baseline' }) : withTasks,
    );

    renderPage(<PlanningPage />);

    // The review table: Task ID | Block | Line | Pinned | Actions.
    const rowOf = (taskId: string) =>
      screen.getAllByText(taskId, { selector: 'td' }).map((cell) => cell.closest('tr') as HTMLElement)
        .find((row) => within(row).queryByText(/^BLK-|Unscheduled/) !== null) as HTMLElement;
    await screen.findAllByText('TASK-A', { selector: 'td' });
    expect(screen.getAllByRole('columnheader', { name: 'Line' }).length).toBeGreaterThan(0);
    await waitFor(() => expect(within(rowOf('TASK-A')).getByText('DN')).toBeInTheDocument());
    expect(within(rowOf('TASK-B')).getByText('UP+DN')).toBeInTheDocument();
  });

  it('lists the line of every block on the Block Timetable', async () => {
    vi.mocked(blocksApi.fetchBlocks).mockResolvedValue(BLOCKS);
    renderPage(<BlocksPage />);
    const row = (await screen.findByText('BLK-KP-NIGHT-01-UP', { selector: 'td' })).closest('tr') as HTMLElement;
    expect(within(row).getByText('UP')).toBeInTheDocument();
    const both = screen.getByText('BLK-KP-NIGHT-01', { selector: 'td' }).closest('tr') as HTMLElement;
    expect(within(both).getByText('UP+DN')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Line' })).toBeInTheDocument();
  });
});

describe('ComparisonPage', () => {
  it('renders the work-slack trade-off chart from the benchmark endpoint', async () => {
    vi.mocked(benchmarkApi.fetchTradeoff).mockResolvedValue(TRADEOFF);

    renderPage(<ComparisonPage />);

    expect(await screen.findByText(/Track time against work done \(synthetic benchmark results\)/)).toBeInTheDocument();
    const chart = await screen.findByRole('img', { name: /Block-hours against priority fulfilled/ });
    // One point per IBPS slack level and one per baseline.
    for (const key of ['ibps_0', 'ibps_1', 'ibps_3', 'ibps_5', 'ibps_same_work', 'siloed', 'priority_first', 'round_robin']) {
      expect(within(chart).getByTestId(`tradeoff-point-${key}`)).toBeInTheDocument();
    }
    // IBPS points are joined by one line, ordered by slack (block-hours fall as slack grows).
    const path = chart.querySelector('path')?.getAttribute('d') ?? '';
    expect(path.match(/[ML]/g)).toHaveLength(4);
    expect(within(chart).getByText('Department round-robin')).toBeInTheDocument();
    expect(screen.getByText(/not live railway data/)).toBeInTheDocument();
    expect(within(chart).getByTestId('tradeoff-point-ibps_3').querySelector('title')?.textContent)
      .toBe('IBPS, 3% work slack: 53.0 h, 93.2% priority fulfilled, 52.0 tasks, 4.5 clubbed blocks, 2.9% deferred risk');
    // Same-work mode is its own point (a diamond), not on the work-slack line.
    expect(within(chart).getByTestId('tradeoff-point-ibps_same_work').querySelector('title')?.textContent)
      .toBe('IBPS, same work as best baseline: 58.4 h, 96.4% priority fulfilled, 55.1 tasks, 3.1 clubbed blocks, '
        + '1.6% deferred risk; 5.2 h freed vs the strongest baseline');
    expect(within(chart).getByText('Same work')).toBeInTheDocument();
  });

  it('shows % KPIs in points, signs lower-is-better changes and names the baseline', async () => {
    vi.mocked(benchmarkApi.fetchTradeoff).mockResolvedValue(TRADEOFF);

    renderPage(<ComparisonPage />);

    expect(await screen.findByRole('columnheader', { name: 'Best of 3 baselines' })).toBeInTheDocument();
    const row = (name: string) => document.querySelector(`tr[data-metric="${name}"]`) as HTMLElement;

    // Higher-is-better % KPI: change in points, no relative %.
    const avail = within(row('track_availability_pct'));
    expect(avail.getByText('+7.50 pts')).toHaveAttribute('data-tone', 'positive');
    expect(avail.getByText('n/a (pts)')).toBeInTheDocument();
    expect(avail.getByText('Siloed departments')).toBeInTheDocument();

    // Lower-is-better % KPI that falls: minus sign, coloured as an improvement, and the
    // baseline that supplied the value is named (tooltip lists all three).
    const risk = within(row('deferred_risk_pct'));
    expect(risk.getByText('-15.00 pts')).toHaveAttribute('data-tone', 'positive');
    expect(risk.getByText('Priority-first')).toBeInTheDocument();
    const riskBaseline = risk.getByText('40.0%');
    expect(riskBaseline.getAttribute('title')).toBe(
      'Best: Priority-first (lowest)\nSiloed departments: 55.0%\nPriority-first: 40.0%\nRound-robin: 41.0%',
    );
    expect(row('deferred_risk_pct')).not.toHaveTextContent('+37.5%');

    // Lower-is-better hours: signed change and the real relative change (a fall is negative).
    const hours = within(row('total_block_hours'));
    expect(hours.getByText('-6.0 hrs')).toHaveAttribute('data-tone', 'positive');
    expect(hours.getByText('-16.7%')).toBeInTheDocument();

    // Lower-is-better count that rises: plus sign, coloured as worse.
    const conflicts = within(row('train_conflicts_count'));
    expect(conflicts.getByText('+2 conflicts')).toHaveAttribute('data-tone', 'negative');
    expect(conflicts.getByText('Review trade-off')).toBeInTheDocument();
  });

  it('keeps the page usable when the trade-off results are missing', async () => {
    vi.mocked(benchmarkApi.fetchTradeoff).mockRejectedValue(new Error('No benchmark trade-off results'));

    renderPage(<ComparisonPage />);

    expect(await screen.findByText('Benchmark trade-off unavailable.')).toBeInTheDocument();
    expect(screen.getByText('Full KPI comparison')).toBeInTheDocument();
  });
});

describe('IngestionPage', () => {
  it('shows the error state when the upload is rejected', async () => {
    vi.mocked(ingestionApi.fetchCleaningReport).mockResolvedValue({ report: null } as never);
    vi.mocked(ingestionApi.ingestCsv).mockRejectedValue(new Error("Row 2: unknown department 'XYZ'"));

    renderPage(<IngestionPage />);

    const textareas = screen.getAllByRole('textbox');
    await userEvent.type(textareas[0], 'Task ID,Department{enter}T-1,XYZ');
    await userEvent.click(screen.getByRole('button', { name: /Validate, Clean & Ingest Railway Data/ }));

    const alert = (await screen.findByText('Ingestion Error')).closest('.alert-box') as HTMLElement;
    expect(within(alert).getByText("Row 2: unknown department 'XYZ'")).toBeInTheDocument();
    expect(ingestionApi.ingestCsv).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /Validate, Clean & Ingest Railway Data/ })).toBeEnabled(),
    );
  });

  it('shows the error state without calling the API when no tasks CSV is given', async () => {
    vi.mocked(ingestionApi.fetchCleaningReport).mockResolvedValue({ report: null } as never);

    renderPage(<IngestionPage />);
    await userEvent.click(screen.getByRole('button', { name: /Validate, Clean & Ingest Railway Data/ }));

    expect(await screen.findByText('Ingestion Error')).toBeInTheDocument();
    expect(screen.getByText(/Please provide at least a Maintenance Tasks CSV/)).toBeInTheDocument();
    expect(ingestionApi.ingestCsv).not.toHaveBeenCalled();
  });
});
