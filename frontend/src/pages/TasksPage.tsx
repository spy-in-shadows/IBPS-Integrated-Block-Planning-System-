import { useState } from 'react';
import { Filter, Search } from 'lucide-react';
import { fetchTaskDetail, fetchTasks } from '../api/tasks';
import type { TaskDetailResponse } from '../api/types';
import { Drawer, Info, Page, PageHeader, Select, StatusTag } from '../components/layout';
import { Card, CardHeader, DeptBadge, ErrorState, LabeledBarList, Loader, PriorityBadge, StatusBadge, SystemIndicators } from '../components/ui';
import { useAsync } from '../hooks/useAsync';
import { setFilter, unique } from '../lib/collections';
import { formatDate, formatDateTime, formatTime } from '../lib/format';
import { humanizeDefect, humanizeReason } from '../lib/labels';

export default function TasksPage() {
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const state = useAsync(() => fetchTasks(filters), JSON.stringify(filters));

  const tasks = state.data ?? [];
  const corridors = unique(tasks.map((task) => task.corridor_id));

  return (
    <Page>
      <PageHeader
        eyebrow="Maintenance Workbank"
        title="Tasks"
        subtitle="Prioritized Engineering, TRD, and S&T maintenance requests"
        right={<SystemIndicators />}
      />
      <Card>
        <CardHeader title="Filters" sub="Search and filter tasks" right={<Filter size={16} />} />
        <div className="filters">
          <label className="search-box">
            <Search size={15} />
            <input
              placeholder="Search task ID, asset, location, defect..."
              value={filters.search ?? ''}
              onChange={(event) => setFilter(setFilters, 'search', event.target.value)}
            />
          </label>
          <Select
            label="Department"
            value={filters.department ?? ''}
            options={[
              { label: 'All Departments', value: '' },
              { label: 'Engineering (ENG)', value: 'ENGINEERING' },
              { label: 'Traction Distribution (TRD)', value: 'TRD' },
              { label: 'Signals & Telecom (S&T)', value: 'S&T' },
            ]}
            onChange={(value) => setFilter(setFilters, 'department', value)}
          />
          <Select
            label="Priority"
            value={filters.priority_band ?? ''}
            options={[
              { label: 'All Priorities', value: '' },
              { label: 'Critical', value: 'CRITICAL' },
              { label: 'High', value: 'HIGH' },
              { label: 'Medium', value: 'MEDIUM' },
              { label: 'Routine', value: 'ROUTINE' },
            ]}
            onChange={(value) => setFilter(setFilters, 'priority_band', value)}
          />
          <Select
            label="Status"
            value={filters.status ?? ''}
            options={[
              { label: 'All Statuses', value: '' },
              { label: 'Scheduled', value: 'SCHEDULED' },
              { label: 'Unscheduled', value: 'UNSCHEDULED' },
            ]}
            onChange={(value) => setFilter(setFilters, 'status', value)}
          />
          <Select
            label="Corridor"
            value={filters.corridor ?? ''}
            options={[{ label: 'All Corridors', value: '' }, ...corridors.map((c) => ({ label: c, value: c }))]}
            onChange={(value) => setFilter(setFilters, 'corridor', value)}
          />
          <label className="field compact-field">
            <span>Station / KM</span>
            <input
              placeholder="e.g. Kalyan or KM 62"
              value={filters.location ?? ''}
              onChange={(event) => setFilter(setFilters, 'location', event.target.value)}
            />
          </label>
        </div>
      </Card>

      <Card>
        <CardHeader title="Task Register" sub={`${tasks.length} task records returned by API`} />
        {state.loading ? <Loader label="Loading tasks..." /> : state.error ? <ErrorState message={state.error} /> : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Task ID</th>
                  <th>Dept</th>
                  <th>Activity / Defect</th>
                  <th>Corridor</th>
                  <th className="text-right">Urgency Score</th>
                  <th>Priority Band</th>
                  <th>Severity</th>
                  <th>Deadline</th>
                  <th className="text-right">Duration</th>
                  <th className="text-right">Crew</th>
                  <th>Status</th>
                  <th>Assigned Block</th>
                </tr>
              </thead>
              <tbody>
                {tasks.map((task) => (
                  <tr key={task.task_id} onClick={() => setSelectedId(task.task_id)} className="clickable-row">
                    <td className="mono strong">{task.task_id}</td>
                    <td><DeptBadge dept={task.department} /></td>
                    <td>
                      <div>{humanizeDefect(task.defect_type)}</div>
                      <div className="dim tiny">{task.asset_id} | {task.location}</div>
                    </td>
                    <td className="mono">{task.corridor_id}</td>
                    <td className="text-right mono strong" style={{ fontSize: 13, color: (task.priority_score ?? 0) >= 80 ? 'var(--accent)' : 'inherit' }}>
                      {task.priority_score?.toFixed(1) ?? '—'}
                    </td>
                    <td><PriorityBadge band={task.priority_band} /></td>
                    <td>{task.severity}</td>
                    <td>{formatDate(task.deadline)}</td>
                    <td className="text-right mono">{task.estimated_duration_min} min</td>
                    <td className="text-right mono">{task.crew_required}</td>
                    <td><StatusBadge status={task.status} /></td>
                    <td className="mono dim">{task.scheduled_block_id ?? 'Unscheduled'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {selectedId && <TaskDetailDrawer taskId={selectedId} onClose={() => setSelectedId(null)} />}
    </Page>
  );
}

function TaskDetailDrawer({ taskId, onClose }: { taskId: string; onClose: () => void }) {
  const state = useAsync(() => fetchTaskDetail(taskId), taskId);

  return (
    <Drawer title={`Task ${taskId}`} onClose={onClose}>
      {state.loading ? <Loader label="Loading task explainability..." /> : state.error || !state.data ? <ErrorState message={state.error ?? 'Task detail unavailable'} /> : (
        <TaskDetailContent detail={state.data} />
      )}
    </Drawer>
  );
}

function TaskDetailContent({ detail }: { detail: TaskDetailResponse }) {
  const { task } = detail;
  return (
    <div className="drawer-stack">
      <div className="detail-grid">
        <Info label="Department" value={<DeptBadge dept={task.department} />} />
        <Info label="Priority" value={<><PriorityBadge band={task.priority_band} /> <span className="mono">{task.priority_score?.toFixed(1) ?? 'NA'}</span></>} />
        <Info label="Corridor" value={task.corridor_id} />
        <Info label="Assigned Block" value={task.scheduled_block_id ?? 'Unscheduled'} />
        <Info label="Deadline" value={formatDateTime(task.deadline)} />
        <Info label="Crew / Duration" value={`${task.crew_required} crew | ${task.estimated_duration_min} min`} />
      </div>

      {task.score_breakdown && (
        <>
          <div className="panel-title">Score Contributors</div>
          <LabeledBarList values={task.score_breakdown} signed />
        </>
      )}

      <div className="panel-title">Candidate Blocks Evaluation</div>
      <div className="candidate-list">
        {detail.candidate_evaluations.map((candidate) => (
          <div className={`candidate-card ${candidate.feasible ? 'feasible' : 'rejected'}`} key={candidate.block_id}>
            <div className="candidate-head">
              <span className="mono strong">{candidate.block_id}</span>
              <StatusTag status={candidate.feasible ? 'FEASIBLE' : 'INFEASIBLE'} />
            </div>
            <div className="dim tiny" style={{ marginTop: 2 }}>{candidate.corridor_id} | {formatDateTime(candidate.start_time)}-{formatTime(candidate.end_time)}</div>
            <ul>{candidate.reasons.map((reason) => <li key={reason}>{humanizeReason(reason)}</li>)}</ul>
          </div>
        ))}
      </div>

      <div className="panel-title">Assignment Explanation</div>
      <p className="explain-text">{task.assignment_explanation ?? 'No assignment explanation returned by API.'}</p>
    </div>
  );
}
