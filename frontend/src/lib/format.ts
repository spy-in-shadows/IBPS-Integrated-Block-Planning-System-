export function possessionDeltaDetail(baselineHours: number, optimizedHours: number) {
  const saved = baselineHours - optimizedHours;
  if (Math.abs(saved) < 0.05) return 'Same possession hours as baseline';
  return saved > 0
    ? `${saved.toFixed(1)} hrs fewer than baseline (${baselineHours.toFixed(1)} hrs)`
    : `${(-saved).toFixed(1)} hrs more than baseline (${baselineHours.toFixed(1)} hrs)`;
}

export function formatMetric(value: number, unit: string) {
  const decimals = unit === '%' || unit === 'hrs' ? 1 : 0;
  return `${value.toFixed(decimals)}${unit === '%' ? '%' : unit ? ` ${unit}` : ''}`;
}

export function formatRelative(value: number) {
  if (value === 0) return '0.0%';
  return `${value > 0 ? '+' : ''}${value.toFixed(1)}%`;
}

export function formatDateTime(value: string) {
  const date = new Date(value);
  return date.toLocaleString('en-IN', { month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

export function formatTime(value: string) {
  return new Date(value).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });
}

export function formatDate(value: string) {
  return new Date(value).toISOString().slice(0, 10);
}

export function formatHorizon(value: string | null) {
  return value ? `generated ${formatDateTime(value)}` : 'latest synthetic planning horizon';
}
