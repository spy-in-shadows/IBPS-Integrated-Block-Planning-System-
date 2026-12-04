import type { TradeoffPoint, TradeoffResponse } from '../api/types';

/**
 * Block-hours (x) against priority fulfilled % (y), from results/tradeoff.json.
 * IBPS work-slack levels are dots joined by a line (0% -> 5%); each greedy baseline is a
 * hollow square; IBPS in same-work mode (at least the best baseline's work, fewest block-hours)
 * is a diamond. Plain SVG (no chart library) so it renders in tests and stays small.
 * Identity is never colour alone: the two series differ in shape and every point is labelled.
 */
const WIDTH = 640;
const HEIGHT = 300;
const PAD = { top: 18, right: 150, bottom: 44, left: 52 };

function niceRange(values: number[], step: number): [number, number] {
  const lo = Math.floor((Math.min(...values) - step / 2) / step) * step;
  const hi = Math.ceil((Math.max(...values) + step / 2) / step) * step;
  return [lo, hi];
}

function ticks([lo, hi]: [number, number], step: number): number[] {
  const out: number[] = [];
  for (let v = lo; v <= hi + 1e-9; v += step) out.push(Math.round(v * 100) / 100);
  return out;
}

function pointTitle(p: TradeoffPoint): string {
  return `${p.label}: ${p.block_hours.toFixed(1)} h, ${p.priority_fulfilled_pct.toFixed(1)}% priority fulfilled, `
    + `${p.tasks_scheduled.toFixed(1)} tasks, ${p.clubbed_blocks.toFixed(1)} clubbed blocks, `
    + `${p.deferred_risk_pct.toFixed(1)}% deferred risk`;
}

export default function TradeoffChart({ data }: { data: TradeoffResponse }) {
  const ibps = data.points.filter((p) => p.kind === 'ibps').sort((a, b) => (a.work_slack_pct ?? 0) - (b.work_slack_pct ?? 0));
  const sameWork = data.points.filter((p) => p.kind === 'ibps_same_work');
  const baselines = data.points.filter((p) => p.kind === 'baseline');
  const all = [...ibps, ...sameWork, ...baselines];
  const xRange = niceRange(all.map((p) => p.block_hours), 2);
  const yRange = niceRange(all.map((p) => p.priority_fulfilled_pct), 1);
  const plotW = WIDTH - PAD.left - PAD.right;
  const plotH = HEIGHT - PAD.top - PAD.bottom;
  const x = (v: number) => PAD.left + ((v - xRange[0]) / (xRange[1] - xRange[0])) * plotW;
  const y = (v: number) => PAD.top + (1 - (v - yRange[0]) / (yRange[1] - yRange[0])) * plotH;
  const xTicks = ticks(xRange, xRange[1] - xRange[0] > 16 ? 4 : 2);
  const yTicks = ticks(yRange, yRange[1] - yRange[0] > 8 ? 2 : 1);
  const line = ibps.map((p, i) => `${i ? 'L' : 'M'}${x(p.block_hours)},${y(p.priority_fulfilled_pct)}`).join(' ');

  return (
    <figure className="tradeoff-chart" style={{ margin: 0 }}>
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        width="100%"
        role="img"
        aria-label="Block-hours against priority fulfilled for IBPS at each work slack, IBPS with the same work as the best baseline, and the three greedy baselines"
        style={{ maxWidth: WIDTH, display: 'block' }}
      >
        {yTicks.map((t) => (
          <g key={`y${t}`}>
            <line x1={PAD.left} x2={PAD.left + plotW} y1={y(t)} y2={y(t)} stroke="var(--rule-default)" strokeWidth={1} />
            <text x={PAD.left - 8} y={y(t) + 4} textAnchor="end" fontSize={11} fill="var(--ink-secondary)">{t}</text>
          </g>
        ))}
        {xTicks.map((t) => (
          <text key={`x${t}`} x={x(t)} y={PAD.top + plotH + 16} textAnchor="middle" fontSize={11} fill="var(--ink-secondary)">{t}</text>
        ))}
        <text x={PAD.left + plotW / 2} y={HEIGHT - 6} textAnchor="middle" fontSize={11} fill="var(--ink-secondary)">
          Block-hours per scenario (track possession, lower is better)
        </text>
        <text x={14} y={PAD.top + plotH / 2} textAnchor="middle" fontSize={11} fill="var(--ink-secondary)" transform={`rotate(-90 14 ${PAD.top + plotH / 2})`}>
          Priority fulfilled (%)
        </text>

        <path d={line} fill="none" stroke="var(--ink)" strokeWidth={2} />
        {ibps.map((p) => (
          <g key={p.key} data-testid={`tradeoff-point-${p.key}`}>
            <title>{pointTitle(p)}</title>
            <circle cx={x(p.block_hours)} cy={y(p.priority_fulfilled_pct)} r={10} fill="transparent" />
            <circle cx={x(p.block_hours)} cy={y(p.priority_fulfilled_pct)} r={5} fill="var(--ink)" stroke="var(--bg-app)" strokeWidth={2} />
            <text x={x(p.block_hours)} y={y(p.priority_fulfilled_pct) - 10} textAnchor="middle" fontSize={11} fill="var(--ink)">
              {p.work_slack_pct ?? 0}%
            </text>
          </g>
        ))}
        {sameWork.map((p) => {
          const cx = x(p.block_hours);
          const cy = y(p.priority_fulfilled_pct);
          return (
            <g key={p.key} data-testid={`tradeoff-point-${p.key}`}>
              <title>
                {pointTitle(p)}
                {p.block_hours_freed_vs_best_baseline != null
                  ? `; ${p.block_hours_freed_vs_best_baseline.toFixed(1)} h freed vs the strongest baseline`
                  : ''}
              </title>
              <path d={`M${cx},${cy - 7} L${cx + 7},${cy} L${cx},${cy + 7} L${cx - 7},${cy} Z`} fill="var(--ink)" stroke="var(--bg-app)" strokeWidth={2} />
              <text x={cx} y={cy + 20} textAnchor="middle" fontSize={11} fill="var(--ink)">Same work</text>
            </g>
          );
        })}
        {baselines.map((p, i) => (
          <g key={p.key} data-testid={`tradeoff-point-${p.key}`}>
            <title>{pointTitle(p)}</title>
            <rect x={x(p.block_hours) - 5} y={y(p.priority_fulfilled_pct) - 5} width={10} height={10} fill="var(--bg-app)" stroke="var(--ink-muted)" strokeWidth={2} />
            <text x={x(p.block_hours) + 10} y={y(p.priority_fulfilled_pct) + 4 + (i - 1) * 12} fontSize={11} fill="var(--ink-secondary)">
              {p.label}
            </text>
          </g>
        ))}

        <g transform={`translate(${PAD.left + plotW + 18}, ${PAD.top + 4})`}>
          <line x1={0} x2={18} y1={6} y2={6} stroke="var(--ink)" strokeWidth={2} />
          <circle cx={9} cy={6} r={4} fill="var(--ink)" />
          <text x={24} y={10} fontSize={11} fill="var(--ink)">IBPS by work slack</text>
          <rect x={4} y={22} width={10} height={10} fill="var(--bg-app)" stroke="var(--ink-muted)" strokeWidth={2} />
          <text x={24} y={31} fontSize={11} fill="var(--ink)">Greedy baselines</text>
          {sameWork.length > 0 && (
            <>
              <path d="M9,41 L15,47 L9,53 L3,47 Z" fill="var(--ink)" />
              <text x={24} y={51} fontSize={11} fill="var(--ink)">IBPS, same work as</text>
              <text x={24} y={64} fontSize={11} fill="var(--ink)">best baseline</text>
            </>
          )}
        </g>
      </svg>
      <figcaption className="dim tiny" style={{ marginTop: 6 }}>
        Synthetic benchmark results: means over {data.scenarios} seeded generated scenarios ({data.tasks_per_scenario} tasks
        each, master seed {data.seed}), not live railway data. Source: <span className="mono">{data.command}</span>.
      </figcaption>
      <details style={{ marginTop: 8 }}>
        <summary className="dim tiny">Table view</summary>
        <div className="comparison-table-wrap">
          <table className="comparison-table" style={{ marginTop: 6 }}>
            <thead>
              <tr>
                <th>Planner</th><th>Block-hours</th><th>Priority fulfilled</th><th>Tasks scheduled</th>
                <th>Deferred risk</th><th>Clubbed blocks</th>
              </tr>
            </thead>
            <tbody>
              {all.map((p) => (
                <tr key={p.key}>
                  <td>{p.label}</td>
                  <td className="mono">{p.block_hours.toFixed(1)} h</td>
                  <td className="mono">{p.priority_fulfilled_pct.toFixed(1)}%</td>
                  <td className="mono">{p.tasks_scheduled.toFixed(1)}</td>
                  <td className="mono">{p.deferred_risk_pct.toFixed(1)}%</td>
                  <td className="mono">{p.clubbed_blocks.toFixed(1)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}
