import { apiFetch, authHeaders, withWorkspaceQuery, workspaceHeaders } from './client';
import type { CleaningReportResponse, IngestCsvResponse, EmergencyTaskInput } from './types';

const BASE = import.meta.env.VITE_API_BASE_URL || '/api';

// Same per-file limits the server enforces (it answers 413 above them).
export const MAX_CSV_BYTES = 2 * 1024 * 1024;
export const MAX_CSV_ROWS = 5000;

/**
 * Quick client-side check so an oversized file fails before it is sent.
 * Rows are counted as non-blank lines after the header; the server's count
 * (which understands quoted newlines) is the authoritative one.
 */
export function csvLimitError(label: string, text: string): string | null {
  if (!text.trim()) return null;
  const bytes = new TextEncoder().encode(text).length;
  if (bytes > MAX_CSV_BYTES) {
    return `${label} CSV is too large: ${(bytes / (1024 * 1024)).toFixed(1)} MB. Limits are 2 MB and 5,000 data rows per file; split the file and upload it in parts.`;
  }
  const rows = text.split(/\r?\n/).filter((line) => line.trim()).length - 1;
  if (rows > MAX_CSV_ROWS) {
    return `${label} CSV is too large: ${rows.toLocaleString('en-US')} data rows. Limits are 2 MB and 5,000 data rows per file; split the file and upload it in parts.`;
  }
  return null;
}

export async function ingestCsv(payload: {
  tasks_csv: string;
  blocks_csv?: string;
  trains_csv?: string;
}): Promise<IngestCsvResponse> {
  return apiFetch<IngestCsvResponse>('/ingest/csv', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function fetchCleaningReport(): Promise<CleaningReportResponse> {
  return apiFetch<CleaningReportResponse>('/ingest/cleaning-report');
}

export async function resetToDemo(): Promise<{ status: string; message: string }> {
  return apiFetch<{ status: string; message: string }>('/ingest/reset-demo', {
    method: 'POST',
  });
}

export function getTemplateDownloadUrl(entity: 'tasks' | 'blocks' | 'trains'): string {
  return `${BASE}/ingest/templates/${entity}`;
}

export function getPlanScheduleCsvUrl(planType: 'optimized' | 'baseline' = 'optimized'): string {
  return withWorkspaceQuery(`${BASE}/plans/export/csv?plan_type=${planType}`);
}

export function getSpecificPlanScheduleCsvUrl(planId: string): string {
  return withWorkspaceQuery(`${BASE}/plans/${encodeURIComponent(planId)}/export/csv`);
}

/** Rolling Block Programme (one row per block and section, with approver) as CSV or PDF. */
export function getRollingBlockProgrammeUrl(planId: string, format: 'csv' | 'pdf'): string {
  return withWorkspaceQuery(`${BASE}/plans/${encodeURIComponent(planId)}/export/rbp/${format}`);
}

export function getPlanExportJsonUrl(planId?: string): string {
  return withWorkspaceQuery(
    planId
      ? `${BASE}/plans/${encodeURIComponent(planId)}/export/json`
      : `${BASE}/plans/export/json?plan_type=optimized`,
  );
}

export async function downloadContingencyDiffCsv(task: EmergencyTaskInput): Promise<void> {
  const url = `${BASE}/plans/contingency/export/csv`;
  const resp = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...workspaceHeaders(), ...authHeaders() },
    body: JSON.stringify({ task }),
  });
  if (!resp.ok) {
    throw new Error(`Failed to download disruption diff: HTTP ${resp.status}`);
  }
  const blob = await resp.blob();
  const downloadUrl = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = downloadUrl;
  a.download = `ibps_contingency_diff_${task.task_id.toLowerCase()}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(downloadUrl);
}
