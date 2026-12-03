import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { MetricDetail } from '../api/types';

export default function MetricComparisonChart({ comparisons }: { comparisons: MetricDetail[] }) {
  const pctMetrics = comparisons.filter((m) => m.unit === '%');
  const countMetrics = comparisons.filter((m) => m.unit !== '%');

  const pctData = pctMetrics.map((m) => ({
    name: m.display_name.replace('Average ', '').replace('Simulated ', ''),
    'Best of 3 baselines': m.baseline_value,
    IBPS: m.optimized_value,
  }));

  const countData = countMetrics.map((m) => ({
    name: m.display_name,
    'Best of 3 baselines': m.baseline_value,
    IBPS: m.optimized_value,
  }));

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 24, marginTop: 12 }}>
      <div>
        <div className="panel-title" style={{ marginBottom: 8 }}>Percentage Metrics (0–100% Scale)</div>
        <ResponsiveContainer width="100%" height={200}>
          <BarChart data={pctData} margin={{ top: 10, right: 20, left: 0, bottom: 20 }}>
            <CartesianGrid stroke="var(--rule-default)" vertical={false} />
            <XAxis dataKey="name" stroke="var(--ink-secondary)" fontSize={11} interval={0} angle={-10} textAnchor="end" height={40} />
            <YAxis stroke="var(--ink-secondary)" fontSize={11} domain={[0, 100]} />
            <Tooltip contentStyle={{ background: 'var(--bg-app)', border: '1px solid var(--rule-strong)', borderRadius: 0 }} />
            <Legend />
            <Bar dataKey="Best of 3 baselines" fill="var(--ink-muted)" radius={0} />
            <Bar dataKey="IBPS" fill="var(--ink)" radius={0} />
          </BarChart>
        </ResponsiveContainer>
      </div>

      <div>
        <div className="panel-title" style={{ marginBottom: 8 }}>Count & Volume Metrics</div>
        <ResponsiveContainer width="100%" height={200}>
          <BarChart data={countData} margin={{ top: 10, right: 20, left: 0, bottom: 20 }}>
            <CartesianGrid stroke="var(--rule-default)" vertical={false} />
            <XAxis dataKey="name" stroke="var(--ink-secondary)" fontSize={11} interval={0} angle={-10} textAnchor="end" height={40} />
            <YAxis stroke="var(--ink-secondary)" fontSize={11} />
            <Tooltip contentStyle={{ background: 'var(--bg-app)', border: '1px solid var(--rule-strong)', borderRadius: 0 }} />
            <Legend />
            <Bar dataKey="Best of 3 baselines" fill="var(--ink-muted)" radius={0} />
            <Bar dataKey="IBPS" fill="var(--ink)" radius={0} />
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
