import { useState } from 'react';
import { AlertTriangle, ArrowRight, ChevronDown, ChevronUp, Download, RefreshCcw, ShieldAlert } from 'lucide-react';
import { downloadContingencyDiffCsv, getPlanExportJsonUrl, getSpecificPlanScheduleCsvUrl } from '../api/ingestion';
import type { Department, EmergencyTaskInput, Severity, WhatIfReplanResponse } from '../api/types';
import { runWhatIfReplan } from '../api/whatIf';
import { PLANNER_ONLY_HINT, useAuth } from '../auth/context';
import { ReadOnlyNotice } from '../components/ReadOnlyNotice';
import { Page, PageHeader, ProcessStep } from '../components/layout';
import { Card, CardHeader, EmptyState, MetricStrip, PriorityBadge, SystemIndicators } from '../components/ui';
import { humanizeDefect, humanizeReason, KNOWN_DEFECT_TYPES } from '../lib/labels';

export default function WhatIfPage() {
  const { canSolve } = useAuth();
  const [task, setTask] = useState<EmergencyTaskInput>(DEFAULT_EMERGENCY_TASK);
  const [result, setResult] = useState<WhatIfReplanResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async () => {
    setLoading(true);
    setError(null);
    try {
      setResult(await runWhatIfReplan(task));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <Page>
      <PageHeader
        eyebrow="Emergency Scenario"
        title="What-If Replanning"
        subtitle="Inject an urgent defect and inspect the structured replan diff"
        right={<SystemIndicators />}
      />
      {!canSolve && <ReadOnlyNotice what="run what-if re-plans" />}
      <div className="process-strip">
        <ProcessStep title="01 BASELINE" detail="Current optimized plan" />
        <ArrowRight size={16} className="dim" />
        <ProcessStep title="02 INJECTION" detail="Inject emergency defect payload" />
        <ArrowRight size={16} className="dim" />
        <ProcessStep title="03 DIFF VIEW" detail="Replanned schedule with minimal churn" />
      </div>

      <div className="what-if-layout">
        <Card>
          <CardHeader title="Emergency Defect Input" sub="Unscheduled defect payload" right={<ShieldAlert size={16} />} />
          <div className="field">
            <span>Task ID</span>
            <input value={task.task_id} onChange={(event) => setTask({ ...task, task_id: event.target.value })} />
          </div>

          <div className="field">
            <span>Department</span>
            <select value={task.department} onChange={(event) => setTask({ ...task, department: event.target.value as Department })}>
              {EMERGENCY_DEPARTMENT_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>{option.label}</option>
              ))}
            </select>
          </div>

          <div className="field">
            <span>Severity</span>
            <select value={task.severity} onChange={(event) => setTask({ ...task, severity: event.target.value as Severity })}>
              {EMERGENCY_SEVERITY_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>{option.label}</option>
              ))}
            </select>
          </div>

          <div className="field">
            <span>Corridor ID</span>
            <input value={task.corridor_id} onChange={(event) => setTask({ ...task, corridor_id: event.target.value })} />
          </div>

          <div className="field">
            <span>Location</span>
            <input value={task.location} onChange={(event) => setTask({ ...task, location: event.target.value })} />
          </div>

          <div className="field">
            <span>Defect Type</span>
            <select value={task.defect_type} onChange={(event) => setTask({ ...task, defect_type: event.target.value })}>
              {KNOWN_DEFECT_TYPES.map((type) => (
                <option key={type} value={type}>{humanizeDefect(type)}</option>
              ))}
            </select>
          </div>

          <div className="slider-field">
            <span>Criticality ({task.criticality})</span>
            <div className="slider-container">
              <input
                type="range"
                min={0}
                max={100}
                value={task.criticality}
                onChange={(event) => setTask({ ...task, criticality: Number(event.target.value) })}
              />
              <PriorityBadge band={task.criticality >= 80 ? 'CRITICAL' : task.criticality >= 50 ? 'HIGH' : task.criticality >= 20 ? 'MEDIUM' : 'ROUTINE'} />
            </div>
          </div>

          <div className="field">
            <span>Estimated Duration (Minutes)</span>
            <input type="number" value={task.duration_minutes} onChange={(event) => setTask({ ...task, duration_minutes: Number(event.target.value) })} />
          </div>

          <div className="field">
            <span>Crew Required</span>
            <input type="number" value={task.crew_required} onChange={(event) => setTask({ ...task, crew_required: Number(event.target.value) })} />
          </div>

          <button
            className="primary-action"
            type="button"
            onClick={run}
            disabled={loading || !canSolve}
            title={canSolve ? undefined : PLANNER_ONLY_HINT}
            style={{ marginTop: 8 }}
          >
            {loading ? <RefreshCcw size={15} className="spin" /> : <AlertTriangle size={15} />}
            Inject Defect & Replan
          </button>
          {error && <div className="state-shell">{error}</div>}
        </Card>

        <div>
          {!result ? (
            <EmptyState label="Replan results will appear here after you submit an emergency defect." />
          ) : (
            <ReplanResultView result={result} task={task} />
          )}
        </div>
      </div>
    </Page>
  );
}

function ReplanResultView({ result, task }: { result: WhatIfReplanResponse; task: EmergencyTaskInput }) {
  const { canSolve } = useAuth();
  const [showUnchanged, setShowUnchanged] = useState(false);
  const [downloading, setDownloading] = useState(false);

  const beforeAvail = result.before.metrics.track_availability_pct;
  const afterAvail = result.after.metrics.track_availability_pct;

  const items = [
    { label: 'Before Track Availability', value: `${beforeAvail.toFixed(1)}%` },
    { label: 'After Track Availability', value: `${afterAvail.toFixed(1)}%` },
    { label: 'Displaced Tasks', value: result.diff.tasks_displaced.length, tone: result.diff.tasks_displaced.length > 0 ? ('danger' as const) : ('default' as const) },
    { label: 'Unchanged Tasks', value: result.diff.tasks_unchanged.length },
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 24 }}>
      <MetricStrip items={items} />

      <div className="action-row">
        <a className="secondary-action" href={getSpecificPlanScheduleCsvUrl(result.after.plan_id)} download>
          <Download size={13} /> Download Replanned Schedule (CSV)
        </a>
        <a className="secondary-action" href={getPlanExportJsonUrl(result.after.plan_id)} download>
          <Download size={13} /> Export Replanned Plan (JSON)
        </a>
        <button
          className="secondary-action"
          type="button"
          disabled={downloading || !canSolve}
          title={canSolve ? undefined : PLANNER_ONLY_HINT}
          onClick={async () => {
            setDownloading(true);
            try {
              await downloadContingencyDiffCsv(task);
            } finally {
              setDownloading(false);
            }
          }}
        >
          <Download size={13} /> {downloading ? 'Preparing Diff...' : 'Download Replan Diff (CSV)'}
        </button>
      </div>

      <Card>
        <CardHeader title="Structured Replan Diff View" sub={`${result.diff.previous_plan_id} → ${result.diff.new_plan_id}`} />

        <DiffGroup title="Newly Scheduled Tasks" changes={result.diff.tasks_added} />
        <DiffGroup title="Moved / Rescheduled Tasks" changes={result.diff.tasks_moved} />
        <DiffGroup title="Displaced Tasks" changes={result.diff.tasks_displaced} />

        <div style={{ marginTop: 12 }}>
          <button
            type="button"
            className="secondary-action"
            style={{ height: 32, fontSize: 11 }}
            onClick={() => setShowUnchanged(!showUnchanged)}
          >
            {showUnchanged ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
            {result.diff.tasks_unchanged.length} Unchanged Commitments
          </button>
          {showUnchanged && (
            <div className="plain-list" style={{ marginTop: 12 }}>
              {result.diff.tasks_unchanged.map((id) => (
                <div key={id} className="mono tiny">{id}</div>
              ))}
            </div>
          )}
        </div>
      </Card>
    </div>
  );
}

function DiffGroup({ title, changes }: { title: string; changes: { task_id: string; previous_block_id: string | null; new_block_id: string | null; reason: string }[] }) {
  return (
    <div className="diff-group">
      <div className="panel-title">{title} ({changes.length})</div>
      {changes.length === 0 ? <p className="dim tiny">No tasks in this category.</p> : changes.map((change) => (
        <div className="diff-card" key={`${title}-${change.task_id}`}>
          <div className="diff-head">
            <span className="mono strong">{change.task_id}</span>
            <div className="diff-route mono">
              <span>{change.previous_block_id ?? 'Unscheduled'}</span>
              <ArrowRight size={12} />
              <span>{change.new_block_id ?? 'Unscheduled'}</span>
            </div>
          </div>
          <p className="diff-reason">{humanizeReason(change.reason)}</p>
        </div>
      ))}
    </div>
  );
}
// Must match the backend Department / Severity enums; other values get a 422.
const EMERGENCY_DEPARTMENT_OPTIONS: { value: Department; label: string }[] = [
  { value: 'ENGINEERING', label: 'Engineering (ENG)' },
  { value: 'TRD', label: 'Traction Distribution (TRD)' },
  { value: 'S&T', label: 'Signals & Telecom (S&T)' },
];

const EMERGENCY_SEVERITY_OPTIONS: { value: Severity; label: string }[] = [
  { value: 'CRITICAL', label: 'Critical' },
  { value: 'MAJOR', label: 'Major' },
  { value: 'MINOR', label: 'Minor' },
  { value: 'ROUTINE', label: 'Routine' },
];

const DEFAULT_EMERGENCY_TASK: EmergencyTaskInput = {
  task_id: 'EMERGENCY-ENG-999',
  department: 'ENGINEERING',
  asset_id: 'TRK-KP-118',
  asset_type: 'RAIL_TRACK',
  corridor_id: 'KYN-PUN',
  location: 'KM 118/6',
  defect_type: 'SUDDEN_TRANSVERSE_RAIL_CRACK',
  severity: 'CRITICAL',
  criticality: 100,
  safety_risk: 100,
  duration_minutes: 120,
  crew_required: 4,
  traffic_criticality: 95,
  incompatible_tasks: [],
};
