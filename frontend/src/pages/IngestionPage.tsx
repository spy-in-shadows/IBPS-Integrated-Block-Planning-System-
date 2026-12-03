import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, CheckCircle2, Download, FileSpreadsheet, RefreshCcw, Upload } from 'lucide-react';
import { csvLimitError, fetchCleaningReport, getPlanExportJsonUrl, getSpecificPlanScheduleCsvUrl, getTemplateDownloadUrl, ingestCsv, resetToDemo } from '../api/ingestion';
import { fetchLatestPlan } from '../api/plans';
import type { CleaningReportResponse, PlanResponse } from '../api/types';
import { PLANNER_ONLY_HINT, useAuth } from '../auth/context';
import { ReadOnlyNotice } from '../components/ReadOnlyNotice';
import { Page, PageHeader } from '../components/layout';
import { Card, CardHeader, MetricStrip } from '../components/ui';
import { TRACK_AVAILABILITY_FORMULA } from '../lib/metrics';

export default function IngestionPage() {
  const { canEdit, canSolve } = useAuth();
  const navigate = useNavigate();
  const [tasksCsv, setTasksCsv] = useState('');
  const [blocksCsv, setBlocksCsv] = useState('');
  const [trainsCsv, setTrainsCsv] = useState('');
  const [loading, setLoading] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reportData, setReportData] = useState<CleaningReportResponse['report'] | null>(null);
  const [generatedPlan, setGeneratedPlan] = useState<PlanResponse | null>(null);
  // Progress while the server cleans rows and runs the solver (can take several seconds).
  const [ingestPhase, setIngestPhase] = useState<'idle' | 'solving' | 'loading-plan'>('idle');
  const [ingestStartedAt, setIngestStartedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (ingestStartedAt === null) return;
    const id = window.setInterval(() => setNow(Date.now()), 500);
    return () => window.clearInterval(id);
  }, [ingestStartedAt]);

  const elapsedSeconds = ingestStartedAt === null ? 0 : Math.max(0, Math.floor((now - ingestStartedAt) / 1000));

  useEffect(() => {
    fetchCleaningReport()
      .then((res) => {
        if (res.report) setReportData(res.report);
      })
      .catch(() => {});
  }, []);

  const handleFileUpload = (
    e: React.ChangeEvent<HTMLInputElement>,
    setter: React.Dispatch<React.SetStateAction<string>>
  ) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (event) => {
      setter(event.target?.result as string);
    };
    reader.readAsText(file);
  };

  const handleLoadSample = async () => {
    setLoading(true);
    setError(null);
    setMessage(null);
    try {
      const [tRes, bRes, trRes] = await Promise.all([
        fetch(getTemplateDownloadUrl('tasks')).then((r) => r.text()),
        fetch(getTemplateDownloadUrl('blocks')).then((r) => r.text()),
        fetch(getTemplateDownloadUrl('trains')).then((r) => r.text()),
      ]);
      setTasksCsv(tRes);
      setBlocksCsv(bRes);
      setTrainsCsv(trRes);
      setMessage('Sample CSV templates loaded into editor. Click "Validate, Clean & Ingest Railway Data" to run optimization.');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  const handleResetDemo = async () => {
    setResetting(true);
    setError(null);
    try {
      const res = await resetToDemo();
      setMessage(res.message);
      setReportData(null);
      setGeneratedPlan(null);
      setTasksCsv('');
      setBlocksCsv('');
      setTrainsCsv('');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setResetting(false);
    }
  };

  const handleIngest = async () => {
    if (!tasksCsv.trim()) {
      setError('Please provide at least a Maintenance Tasks CSV (via upload or paste).');
      return;
    }
    const limitError =
      csvLimitError('Tasks', tasksCsv) ?? csvLimitError('Blocks', blocksCsv) ?? csvLimitError('Trains', trainsCsv);
    if (limitError) {
      setError(limitError);
      return;
    }
    const startedAt = Date.now();
    setLoading(true);
    setError(null);
    setMessage(null);
    setNow(startedAt);
    setIngestStartedAt(startedAt);
    setIngestPhase('solving');
    try {
      const res = await ingestCsv({
        tasks_csv: tasksCsv,
        blocks_csv: blocksCsv.trim() ? blocksCsv : undefined,
        trains_csv: trainsCsv.trim() ? trainsCsv : undefined,
      });
      setMessage(res.message);
      setReportData(res.report);
      setIngestPhase('loading-plan');
      setGeneratedPlan(await fetchLatestPlan('optimized'));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
      setIngestPhase('idle');
      setIngestStartedAt(null);
    }
  };

  const ingesting = ingestPhase !== 'idle';

  const taskLines = tasksCsv.trim() ? tasksCsv.trim().split('\n').length - 1 : 0;
  const blockLines = blocksCsv.trim() ? blocksCsv.trim().split('\n').length - 1 : 0;
  const trainLines = trainsCsv.trim() ? trainsCsv.trim().split('\n').length - 1 : 0;

  const auditSummary = reportData?.summary;
  const auditMetrics = auditSummary ? [
    { label: 'Tasks Ingested', value: auditSummary.total_tasks_ingested },
    { label: 'Blocks Available', value: auditSummary.total_blocks_available },
    { label: 'Trains Timetabled', value: auditSummary.total_trains_scheduled },
    { label: 'Auto-Corrections', value: auditSummary.corrections_count },
    { label: 'Integrity Warnings', value: auditSummary.warnings_count, tone: auditSummary.warnings_count > 0 ? ('warning' as const) : ('default' as const) },
    { label: 'Rejected Rows', value: auditSummary.rejected_count, tone: auditSummary.rejected_count > 0 ? ('danger' as const) : ('default' as const) },
  ] : [];

  return (
    <Page>
      <PageHeader
        eyebrow="Divisional Data Administration"
        title="Data Ingestion & Integrity Audit"
        subtitle="Ingest Engineering (P-Way), S&T, and TRD maintenance requests, possession block windows, and timetables"
        right={
          <div style={{ display: 'flex', gap: 8 }}>
            <button
              type="button"
              className="secondary-action"
              onClick={handleResetDemo}
              disabled={resetting || ingesting || !canSolve}
              title={canSolve ? 'Reset system back to standard 29-task Central Railway demo fixture' : PLANNER_ONLY_HINT}
            >
              {resetting ? <RefreshCcw size={14} className="spin" /> : <RefreshCcw size={14} />}
              Reset to Demo Fixture
            </button>
          </div>
        }
      />

      <ReadOnlyNotice what={canSolve ? 'upload data' : 'upload data or reset the workspace'} />

      <div className="ingestion-flow" aria-label="Data to plan workflow">
        <div className={`flow-step ${!loading && !generatedPlan ? 'active' : ''}`}><span>1</span><div><strong>Upload data</strong><small>Tasks, blocks, timetable</small></div></div>
        <ArrowRight size={15} />
        <div className={`flow-step ${ingesting ? 'active' : ''}`}><span>2</span><div><strong>Validate and score</strong><small>Clean rows and calculate priority</small></div></div>
        <ArrowRight size={15} />
        <div className={`flow-step ${generatedPlan ? 'active' : ''}`}><span>3</span><div><strong>Review generated plan</strong><small>Open schedule and compare outcomes</small></div></div>
      </div>

      <details className="template-drawer">
        <summary><FileSpreadsheet size={14} /> Need a template? Download sample CSVs</summary>
        <div className="template-actions">
          <a href={getTemplateDownloadUrl('tasks')} className="secondary-action" download="ibps_tasks_template.csv">Tasks CSV</a>
          <a href={getTemplateDownloadUrl('blocks')} className="secondary-action" download="ibps_blocks_template.csv">Blocks CSV</a>
          <a href={getTemplateDownloadUrl('trains')} className="secondary-action" download="ibps_trains_template.csv">Trains CSV</a>
          <button type="button" className="secondary-action" onClick={handleLoadSample} disabled={loading}><FileSpreadsheet size={13} /> Load Central Railway sample</button>
        </div>
      </details>

      {message && !generatedPlan && (
        <div className="success-box" style={{ marginBottom: 20 }}>
          <span>{message}</span>
        </div>
      )}

      {error && (
        <div className="alert-box" style={{ marginBottom: 20 }}>
          <strong>Ingestion Error</strong>
          <span>{error}</span>
        </div>
      )}

      {generatedPlan && <GeneratedPlanResult plan={generatedPlan} report={reportData} navigate={navigate} />}

      {/* Ingestion Dropzone Station */}
      <div className="three-col">
        <Card>
          <CardHeader
            title="1. Maintenance Tasks CSV"
            sub="P-Way, S&T, and TRD maintenance requests (TMS / SMMS / TDMS)"
            right={<span className="mono dim tiny">{taskLines > 0 ? `${taskLines} rows detected` : 'Required'}</span>}
          />
          <div className="csv-dropcard">
            <div className="csv-file-bar">
              <label className="file-select-label">
                <Upload size={13} /> Upload .CSV File
                <input
                  type="file"
                  accept=".csv,text/csv"
                  className="hidden-file-input"
                  onChange={(e) => handleFileUpload(e, setTasksCsv)}
                />
              </label>
              <span className="dim tiny">or paste raw CSV text below</span>
            </div>
            <textarea
              className="csv-textarea"
              placeholder="Paste Task CSV here (Headers: Task ID, Department, Corridor, Defect Type, Severity, Duration, Crew...)"
              value={tasksCsv}
              onChange={(e) => setTasksCsv(e.target.value)}
            />
          </div>
        </Card>

        <Card>
          <CardHeader
            title="2. Block Windows CSV"
            sub="Track possession windows & capacity (Divisional Control Office)"
            right={<span className="mono dim tiny">{blockLines > 0 ? `${blockLines} rows` : 'Optional'}</span>}
          />
          <div className="csv-dropcard">
            <div className="csv-file-bar">
              <label className="file-select-label">
                <Upload size={13} /> Upload .CSV File
                <input
                  type="file"
                  accept=".csv,text/csv"
                  className="hidden-file-input"
                  onChange={(e) => handleFileUpload(e, setBlocksCsv)}
                />
              </label>
              <span className="dim tiny">or paste raw CSV text below</span>
            </div>
            <textarea
              className="csv-textarea"
              placeholder="Paste Block CSV here (Headers: Block ID, Corridor, Start Time, End Time, Available Capacity, Safety Constraints...)"
              value={blocksCsv}
              onChange={(e) => setBlocksCsv(e.target.value)}
            />
          </div>
        </Card>

        <Card>
          <CardHeader
            title="3. Train Timetable CSV"
            sub="Train movements & priority (COA / Operating Department)"
            right={<span className="mono dim tiny">{trainLines > 0 ? `${trainLines} rows` : 'Optional'}</span>}
          />
          <div className="csv-dropcard">
            <div className="csv-file-bar">
              <label className="file-select-label">
                <Upload size={13} /> Upload .CSV File
                <input
                  type="file"
                  accept=".csv,text/csv"
                  className="hidden-file-input"
                  onChange={(e) => handleFileUpload(e, setTrainsCsv)}
                />
              </label>
              <span className="dim tiny">or paste raw CSV text below</span>
            </div>
            <textarea
              className="csv-textarea"
              placeholder="Paste Train Timetable CSV here (Headers: Train ID, Corridor, Train Type, Direction, Start Time, End Time, Priority...)"
              value={trainsCsv}
              onChange={(e) => setTrainsCsv(e.target.value)}
            />
          </div>
        </Card>
      </div>

      <div style={{ marginTop: 20, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <p className="dim tiny">
          * Data cleaning automatically normalizes date formats, maps department aliases (P-Way, Signals, OHE), and checks for cyclic precedence.
        </p>
        <button
          type="button"
          className="primary-action"
          style={{ height: 40, padding: '0 24px' }}
          onClick={handleIngest}
          disabled={loading || !canEdit}
          title={canEdit ? undefined : PLANNER_ONLY_HINT}
        >
          {ingesting ? <RefreshCcw size={16} className="spin" /> : <Upload size={16} />}
          {ingesting ? 'Building your plan...' : 'Validate, Clean & Ingest Railway Data'}
        </button>
      </div>

      {ingesting && (
        <div className="ingest-progress" role="status" aria-live="polite">
          <div className="ingest-progress-head">
            <RefreshCcw size={14} className="spin" />
            <strong>
              {ingestPhase === 'solving'
                ? 'Cleaning rows, scoring priority and running the CP-SAT optimiser...'
                : 'Plan ready. Loading the generated schedule...'}
            </strong>
            <span className="mono dim tiny">{elapsedSeconds}s elapsed</span>
          </div>
          <div className="ingest-progress-track" aria-hidden="true" />
          <ol>
            <li className="done">1. Upload sent</li>
            <li className={ingestPhase === 'solving' ? 'current' : 'done'}>2. Validate, score and optimise</li>
            <li className={ingestPhase === 'loading-plan' ? 'current' : ''}>3. Load plan</li>
          </ol>
          <p className="dim tiny" style={{ margin: '8px 0 0' }}>
            Large datasets can take up to a minute. The rest of the app stays usable while this runs.
          </p>
        </div>
      )}

      {/* Cleaning & Verification Audit Terminal */}
      {reportData && (
        <div style={{ marginTop: 32 }}>
          <div className="section-divider" style={{ borderTop: '2px solid var(--rule-strong)', paddingTop: 20, marginBottom: 20 }}>
            <div className="panel-title-main" style={{ fontSize: 16 }}>Data Cleaning & Integrity Audit Report</div>
            <div className="dim tiny">Automated corrections, validation warnings, and rejected rows from last ingestion</div>
          </div>

          <MetricStrip items={auditMetrics} />

          {/* Auto-Corrections Table */}
          {reportData.tasks.corrections && reportData.tasks.corrections.length > 0 && (
            <Card style={{ marginTop: 20 }}>
              <CardHeader
                title="Field Normalizations & Auto-Corrections"
                sub={`${reportData.tasks.corrections.length} fields automatically standardized for solver compatibility`}
              />
              <div className="table-wrap">
                <table className="audit-table">
                  <thead>
                    <tr>
                      <th>Row</th>
                      <th>Field</th>
                      <th>Raw Input Value</th>
                      <th>Cleaned / Standardized Output</th>
                      <th>Operational Rationale</th>
                    </tr>
                  </thead>
                  <tbody>
                    {reportData.tasks.corrections.map((corr, idx) => (
                      <tr key={idx}>
                        <td className="mono strong">{corr.row}</td>
                        <td className="mono">{corr.field}</td>
                        <td className="dim mono">{corr.original || '(empty)'}</td>
                        <td className="mono strong">{corr.corrected}</td>
                        <td>{corr.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}

          {/* Warnings Table */}
          {reportData.tasks.warnings && reportData.tasks.warnings.length > 0 && (
            <Card style={{ marginTop: 20 }}>
              <CardHeader
                title="Integrity Warnings & Precedence Graph Adjustments"
                sub="Non-fatal observations detected during verification"
              />
              <div className="table-wrap">
                <table className="audit-table">
                  <thead>
                    <tr>
                      <th>Task ID / Row</th>
                      <th>Integrity Warning Observation</th>
                    </tr>
                  </thead>
                  <tbody>
                    {reportData.tasks.warnings.map((warn, idx) => (
                      <tr key={idx}>
                        <td className="mono strong">{warn.task_id || `Row ${warn.row}`}</td>
                        <td className="text-accent">{warn.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}

          {/* Rejected Rows Table */}
          {reportData.tasks.rejected_rows && reportData.tasks.rejected_rows.length > 0 && (
            <Card style={{ marginTop: 20 }}>
              <CardHeader
                title="Rejected Rows (Excluded from Scheduling)"
                sub="Records that violated fatal constraints (e.g. duplicate IDs, malformed time ranges)"
              />
              <div className="table-wrap">
                <table className="audit-table">
                  <thead>
                    <tr>
                      <th>Row Number</th>
                      <th>Task ID</th>
                      <th>Rejection Reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {reportData.tasks.rejected_rows.map((rej, idx) => (
                      <tr key={idx}>
                        <td className="mono strong">{rej.row}</td>
                        <td className="mono text-accent">{rej.task_id || 'NA'}</td>
                        <td className="text-accent">{rej.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}

          <div style={{ marginTop: 24, textAlign: 'right' }}>
            <button
              type="button"
              className="primary-action"
              style={{ height: 40, padding: '0 24px' }}
              onClick={() => navigate('/tasks')}
            >
              Open Workbank
            </button>
          </div>
        </div>
      )}
    </Page>
  );
}

function GeneratedPlanResult({
  plan,
  report,
  navigate,
}: {
  plan: PlanResponse;
  report: CleaningReportResponse['report'] | null;
  navigate: (to: string) => void;
}) {
  const processedTasks = report?.summary.total_tasks_ingested ?? plan.metrics.total_tasks;

  return (
    <section className="generated-plan-result" aria-live="polite">
      <div className="generated-plan-heading">
        <div className="generated-plan-icon"><CheckCircle2 size={22} /></div>
        <div>
          <div className="section-kicker">Planning complete</div>
          <h2>Plan generated successfully</h2>
          <p>
            Your railway data was cleaned, scored, and passed through the optimizer. The generated schedule is ready for review.
          </p>
        </div>
        <span className="generated-plan-status">ACTIVE PLAN</span>
      </div>

      <div className="generated-plan-meta">
        <span className="mono">{plan.plan_id}</span>
        <span>{plan.solver_status} solver result</span>
        <span>{processedTasks} task records processed</span>
      </div>

      <div className="generated-plan-kpis">
        <div className="generated-plan-kpi">
          <span>Scheduled tasks</span>
          <strong>{plan.scheduled_tasks_count}</strong>
        </div>
        <div className="generated-plan-kpi">
          <span>Needs review</span>
          <strong>{plan.unscheduled_tasks_count}</strong>
        </div>
        <div className="generated-plan-kpi">
          <span>Critical defects cleared</span>
          <strong>{plan.metrics.critical_tasks_completed}</strong>
        </div>
        <div className="generated-plan-kpi" title={TRACK_AVAILABILITY_FORMULA}>
          <span>Track availability</span>
          <strong>{plan.metrics.track_availability_pct.toFixed(1)}%</strong>
        </div>
      </div>

      <div className="generated-plan-actions">
        <button type="button" className="primary-action" onClick={() => navigate('/blocks')}>
          View Generated Schedule <ArrowRight size={14} />
        </button>
        <button type="button" className="secondary-action" onClick={() => navigate('/comparison')}>
          Compare With Best of 3 Baselines
        </button>
        <button type="button" className="secondary-action" onClick={() => navigate('/tasks')}>
          Review Workbank
        </button>
        <a href={getSpecificPlanScheduleCsvUrl(plan.plan_id)} className="secondary-action" download>
          <Download size={13} /> Download Schedule
        </a>
        <a href={getPlanExportJsonUrl(plan.plan_id)} className="secondary-action" download>
          <Download size={13} /> Export Plan JSON
        </a>
      </div>
    </section>
  );
}
