import { useState } from 'react';
import { fetchBlocks } from '../api/blocks';
import { useAsync } from '../hooks/useAsync';
import { lineLabel } from '../lib/labels';
import { CheckCircle2, Lock, Move, Pin, PinOff, RefreshCcw, RotateCcw, ShieldCheck, XCircle } from 'lucide-react';
import { ApiError } from '../api/client';
import { APPROVE_NEEDS_PLANNER_HINT, useAuth } from '../auth/context';
import { ReadOnlyNotice } from './ReadOnlyNotice';
import { RAILWAY_TIME_ZONE } from '../lib/format';
import { fetchFeasibleBlocks, moveTask, pinTask, reoptimizePlan, setPlanStatus, unpinTask } from '../api/plans';
import type { FeasibleBlockOption, PlanAuditEntry, PlanResponse, PlanStatus } from '../api/types';
import { Card, CardHeader, EmptyState, StatusBadge } from './ui';

function formatStamp(value: string | null) {
  if (!value) return '';
  return new Date(value).toLocaleString('en-IN', {
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: RAILWAY_TIME_ZONE,
  });
}

function formatState(state: Record<string, unknown>) {
  const parts = Object.entries(state).map(([key, value]) => {
    const shown = Array.isArray(value) ? (value.length ? value.join(', ') : 'none') : value ?? 'none';
    return `${key.replace(/_/g, ' ')}: ${String(shown)}`;
  });
  return parts.length ? parts.join(' | ') : '—';
}

type ReviewError = { message: string; reasons: string[] };
type MoveState = { taskId: string; options: FeasibleBlockOption[] | null; target: string };

/**
 * Planner review step: pin / move tasks, change the plan status, re-optimise with pins
 * as hard constraints, and read the audit log. Only DRAFT plans can be edited;
 * APPROVED plans are read-only. Only a logged-in PLANNER sees the editing controls;
 * the server records that planner as the actor and approver.
 */
export function PlanReviewPanel({ plan, onPlanChange }: { plan: PlanResponse | null; onPlanChange: (plan: PlanResponse) => void }) {
  const { user, canEdit } = useAuth();
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ReviewError | null>(null);
  const [move, setMove] = useState<MoveState | null>(null);
  // Line of each block (UP, DN or both), shown next to the task's block.
  const blockList = useAsync(() => fetchBlocks(), plan?.plan_id ?? '');
  const lineOf: Record<string, string> = Object.fromEntries((blockList.data ?? []).map((b) => [b.block_id, b.line]));

  if (!plan) {
    return (
      <Card>
        <CardHeader title="Planner Review & Approval" sub="No plan loaded" />
        <EmptyState label="Generate or load a plan to review it." />
      </Card>
    );
  }

  const status = plan.status;
  const editable = status === 'DRAFT' && canEdit;
  const pins = plan.pinned_assignments;
  const pinCount = Object.keys(pins).length;

  const run = async (action: () => Promise<PlanResponse>) => {
    setBusy(true);
    setError(null);
    try {
      const updated = await action();
      onPlanChange(updated);
      setNote('');
      setMove(null);
    } catch (err) {
      const reasons = err instanceof ApiError ? err.reasons : [];
      setError({ message: (err as Error).message, reasons });
    } finally {
      setBusy(false);
    }
  };

  const meta = () => ({ note: note.trim() || null });
  const changeStatus = (next: PlanStatus) => run(() => setPlanStatus(plan.plan_id, { ...meta(), status: next }));

  const openMove = async (taskId: string) => {
    setError(null);
    setMove({ taskId, options: null, target: '' });
    try {
      const options = await fetchFeasibleBlocks(plan.plan_id, taskId);
      const first = options.find((o) => o.feasible && !o.is_current);
      setMove({ taskId, options, target: first?.block_id ?? '' });
    } catch (err) {
      setMove(null);
      setError({ message: (err as Error).message, reasons: [] });
    }
  };

  const rows = [
    ...[...plan.scheduled_tasks]
      .sort((a, b) => a.block_id.localeCompare(b.block_id) || a.task_id.localeCompare(b.task_id))
      .map((st) => ({ taskId: st.task_id, blockId: st.block_id as string | null })),
    ...plan.unscheduled_tasks.map((taskId) => ({ taskId, blockId: null as string | null })),
  ];
  const audit: PlanAuditEntry[] = [...plan.audit_log].reverse();

  return (
    <div className="two-col wide-left">
      <Card>
        <CardHeader
          title="Planner Review & Approval"
          sub={`${plan.plan_id} | ${pinCount} pinned task${pinCount === 1 ? '' : 's'}`}
          right={<StatusBadge status={status} />}
        />

        {status === 'APPROVED' && (
          <div className="success-box" style={{ marginBottom: 12 }}>
            <Lock size={14} /> Approved by <strong>{plan.approved_by}</strong> on {formatStamp(plan.approved_at)}. This plan is read-only.
            {plan.status_note && <div className="dim">Note: {plan.status_note}</div>}
          </div>
        )}
        {status === 'REVIEWED' && (
          <div className="alert-box" style={{ marginBottom: 12 }}>Reviewed: approve or reject it, or send it back to draft to make changes.</div>
        )}
        {status === 'REJECTED' && (
          <div className="alert-box" style={{ marginBottom: 12 }}>
            Rejected{plan.status_note ? `: ${plan.status_note}` : ''}. Reopen it as a draft to edit, or re-optimise into a new draft.
          </div>
        )}

        {status !== 'APPROVED' && !canEdit && (
          <>
            <ReadOnlyNotice what="review, edit or approve plans" />
            {/* Approval stays visible but locked: the span carries the tooltip, since some
                browsers show no tooltip on a disabled button. */}
            <div className="action-row" style={{ marginTop: 12 }}>
              <span title={APPROVE_NEEDS_PLANNER_HINT} data-testid="approve-locked">
                <button className="primary-action" type="button" disabled aria-label={`Approve (${APPROVE_NEEDS_PLANNER_HINT})`}>
                  <CheckCircle2 size={13} /> Approve
                </button>
              </span>
            </div>
          </>
        )}

        {status !== 'APPROVED' && canEdit && (
          <>
            <div className="form-grid">
              <label className="field">
                <span>Acting As</span>
                <input value={user?.display_name ?? ''} readOnly title="Recorded in the audit log and as approver" />
              </label>
              <label className="field">
                <span>Note (audit log)</span>
                <input value={note} maxLength={1000} placeholder="Optional" onChange={(event) => setNote(event.target.value)} />
              </label>
            </div>
            <div className="action-row" style={{ marginTop: 12 }}>
              {status === 'DRAFT' && (
                <button className="secondary-action" type="button" disabled={busy} onClick={() => changeStatus('REVIEWED')}>
                  <ShieldCheck size={13} /> Mark Reviewed
                </button>
              )}
              {status === 'REVIEWED' && (
                <button className="primary-action" type="button" disabled={busy} onClick={() => changeStatus('APPROVED')}>
                  <CheckCircle2 size={13} /> Approve
                </button>
              )}
              {(status === 'DRAFT' || status === 'REVIEWED') && (
                <button className="secondary-action" type="button" disabled={busy} onClick={() => changeStatus('REJECTED')}>
                  <XCircle size={13} /> Reject
                </button>
              )}
              {(status === 'REVIEWED' || status === 'REJECTED') && (
                <button className="secondary-action" type="button" disabled={busy} onClick={() => changeStatus('DRAFT')}>
                  <RotateCcw size={13} /> Back to Draft
                </button>
              )}
              <button
                className="secondary-action"
                type="button"
                disabled={busy}
                title="Solve again with every pin as a hard constraint; the result is a new draft plan"
                onClick={() => run(() => reoptimizePlan(plan.plan_id, meta()))}
              >
                <RefreshCcw size={13} className={busy ? 'spin' : undefined} /> Re-optimise with {pinCount} pin{pinCount === 1 ? '' : 's'}
              </button>
            </div>
          </>
        )}

        {error && (
          <div className="alert-box" role="alert" style={{ marginTop: 12 }}>
            <strong>{error.message}</strong>
            {error.reasons.length > 0 && (
              <ul className="plain-list">
                {error.reasons.map((reason) => <li key={reason} className="mono tiny">{reason}</li>)}
              </ul>
            )}
          </div>
        )}

        <div className="table-wrap" style={{ marginTop: 14 }}>
          <table>
            <thead>
              <tr>
                <th>Task ID</th>
                <th>Block</th>
                <th>Line</th>
                <th>Pinned</th>
                {editable && <th>Actions</th>}
              </tr>
            </thead>
            <tbody>
              {rows.map(({ taskId, blockId }) => {
                const pinnedTo = pins[taskId];
                const moving = move?.taskId === taskId ? move : null;
                const choices = moving?.options?.filter((o) => o.feasible && !o.is_current) ?? [];
                return (
                  <tr key={taskId}>
                    <td className="mono">{taskId}</td>
                    <td className="mono">{blockId ?? <span className="dim">Unscheduled</span>}</td>
                    <td className="mono">{blockId && lineOf[blockId] ? lineLabel(lineOf[blockId]) : <span className="dim">—</span>}</td>
                    <td>{pinnedTo ? <span className="mono"><Pin size={12} /> {pinnedTo}</span> : <span className="dim">—</span>}</td>
                    {editable && (
                      <td>
                        {moving ? (
                          <div className="action-row">
                            {moving.options === null ? (
                              <span className="dim tiny">Checking blocks...</span>
                            ) : choices.length === 0 ? (
                              <span className="dim tiny">No feasible block with room</span>
                            ) : (
                              <select
                                aria-label={`Move ${taskId} to block`}
                                value={moving.target}
                                onChange={(event) => setMove({ ...moving, target: event.target.value })}
                              >
                                {choices.map((o) => (
                                  <option key={o.block_id} value={o.block_id}>
                                    {o.block_id} | {o.corridor_id} {lineLabel(o.line)} | {formatStamp(o.start_time)}
                                  </option>
                                ))}
                              </select>
                            )}
                            <button
                              className="secondary-action"
                              type="button"
                              disabled={busy || !moving.target}
                              onClick={() => run(() => moveTask(plan.plan_id, { ...meta(), task_id: taskId, new_block_id: moving.target }))}
                            >
                              Apply
                            </button>
                            <button className="secondary-action" type="button" onClick={() => setMove(null)}>Cancel</button>
                          </div>
                        ) : (
                          <div className="action-row">
                            {pinnedTo ? (
                              <button className="secondary-action" type="button" disabled={busy} onClick={() => run(() => unpinTask(plan.plan_id, { ...meta(), task_id: taskId }))}>
                                <PinOff size={13} /> Unpin
                              </button>
                            ) : (
                              <button
                                className="secondary-action"
                                type="button"
                                disabled={busy || !blockId}
                                title={blockId ? `Keep ${taskId} in ${blockId} when re-optimising` : 'Move the task into a block first'}
                                onClick={() => run(() => pinTask(plan.plan_id, { ...meta(), task_id: taskId }))}
                              >
                                <Pin size={13} /> Pin
                              </button>
                            )}
                            <button
                              className="secondary-action"
                              type="button"
                              disabled={busy || Boolean(pinnedTo)}
                              title={pinnedTo ? 'Unpin the task before moving it' : 'Choose from blocks that pass every check'}
                              onClick={() => openMove(taskId)}
                            >
                              <Move size={13} /> Move
                            </button>
                          </div>
                        )}
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      <Card>
        <CardHeader title="Audit Log" sub="Who changed what, and when (newest first)" />
        {audit.length === 0 ? (
          <EmptyState label="No planner actions yet." detail="Pins, moves, status changes and re-optimisations are recorded here." />
        ) : (
          <div className="summary-list">
            {audit.map((entry, index) => (
              <div className="summary-row" key={`${entry.timestamp}-${index}`}>
                <div>
                  <label>
                    {entry.action.replace(/_/g, ' ')}
                    {entry.task_id ? ` · ${entry.task_id}` : ''}
                  </label>
                  <p className="mono tiny">{formatState(entry.before)} → {formatState(entry.after)}</p>
                  {entry.note && <p>Note: {entry.note}</p>}
                </div>
                <div style={{ textAlign: 'right' }}>
                  <strong>{entry.actor}</strong>
                  <div className="dim tiny">{formatStamp(entry.timestamp)}</div>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
