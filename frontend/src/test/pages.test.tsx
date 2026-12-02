import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import DashboardPage from '../pages/DashboardPage';
import IngestionPage from '../pages/IngestionPage';
import PlanningPage from '../pages/PlanningPage';
import * as dashboardApi from '../api/dashboard';
import * as ingestionApi from '../api/ingestion';
import * as plansApi from '../api/plans';
import type { DashboardSummaryResponse } from '../api/types';
import { COMPARISON, plan } from './fixtures';
import { renderPage } from './renderPage';

// No test talks to the backend: every API module the pages use is mocked.
vi.mock('../api/dashboard', () => ({ fetchDashboard: vi.fn(), fetchHealth: vi.fn() }));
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
    // Hero KPI: track availability with its delta against the baseline.
    expect(screen.getByText('87.5')).toBeInTheDocument();
    expect(screen.getByText('+7.5 pts vs baseline (80.0%)')).toBeInTheDocument();
    // Deferred maintenance risk sits beside it (lower is better).
    expect(screen.getAllByText('Deferred Maintenance Risk').length).toBeGreaterThan(0);
    expect(screen.getByText('25.0')).toBeInTheDocument();
    expect(screen.getByText('-15.0 pts vs baseline (40.0%), lower is better')).toBeInTheDocument();
    // Metric strip and operating summary come from the comparison and dashboard payloads.
    expect(screen.getByText('Priority Fulfilled')).toBeInTheDocument();
    expect(screen.getByText('91.2')).toBeInTheDocument();
    expect(screen.getByText('19 scheduled by IBPS')).toBeInTheDocument();
    expect(screen.getByText('6.0 hrs fewer than baseline (36.0 hrs)')).toBeInTheDocument();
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

    renderPage(<PlanningPage />, { user: null, canEdit: false, publicDemo: true });

    expect(await screen.findByText(/review, edit or approve plans/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Approve/ })).not.toBeInTheDocument();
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
