import { useState } from 'react';
import { Download, Play } from 'lucide-react';
import { Link } from 'react-router-dom';
import { getRollingBlockProgrammeUrl } from '../api/ingestion';
import { fetchJointPlan, loadJointPlan } from '../api/jointPlan';
import type { JointBlock, JointLine, JointPlanResponse, JointSection, PlanTotals, WeeklyPlan } from '../api/jointPlan';
import { PLANNER_ONLY_HINT, useAuth } from '../auth/context';
import { Drawer, Info, Page, PageHeader } from '../components/layout';
import { Card, CardHeader, DeptBadge, EmptyState, ErrorState, InsightList, Loader, MetricStrip } from '../components/ui';
import { useAsync } from '../hooks/useAsync';
import { RAILWAY_TIME_ZONE, formatDate } from '../lib/format';
import { humanizeDefect, titleStatus } from '../lib/labels';

const DAY_MS = 24 * 3600 * 1000;

const LINE_LABELS: Record<JointLine, string> = { DN: 'To Nagpur', UP: 'To Durg', BOTH: 'Both lines' };

const AUDIT_URL =
  'https://d1jmc0u14z2tmp.cloudfront.net/uploads/download_audit_report/2021/Chapter%202-0624d8042c49185.46299461.pdf';

const dayLabel = (value: string) =>
  new Date(value).toLocaleDateString('en-IN', { weekday: 'short', day: '2-digit', month: 'short', timeZone: RAILWAY_TIME_ZONE });

/** 24-hour clock, as in the working time table. */
const clock = (value: string) =>
  new Date(value).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: RAILWAY_TIME_ZONE });

const minutesBetween = (start: string, end: string) => Math.round((Date.parse(end) - Date.parse(start)) / 60000);

export default function JointPlanPage() {
  const { canSolve } = useAuth();
  const state = useAsync(fetchJointPlan);
  const [loaded, setLoaded] = useState<JointPlanResponse | null>(null);
  const [planning, setPlanning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setPlanning(true);
    setError(null);
    try {
      setLoaded(await loadJointPlan());
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setPlanning(false);
    }
  };

  const data = loaded ?? state.data;
  const plan = data?.plan ?? null;

  return (
    <Page>
      <PageHeader
        eyebrow="Durg – Nagpur"
        title="Joint Weekly Plan"
        subtitle="One plan for Engineering, S&T and TRD, made before anyone asks for a block. Real 2022-23 windows, made-up jobs."
        right={plan && (
          <a className="secondary-action" href={getRollingBlockProgrammeUrl(plan.plan_id, 'csv')}>
            <Download size={13} /> Download plan (CSV)
          </a>
        )}
      />
      {error && <div className="alert-box" role="alert">{error}</div>}
      {!data && (state.error ? <ErrorState message={state.error} /> : <Loader label="Loading the line..." />)}
      {planning && <Loader label="Planning the week. This can take up to a minute..." />}
      {data && !plan && !planning && (
        <Card>
          <CardHeader title="The week is not planned yet" />
          <p className="joint-text">
            IBPS will load the pending jobs of all three departments and fit them into the line&apos;s maintenance windows.
            This replaces the data and plans now in your workspace.
          </p>
          <button
            type="button" className="primary-action" onClick={load}
            disabled={!canSolve} title={canSolve ? undefined : PLANNER_ONLY_HINT}
          >
            <Play size={13} /> Plan the week
          </button>
        </Card>
      )}
      {data && plan && !planning && <PlanView plan={plan} sections={data.sections} />}
      {data && !planning && (
        <Card>
          <CardHeader title="What this plan assumes" />
          <InsightList items={data.assumptions} />
          <p className="joint-text">
            Windows: <a href={data.source_url} target="_blank" rel="noreferrer">{data.source}</a>
          </p>
        </Card>
      )}
    </Page>
  );
}

function PlanView({ plan, sections }: { plan: WeeklyPlan; sections: JointSection[] }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const { ibps } = plan;
  const open = plan.blocks.find((block) => block.block_id === openId);
  const nameOf = (id: string) => sections.find((section) => section.section_id === id)?.name ?? id;

  return (
    <>
      <Card>
        <CardHeader
          title="The week at a glance"
          sub={`${plan.plan_id} · ${titleStatus(plan.status)}`}
          right={<Link className="secondary-action" to="/planning">Review and approve</Link>}
        />
        <MetricStrip
          items={[
            { label: 'Jobs planned', value: ibps.jobs_planned, unit: ` of ${plan.jobs_total}` },
            { label: 'Urgent jobs planned', value: ibps.urgent_planned, unit: ` of ${plan.urgent_total}` },
            { label: 'Blocks shared by departments', value: ibps.joint_blocks, unit: ` of ${ibps.blocks}` },
            { label: 'Line closed', value: ibps.line_hours.toFixed(1), unit: ' h' },
          ]}
        />
      </Card>

      <Comparison plan={plan} />

      <Card>
        <CardHeader title="Proposed blocks" sub="Select a block to see its jobs. Shared blocks are filled." />
        <WeekBoard plan={plan} sections={sections} onOpen={setOpenId} />
      </Card>

      <Card>
        <CardHeader title="Jobs left out" sub={`${plan.unplanned.length} of ${plan.jobs_total} jobs`} />
        {plan.unplanned.length === 0 ? <EmptyState label="Every job is planned." detail="No job was left out this week." /> : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Job</th><th>Where</th><th>Why it is left out</th><th>What to do</th></tr></thead>
              <tbody>
                {plan.unplanned.map(({ job, reason, next_step }) => (
                  <tr key={job.job_id}>
                    <td>
                      <DeptBadge dept={job.department} /> <span className="mono strong">{job.job_id}</span>
                      <div>{humanizeDefect(job.work)}, {job.duration_min} min{job.urgent ? ', urgent' : ''}</div>
                    </td>
                    <td>{job.section_name}<div className="joint-muted">{LINE_LABELS[job.line]}</div></td>
                    <td>{reason}</td>
                    <td>{next_step}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {open && (
        <Drawer title={nameOf(open.section_id)} onClose={() => setOpenId(null)}>
          <BlockDetail block={open} />
        </Drawer>
      )}
    </>
  );
}

/** Both versions of today's method are always shown together: the saving depends on which is closer to practice. */
function Comparison({ plan }: { plan: WeeklyPlan }) {
  const { ibps } = plan;
  const row = (label: string, totals: PlanTotals) => {
    const change = totals.line_hours ? (ibps.line_hours / totals.line_hours - 1) * 100 : 0;
    return (
      <tr>
        <th scope="row">{label}</th>
        <td>{totals.jobs_planned}</td>
        <td>{totals.joint_blocks} of {totals.blocks}</td>
        <td>{totals.line_hours.toFixed(1)} h</td>
        <td className="strong">{Math.abs(change).toFixed(1)}% {change > 0 ? 'more' : 'less'}</td>
      </tr>
    );
  };

  return (
    <Card>
      <CardHeader title="Compared with departments planning alone" sub="The same made-up jobs in the same windows" />
      <div className="table-wrap">
        <table className="joint-comparison">
          <thead>
            <tr><th>If departments</th><th>Jobs planned</th><th>Shared blocks</th><th>Line closed</th><th>IBPS closes the line</th></tr>
          </thead>
          <tbody>
            {row('Share a block by chance', plan.departments_alone)}
            {row('Never share a block', plan.departments_never_share)}
          </tbody>
        </table>
      </div>
      <p className="joint-text">
        Closing both lines for an hour counts as two hours. Real practice probably lies between the two rows: the national
        auditor found that 2.2% of blocks were shared in 11 railway zones in March 2019 (<a
          href={AUDIT_URL} target="_blank" rel="noreferrer"
        >CAG Report 22 of 2021, chapter 2</a>). Railways have been told to combine blocks since.
      </p>
    </Card>
  );
}

function WeekBoard({ plan, sections, onOpen }: { plan: WeeklyPlan; sections: JointSection[]; onOpen: (id: string) => void }) {
  const first = Date.parse(plan.week_start);
  const days = Array.from({ length: Math.round((Date.parse(plan.week_end) - first) / DAY_MS) }, (_, i) =>
    new Date(first + i * DAY_MS).toISOString());

  return (
    <div className="table-wrap">
      <table className="joint-board">
        <thead>
          <tr><th>Section and daily windows</th>{days.map((day) => <th key={day}>{dayLabel(day)}</th>)}</tr>
        </thead>
        <tbody>
          {sections.map((section) => {
            const blocks = plan.blocks.filter((block) => block.section_id === section.section_id);
            return (
              <tr key={section.section_id}>
                <th scope="row">
                  <span className="joint-section-name">{section.name}</span>
                  {section.windows.map((w) => (
                    <span key={w.line} className="joint-muted">{LINE_LABELS[w.line]} {w.start}–{w.end}</span>
                  ))}
                  <span className="joint-muted">
                    {section.both_lines_minutes ? `Both lines: up to ${section.both_lines_minutes} min` : 'Both lines: no shared window'}
                  </span>
                </th>
                {days.map((day) => (
                  <td key={day}>
                    {blocks.filter((block) => formatDate(block.start) === formatDate(day)).map((block) => (
                      <button
                        key={block.block_id} type="button" onClick={() => onOpen(block.block_id)}
                        className={`joint-block${block.departments.length > 1 ? ' is-joint' : ''}`}
                        aria-label={`${section.name}, ${LINE_LABELS[block.line]}, ${dayLabel(block.start)} ${clock(block.start)} to ${clock(block.end)}, ${block.jobs.length} jobs`}
                      >
                        <span className="mono strong">{clock(block.start)}–{clock(block.end)}</span>
                        <span>{LINE_LABELS[block.line]}</span>
                        <span className="dept-stack">{block.departments.map((dept) => <DeptBadge key={dept} dept={dept} />)}</span>
                      </button>
                    ))}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function BlockDetail({ block }: { block: JointBlock }) {
  return (
    <div className="drawer-stack">
      <div className="detail-grid">
        <Info label="Line to close" value={LINE_LABELS[block.line]} />
        <Info label="Day" value={dayLabel(block.start)} />
        <Info label="Block" value={`${clock(block.start)}–${clock(block.end)} (${minutesBetween(block.start, block.end)} min)`} />
        <Info label="Window it fits in" value={`${clock(block.window_start)}–${clock(block.window_end)}`} />
      </div>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Job</th><th>Work</th><th>Time</th><th>Finish by</th></tr></thead>
          <tbody>
            {block.jobs.map((job) => (
              <tr key={job.job_id}>
                <td><DeptBadge dept={job.department} /> <span className="mono">{job.job_id}</span></td>
                <td>
                  {humanizeDefect(job.work)}
                  <div className="joint-muted">
                    {[job.urgent && 'Urgent', job.overdue_days > 0 && `${job.overdue_days} days overdue`].filter(Boolean).join(', ')}
                  </div>
                </td>
                <td className="mono">{clock(job.start)}–{clock(job.end)}</td>
                <td>{dayLabel(job.deadline)}, {clock(job.deadline)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
