import type { PlanResponse } from '../api/types';

/** The objective profile a plan was generated with, so "Generate Plan" repeats it by default.
 * Plans created through the API record it in their CREATED audit entry; the plans made when a
 * dataset loads do not, and use fixed windows only on the demo fixture. */
export function profileOfPlan(plan: PlanResponse): string {
  const created = plan.audit_log?.find((entry) => entry.action === 'CREATED');
  const recorded = created?.after?.objective_profile;
  if (typeof recorded === 'string') return recorded;
  return plan.block_timing === 'fixed' ? 'fixed_windows' : 'balanced';
}
