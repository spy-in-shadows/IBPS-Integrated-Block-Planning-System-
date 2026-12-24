import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as jointApi from '../api/jointPlan';
import type { JointJob, JointPlanResponse } from '../api/jointPlan';
import JointPlanPage from '../pages/JointPlanPage';
import { renderPage } from './renderPage';

vi.mock('../api/jointPlan', () => ({ fetchJointPlan: vi.fn(), loadJointPlan: vi.fn() }));

const job = (over: Partial<JointJob>): JointJob => ({
  job_id: 'ENG-001', department: 'ENGINEERING', section_id: 'DURG-RSM', section_name: 'Durg – Rasmara', line: 'DN',
  work: 'RAIL_RENEWAL', urgent: true, priority_score: 80, overdue_days: 2, duration_min: 120,
  deadline: '2026-12-30T12:00:00+05:30', ...over,
});

const EMPTY: JointPlanResponse = {
  source: 'Working Time Table 2022-23', source_url: 'https://example.org/wtt', assumptions: ['All jobs are made up.'],
  sections: [
    {
      section_id: 'DURG-RSM', name: 'Durg – Rasmara', both_lines_minutes: 150,
      windows: [
        { line: 'DN', start: '00:20', end: '03:20', minutes: 180 },
        { line: 'UP', start: '00:05', end: '03:05', minutes: 180 },
      ],
    },
    { section_id: 'DGG-PJB', name: 'Dongargarh – Paniajob', both_lines_minutes: 0, windows: [] },
  ],
  plan: null,
};

const PLANNED: JointPlanResponse = {
  ...EMPTY,
  plan: {
    plan_id: 'PLAN-OPT-1', status: 'DRAFT', solver_status: 'OPTIMAL',
    week_start: '2026-12-28T00:00:00+05:30', week_end: '2027-01-04T00:00:00+05:30',
    jobs_total: 3, urgent_total: 1,
    ibps: { jobs_planned: 2, urgent_planned: 1, blocks: 1, joint_blocks: 1, line_hours: 2 },
    departments_alone: { jobs_planned: 2, urgent_planned: 1, blocks: 2, joint_blocks: 0, line_hours: 4 },
    departments_never_share: { jobs_planned: 1, urgent_planned: 1, blocks: 1, joint_blocks: 0, line_hours: 8 },
    blocks: [{
      block_id: 'BLK-DURG-RSM-1229-DN', section_id: 'DURG-RSM', line: 'DN', departments: ['ENGINEERING', 'TRD'],
      start: '2026-12-29T00:30:00+05:30', end: '2026-12-29T02:30:00+05:30',
      window_start: '2026-12-29T00:30:00+05:30', window_end: '2026-12-29T03:15:00+05:30',
      jobs: [
        { ...job({}), start: '2026-12-29T00:30:00+05:30', end: '2026-12-29T02:30:00+05:30' },
        {
          ...job({ job_id: 'TRD-001', department: 'TRD', urgent: false, overdue_days: 0 }),
          start: '2026-12-29T00:30:00+05:30', end: '2026-12-29T01:30:00+05:30',
        },
      ],
    }],
    unplanned: [{
      job: job({ job_id: 'SNT-006', department: 'S&T', section_name: 'Dongargarh – Paniajob', line: 'BOTH', urgent: false }),
      reason_code: 'NO_BOTH_LINES_WINDOW', reason: 'The windows never overlap.', next_step: 'Ask for a special block.',
    }],
  },
};

describe('JointPlanPage', () => {
  beforeEach(() => vi.clearAllMocks());

  it('plans the week, shows the shared block on its day and lists its jobs', async () => {
    vi.mocked(jointApi.fetchJointPlan).mockResolvedValue(EMPTY);
    vi.mocked(jointApi.loadJointPlan).mockResolvedValue(PLANNED);
    renderPage(<JointPlanPage />);

    await userEvent.click(await screen.findByRole('button', { name: /Plan the week/ }));

    // The two comparisons always appear together, with the date of the audit figure.
    expect(await screen.findByRole('row', { name: /Share a block by chance.*50\.0% less/ })).toBeInTheDocument();
    expect(screen.getByRole('row', { name: /Never share a block.*75\.0% less/ })).toBeInTheDocument();
    expect(screen.getByText(/2\.2% of blocks were shared in 11 railway zones in March 2019/)).toBeInTheDocument();
    const block = screen.getByRole('button', { name: /Durg – Rasmara, To Nagpur/ });
    // The block is on Tuesday 29 December: the second day column, after the section's own cell.
    const row = block.closest('tr') as HTMLTableRowElement;
    expect(within(row.cells[2]).getByRole('button')).toBe(block);
    expect(screen.getByText('Both lines: no shared window')).toBeInTheDocument();

    await userEvent.click(block);
    expect(screen.getByText('TRD-001')).toBeInTheDocument();
  });

  it('says why a job is left out', async () => {
    vi.mocked(jointApi.fetchJointPlan).mockResolvedValue(PLANNED);
    renderPage(<JointPlanPage />);
    const row = (await screen.findByText('SNT-006')).closest('tr') as HTMLElement;
    expect(row).toHaveTextContent('The windows never overlap.');
    expect(row).toHaveTextContent('Ask for a special block.');
  });

  it('does not let a viewer replace the workspace', async () => {
    vi.mocked(jointApi.fetchJointPlan).mockResolvedValue(EMPTY);
    renderPage(<JointPlanPage />, { canEdit: false, canSolve: false });
    expect(await screen.findByRole('button', { name: /Plan the week/ })).toBeDisabled();
  });
});
