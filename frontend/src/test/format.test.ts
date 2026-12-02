import { describe, expect, it } from 'vitest';
import { formatDate, formatTime } from '../lib/format';

// The API sends IST times with a +05:30 offset; the UI must show IST wall-clock time
// in any browser time zone (CI runs in UTC).
describe('IST formatting', () => {
  it('keeps the IST calendar day for times just after IST midnight', () => {
    expect(formatDate('2026-09-01T00:00:00+05:30')).toBe('2026-09-01');
    expect(formatDate('2026-09-01T23:59:00+05:30')).toBe('2026-09-01');
  });

  it('shows IST clock time for UTC input', () => {
    // 04:45 UTC is 10:15 IST.
    expect(formatTime('2026-09-01T04:45:00Z')).toMatch(/10:15/);
  });
});
