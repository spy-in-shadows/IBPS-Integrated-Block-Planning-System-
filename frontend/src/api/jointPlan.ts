import { apiFetch } from './client';
import type { PlanStatus } from './types';

export type JointLine = 'UP' | 'DN' | 'BOTH';

export interface JointSection {
  section_id: string;
  name: string;
  /** Daily window of each line, HH:MM as printed in the timetable. */
  windows: { line: JointLine; start: string; end: string; minutes: number }[];
  /** Longest time both lines can be closed together; 0 = never for an hour. */
  both_lines_minutes: number;
}

export interface JointJob {
  job_id: string;
  department: string;
  section_id: string;
  section_name: string;
  line: JointLine;
  work: string;
  urgent: boolean;
  priority_score: number;
  overdue_days: number;
  duration_min: number;
  deadline: string;
}

export interface JointBlock {
  block_id: string;
  section_id: string;
  line: JointLine;
  start: string;
  end: string;
  window_start: string;
  window_end: string;
  departments: string[];
  jobs: (JointJob & { start: string; end: string })[];
}

export interface PlanTotals {
  jobs_planned: number;
  urgent_planned: number;
  blocks: number;
  joint_blocks: number;
  /** Closing both lines for an hour counts as two. */
  line_hours: number;
}

export interface WeeklyPlan {
  plan_id: string;
  status: PlanStatus;
  solver_status: string;
  week_start: string;
  week_end: string;
  jobs_total: number;
  urgent_total: number;
  ibps: PlanTotals;
  /** Departments plan one after another and share a block only when their jobs land in the same window. */
  departments_alone: PlanTotals;
  /** The same, but no two departments ever use the same block. */
  departments_never_share: PlanTotals;
  blocks: JointBlock[];
  unplanned: { job: JointJob; reason_code: string; reason: string; next_step: string }[];
}

export interface JointPlanResponse {
  source: string;
  source_url: string;
  sections: JointSection[];
  assumptions: string[];
  plan: WeeklyPlan | null;
}

export const fetchJointPlan = () => apiFetch<JointPlanResponse>('/joint-plan');

/** Replaces the workspace's data with the Durg-Nagpur week and plans it. */
export const loadJointPlan = () => apiFetch<JointPlanResponse>('/joint-plan/load', { method: 'POST' });
