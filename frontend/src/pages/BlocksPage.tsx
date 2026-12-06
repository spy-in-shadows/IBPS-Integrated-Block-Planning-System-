import { useState } from 'react';
import { Clock3 } from 'lucide-react';
import { fetchBlockDetail, fetchBlocks, fetchTrainPaths } from '../api/blocks';
import type { BlockDetailResponse, BlockItemResponse, TrainPathResponse } from '../api/types';
import { Drawer, Info, Page, PageHeader, StatusTag } from '../components/layout';
import { Card, CardHeader, DeptBadge, ErrorState, Loader, PriorityBadge, SystemIndicators, UtilBar } from '../components/ui';
import { useAsync } from '../hooks/useAsync';
import { groupBy } from '../lib/collections';
import { RAILWAY_TIME_ZONE, formatDateTime, formatTime } from '../lib/format';
import { departmentCode, humanizeDefect, lineLabel } from '../lib/labels';

export default function BlocksPage() {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const state = useAsync(fetchBlocks);
  const trainsState = useAsync(fetchTrainPaths);
  const blocks = state.data ?? [];
  const trains = trainsState.data ?? [];
  const grouped = groupBy(blocks, (block) => block.corridor_id);

  return (
    <Page>
      <PageHeader
        eyebrow="Possession Planning"
        title="Block Windows"
        subtitle="Corridor-wise Gantt timeline of block windows, chosen possessions and train paths"
        right={<SystemIndicators />}
      />
      <Card>
        <CardHeader title="Operational Timetable Board" sub="Grouped by corridor and scaled across horizon; the solver's possession is drawn inside each window, over the train paths" right={<Clock3 size={16} />} />
        {state.loading ? <Loader label="Loading block plan..." /> : state.error ? <ErrorState message={state.error} /> : (
          <OperationalGantt blocks={blocks} grouped={grouped} trains={trains} onSelectBlock={setSelectedId} />
        )}
      </Card>
      <Card>
        <CardHeader title="Block Register" sub={`${blocks.length} block windows`} />
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Block ID</th>
                <th>Corridor</th>
                <th>Line</th>
                <th>Time Window</th>
                <th>Possession</th>
                <th>Departments</th>
                <th className="text-right">Tasks</th>
                <th>Slot Utilization</th>
                <th>Crew Utilization</th>
                <th>Traffic</th>
                <th className="text-right">Train Impact</th>
              </tr>
            </thead>
            <tbody>
              {blocks.map((block) => (
                <tr key={block.block_id} onClick={() => setSelectedId(block.block_id)} className="clickable-row">
                  <td className="mono strong">{block.block_id}</td>
                  <td className="mono">{block.corridor_id}</td>
                  <td className="mono">{lineLabel(block.line)}</td>
                  <td>{formatDateTime(block.start_time)}-{formatTime(block.end_time)}</td>
                  <td className="mono">
                    {block.possession_start_time && block.possession_end_time
                      ? `${formatTime(block.possession_start_time)}-${formatTime(block.possession_end_time)} (${(block.possession_hours ?? 0).toFixed(2)} h${block.timing_chosen_by_solver ? ', solver-timed' : ''})`
                      : '—'}
                  </td>
                  <td><div className="dept-stack">{block.assigned_departments.map((dept) => <DeptBadge key={dept} dept={dept} />)}</div></td>
                  <td className="text-right mono">{block.scheduled_tasks_count}</td>
                  <td><UtilBar pct={block.slot_utilization_pct} /></td>
                  <td><UtilBar pct={block.crew_utilization_pct} /></td>
                  <td><StatusTag status={block.traffic_density} /></td>
                  <td className="text-right mono">{block.train_disruption_cost.toFixed(0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      {selectedId && <BlockDetailDrawer blockId={selectedId} onClose={() => setSelectedId(null)} />}
    </Page>
  );
}

function OperationalGantt({
  blocks,
  grouped,
  trains,
  onSelectBlock,
}: {
  blocks: BlockItemResponse[];
  grouped: Record<string, BlockItemResponse[]>;
  trains: TrainPathResponse[];
  onSelectBlock: (id: string) => void;
}) {
  if (!blocks.length) return null;

  const starts = blocks.map((b) => new Date(b.start_time).getTime());
  const ends = blocks.map((b) => new Date(b.end_time).getTime());
  const minTime = Math.min(...starts);
  const maxTime = Math.max(...ends);
  const totalDuration = maxTime - minTime || 1;
  const pctOf = (t: number) => ((t - minTime) / totalDuration) * 100;
  // Train paths clipped to the horizon of the blocks shown.
  const visibleTrains = trains.filter(
    (t) => new Date(t.end_time).getTime() > minTime && new Date(t.start_time).getTime() < maxTime,
  );
  const trainsByCorridor = groupBy(visibleTrains, (t) => t.corridor_id);

  const ticks: { label: string; pct: number }[] = [];
  // Ticks on whole IST hours (IST is UTC+05:30 all year), whatever the browser's zone.
  const hourMs = 3600 * 1000;
  const istOffsetMs = 5.5 * hourMs;
  let current = Math.floor((minTime + istOffsetMs) / hourMs) * hourMs - istOffsetMs;
  while (current <= maxTime) {
    if (current >= minTime) {
      const pct = ((current - minTime) / totalDuration) * 100;
      ticks.push({
        label: new Date(current).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: RAILWAY_TIME_ZONE }),
        pct,
      });
    }
    current += 3 * 3600 * 1000;
  }

  return (
    <div className="gantt-container">
      <div className="gantt-legend" aria-label="Gantt legend">
        <span className="gantt-legend-item"><span className="legend-swatch swatch-window" />Block window (granted envelope)</span>
        <span className="gantt-legend-item"><span className="legend-swatch swatch-possession" />Possession taken by the plan</span>
        <span className="gantt-legend-item"><span className="legend-swatch swatch-train-premium" />Premium train (priority 1, no block allowed)</span>
        <span className="gantt-legend-item"><span className="legend-swatch swatch-train" />Other train</span>
      </div>
      <div className="gantt-header">
        <div className="eyebrow">Corridor</div>
        <div className="gantt-time-axis">
          {ticks.map((tick, idx) => (
            <span key={idx} className="time-tick" style={{ left: `${tick.pct}%` }}>{tick.label}</span>
          ))}
        </div>
      </div>
      {Object.entries(grouped).map(([corridor, corridorBlocks]) => (
        <div className="gantt-row" key={corridor}>
          <div className="gantt-corridor-label mono">{corridor}</div>
          <div className="gantt-lane gantt-lane-tall">
            {ticks.map((tick, idx) => (
              <span key={idx} className="grid-line" style={{ left: `${tick.pct}%` }} />
            ))}
            {corridorBlocks.map((block) => {
              const bStart = new Date(block.start_time).getTime();
              const bEnd = new Date(block.end_time).getTime();
              const leftPct = pctOf(bStart);
              const widthPct = Math.max(0.5, ((bEnd - bStart) / totalDuration) * 100);
              const hasPossession = Boolean(block.possession_start_time && block.possession_end_time);
              const pStart = hasPossession ? new Date(block.possession_start_time as string).getTime() : bStart;
              const pEnd = hasPossession ? new Date(block.possession_end_time as string).getTime() : bEnd;
              // Possession position relative to its own window, so it always sits inside it.
              const innerLeft = ((pStart - bStart) / (bEnd - bStart || 1)) * 100;
              const innerWidth = ((pEnd - pStart) / (bEnd - bStart || 1)) * 100;

              const deptsCode = block.assigned_departments.map((d) => `[${departmentCode(d)}]`).join('');
              const possessionText = hasPossession
                ? `Possession: ${formatTime(block.possession_start_time as string)} - ${formatTime(block.possession_end_time as string)} (${(block.possession_hours ?? 0).toFixed(2)} h${block.timing_chosen_by_solver ? ', timed by solver' : ', whole window'})`
                : 'Possession: none (block unused)';

              return (
                <button
                  key={block.block_id}
                  type="button"
                  className={`gantt-window${hasPossession ? ' is-used' : ''}`}
                  style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                  onClick={() => onSelectBlock(block.block_id)}
                  title={`${block.block_id} (${block.corridor_id}, line ${lineLabel(block.line)})\nWindow: ${formatDateTime(block.start_time)} - ${formatTime(block.end_time)}\n${possessionText}\nTasks: ${block.scheduled_tasks_count}\nUtilization: ${block.slot_utilization_pct.toFixed(0)}%`}
                >
                  {hasPossession && (
                    <span className="gantt-chip gantt-possession" style={{ left: `${innerLeft}%`, width: `${innerWidth}%` }}>
                      <span className="chip-text mono">{block.block_id.replace('BLK-', '')}</span>
                      <span className="chip-depts mono">{deptsCode}</span>
                    </span>
                  )}
                  {!hasPossession && <span className="chip-text-muted mono">{block.block_id.replace('BLK-', '')}</span>}
                  {block.traffic_density === 'HIGH' && <span className="traffic-stripe-bottom" />}
                </button>
              );
            })}
            {(trainsByCorridor[corridor] ?? []).map((train) => {
              const tStart = Math.max(minTime, new Date(train.start_time).getTime());
              const tEnd = Math.min(maxTime, new Date(train.end_time).getTime());
              const premium = train.operational_priority === 1;
              return (
                <span
                  key={train.train_id}
                  className={`gantt-train${premium ? ' is-premium' : ''}`}
                  style={{ left: `${pctOf(tStart)}%`, width: `${Math.max(0.3, ((tEnd - tStart) / totalDuration) * 100)}%` }}
                  title={`${train.train_id} (${train.train_type}, ${train.direction})\n${formatDateTime(train.start_time)} - ${formatTime(train.end_time)}\nPriority ${train.operational_priority}${premium ? ' (premium: blocks on its line may not overlap)' : ''}\nDisruption penalty: ${train.disruption_penalty.toFixed(0)}`}
                />
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

function BlockDetailDrawer({ blockId, onClose }: { blockId: string; onClose: () => void }) {
  const state = useAsync(() => fetchBlockDetail(blockId), blockId);
  return (
    <Drawer title={`Block ${blockId}`} onClose={onClose}>
      {state.loading ? <Loader label="Loading block detail..." /> : state.error || !state.data ? <ErrorState message={state.error ?? 'Block detail unavailable'} /> : (
        <BlockDetailContent detail={state.data} />
      )}
    </Drawer>
  );
}

function BlockDetailContent({ detail }: { detail: BlockDetailResponse }) {
  const { block } = detail;
  return (
    <div className="drawer-stack">
      <div className="detail-grid">
        <Info label="Corridor" value={block.corridor_id} />
        <Info label="Line" value={lineLabel(block.line)} />
        <Info label="Window" value={`${formatDateTime(block.start_time)}-${formatTime(block.end_time)}`} />
        <Info label="Departments" value={<div className="dept-stack">{block.assigned_departments.map((dept) => <DeptBadge key={dept} dept={dept} />)}</div>} />
        <Info label="Utilization" value={`${block.slot_utilization_pct.toFixed(0)}% slots, ${block.crew_utilization_pct.toFixed(0)}% crew`} />
      </div>

      <div className="panel-title">Clubbed Block Rationale</div>
      <p className="explain-text">{detail.clubbing_status_description}</p>

      <div className="panel-title">Assigned Tasks</div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Task ID</th>
              <th>Dept</th>
              <th>Line</th>
              <th>Defect</th>
              <th>Priority</th>
            </tr>
          </thead>
          <tbody>
            {detail.assigned_tasks.map((task) => (
              <tr key={task.task_id}>
                <td className="mono">{task.task_id}</td>
                <td><DeptBadge dept={task.department} /></td>
                <td className="mono">{lineLabel(task.line)}</td>
                <td>{humanizeDefect(task.defect_type)}</td>
                <td><PriorityBadge band={task.priority_band} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="panel-title">Train and Freight Impact</div>
      {detail.train_conflicts.length === 0 ? <p className="dim">No train conflicts returned for this block.</p> : detail.train_conflicts.map((train) => (
        <p className="explain-text" key={train.train_id}>{train.train_id} ({train.train_type}) | penalty: {train.disruption_penalty}</p>
      ))}

      <div className="panel-title">Safety Notes</div>
      <ul className="plain-list">{detail.safety_clearance_notes.map((note) => <li key={note}>{note}</li>)}</ul>
    </div>
  );
}
