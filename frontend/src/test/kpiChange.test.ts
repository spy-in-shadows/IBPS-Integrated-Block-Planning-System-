import { describe, expect, it } from 'vitest';
import { changeTone, formatChange, formatRelativeChange } from '../lib/format';
import { baselineLabel, baselineValuesTitle, changeVsBaseline } from '../lib/metrics';
import { metric } from './fixtures';

// KPI changes are shown the way results/benchmark.md reports them: percentage points for %
// KPIs, the KPI's own unit otherwise, with the real sign of the change. Colour follows the
// KPI's direction: a fall is an improvement for lower-is-better KPIs.
describe('KPI change formatting', () => {
  it('shows % KPIs in percentage points', () => {
    // Demo fixture track availability (results/benchmark.md): 85.81% -> 87.84%, +2.03 pts.
    const avail = metric('track_availability_pct', 'Track Availability', 85.81, 87.84);
    expect(formatChange(avail)).toBe('+2.03 pts');
    expect(changeTone(avail)).toBe('positive');
    expect(formatRelativeChange(avail)).toBeNull();
  });

  it('signs a fall in a lower-is-better % KPI with a minus and colours it as an improvement', () => {
    // Demo fixture deferred risk: 1.6% -> 0.9%.
    const risk = metric('deferred_risk_pct', 'Deferred Maintenance Risk', 1.6, 0.9, '%', false);
    expect(formatChange(risk)).toBe('-0.70 pts');
    expect(changeTone(risk)).toBe('positive');
    // The service's direction-signed percentage_change would read "+43.8%" here; never shown.
    expect(risk.percentage_change).toBeGreaterThan(0);
    expect(formatChange(risk)).not.toMatch(/^\+/);
    expect(formatRelativeChange(risk)).toBeNull();
  });

  it('colours a rise in a lower-is-better KPI as worse', () => {
    const risk = metric('deferred_risk_pct', 'Deferred Maintenance Risk', 0.9, 1.6, '%', false);
    expect(formatChange(risk)).toBe('+0.70 pts');
    expect(changeTone(risk)).toBe('negative');
    const hours = metric('total_block_hours', 'Block-hours', 63.1, 64.5, 'hrs', false);
    expect(formatChange(hours)).toBe('+1.4 hrs');
    expect(changeTone(hours)).toBe('negative');
  });

  it('shows block-hours as a signed change with the real relative change', () => {
    // Demo fixture block-hours: 42.0 h -> 36.0 h, -6.0 h (-14.3%).
    const hours = metric('total_block_hours', 'Block-hours', 42.0, 36.0, 'hrs', false);
    expect(formatChange(hours)).toBe('-6.0 hrs');
    expect(changeTone(hours)).toBe('positive');
    expect(formatRelativeChange(hours)).toBe('-14.3%');
  });

  it('shows counts with their unit and relative change', () => {
    const clubbed = metric('multi_department_clubbed_blocks_count', 'Clubbed', 1, 5, 'blocks');
    expect(formatChange(clubbed)).toBe('+4 blocks');
    expect(formatRelativeChange(clubbed)).toBe('+400.0%');
    const same = metric('critical_tasks_completed', 'Critical', 7, 7, 'tasks');
    expect(formatChange(same)).toBe('0 tasks');
    expect(changeTone(same)).toBe('neutral');
    expect(formatChange(metric('x', 'x', 50, 50))).toBe('0.00 pts');
  });
});

describe('baseline naming', () => {
  it('labels the best-of-three value and names the baseline that supplied it', () => {
    const risk = metric('deferred_risk_pct', 'Deferred Maintenance Risk', 1.6, 0.9, '%', false,
      { siloed: 1.6, priority_first: 1.6, round_robin: 1.6 });
    expect(baselineLabel(risk)).toBe('best of 3 baselines');
    expect(baselineValuesTitle(risk)?.split('\n')[0]).toBe('Best: Siloed departments (lowest)');
    expect(changeVsBaseline(risk)).toMatchObject({ text: '-0.70 pts vs best of 3 baselines (1.6%)', tone: 'positive' });
  });

  it('names a single baseline when only one was compared', () => {
    const single = { ...metric('x', 'x', 1, 2), baseline_values: undefined, baseline_name: 'siloed' };
    expect(baselineLabel(single)).toBe('Siloed departments baseline');
  });
});
