import { apiFetch } from './client';
import type { FeasibleBlockOption, PlanComparisonResponse, PlanResponse, PlanStatus } from './types';

export const generateBaseline = (horizon = 'WEEKLY') =>
  apiFetch<PlanResponse>(`/plans/baseline?horizon=${horizon}`, { method: 'POST' });

export const generateOptimized = (body: { horizon: string; objective_profile: string }) =>
  apiFetch<PlanResponse>('/plans/optimize', {
    method: 'POST',
    body: JSON.stringify(body),
  });

export const fetchPlanComparison = () =>
  apiFetch<PlanComparisonResponse>('/plans/comparison');

export const fetchLatestPlan = (type: 'optimized' | 'baseline' = 'optimized') =>
  apiFetch<PlanResponse>(`/plans/latest?plan_type=${type}`);

// ── Planner review & approval workflow ──────────────────────────────────────
type ReviewMeta = { actor: string; note?: string | null };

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
