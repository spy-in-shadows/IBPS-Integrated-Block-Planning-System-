import { apiFetch } from './client';
import type { FeasibleBlockOption, PlanComparisonResponse, PlanResponse, PlanStatus } from './types';

export const generateBaseline = (horizon: PlanHorizon = 'WEEKLY') =>
  apiFetch<PlanResponse>(`/plans/baseline?horizon=${horizon}`, { method: 'POST' });

export type PlanHorizon = 'WEEKLY' | 'MONTHLY';

export interface GenerateOptimizedRequest {
  horizon: PlanHorizon;
  objective_profile: string;
  /** Roll the latest APPROVED plan forward: freeze its first `freeze_days` days, re-optimise the rest. */
  rolling?: boolean;
  freeze_days?: number;
  source_plan_id?: string | null;
  /** Work the planner may give up to save track time, in percent (0 to 10, default 0). */
  work_slack_pct?: number;
  /** 'best_baseline' = same-work mode: at least the best greedy baseline's work, fewest block-hours. */
  work_floor?: WorkFloor;
}

export type WorkFloor = 'none' | 'best_baseline';

export const generateOptimized = (body: GenerateOptimizedRequest) =>
  apiFetch<PlanResponse>('/plans/optimize', {
    method: 'POST',
    body: JSON.stringify(body),
  });

export const fetchPlanComparison = () =>
  apiFetch<PlanComparisonResponse>('/plans/comparison');

export const fetchLatestPlan = (type: 'optimized' | 'baseline' = 'optimized') =>
  apiFetch<PlanResponse>(`/plans/latest?plan_type=${type}`);

// ── Planner review & approval workflow ──────────────────────────────────────
// The server records the logged-in planner as the actor / approver; only a note is sent.
type ReviewMeta = { note?: string | null };

const post = <T>(path: string, body: unknown) =>
  apiFetch<T>(path, { method: 'POST', body: JSON.stringify(body) });

const planPath = (planId: string) => `/plans/${encodeURIComponent(planId)}`;

export const fetchPlanReview = (planId: string) => apiFetch<PlanResponse>(`${planPath(planId)}/review`);

export const fetchFeasibleBlocks = (planId: string, taskId: string) =>
  apiFetch<FeasibleBlockOption[]>(`${planPath(planId)}/tasks/${encodeURIComponent(taskId)}/feasible-blocks`);

export const pinTask = (planId: string, body: ReviewMeta & { task_id: string; block_id?: string | null }) =>
  post<PlanResponse>(`${planPath(planId)}/pin`, body);

export const unpinTask = (planId: string, body: ReviewMeta & { task_id: string }) =>
  post<PlanResponse>(`${planPath(planId)}/unpin`, body);

export const moveTask = (planId: string, body: ReviewMeta & { task_id: string; new_block_id: string }) =>
  post<PlanResponse>(`${planPath(planId)}/move`, body);

export const setPlanStatus = (planId: string, body: ReviewMeta & { status: PlanStatus }) =>
  post<PlanResponse>(`${planPath(planId)}/status`, body);

export const reoptimizePlan = (planId: string, body: ReviewMeta) =>
  post<PlanResponse>(`${planPath(planId)}/reoptimize`, body);
