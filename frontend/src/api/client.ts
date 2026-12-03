// API client — all fetch calls go through here

export const API_BASE = import.meta.env.VITE_API_BASE_URL || '/api';
const BASE = API_BASE;

// Each browser gets its own server-side workspace so one visitor's upload or reset
// never changes what other visitors see. The id is random and kept in localStorage.
export const WORKSPACE_HEADER = 'X-Workspace-Id';
const WORKSPACE_STORAGE_KEY = 'ibps.workspaceId';
const WORKSPACE_ID_PATTERN = /^[A-Za-z0-9_-]{8,64}$/;

let cachedWorkspaceId: string | null = null;

function newWorkspaceId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

export function getWorkspaceId(): string {
  if (cachedWorkspaceId) return cachedWorkspaceId;
  let id: string | null = null;
  try {
    id = window.localStorage.getItem(WORKSPACE_STORAGE_KEY);
  } catch {
    // localStorage unavailable (private mode etc.): keep the id for this page load only.
  }
  if (!id || !WORKSPACE_ID_PATTERN.test(id)) {
    id = newWorkspaceId();
    try {
      window.localStorage.setItem(WORKSPACE_STORAGE_KEY, id);
    } catch {
      // ignore
    }
  }
  cachedWorkspaceId = id;
  return id;
}

export function workspaceHeaders(): Record<string, string> {
  return { [WORKSPACE_HEADER]: getWorkspaceId() };
}

/**
 * Adds the workspace id as a query parameter, for links that cannot send headers. A link
 * cannot send the login either, so without a login (a guest in public demo mode) it also
 * says guest=1: the server then reads the guest workspace, which is not saved.
 */
export function withWorkspaceQuery(url: string): string {
  const sep = url.includes('?') ? '&' : '?';
  const guest = getAuthToken() ? '' : '&guest=1';
  return `${url}${sep}workspace_id=${encodeURIComponent(getWorkspaceId())}${guest}`;
}

// Login (P15): the bearer token from POST /auth/token, kept in localStorage so a
// reload stays logged in. Any change fires AUTH_CHANGED_EVENT on window.
const TOKEN_STORAGE_KEY = 'ibps.authToken';
export const AUTH_CHANGED_EVENT = 'ibps:auth-changed';

let cachedToken: string | null | undefined;

export function getAuthToken(): string | null {
  if (cachedToken !== undefined) return cachedToken;
  try {
    cachedToken = window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    cachedToken = null;
  }
  return cachedToken;
}

function storeToken(token: string | null) {
  cachedToken = token;
  try {
    if (token) window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    else window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // localStorage unavailable: keep the token for this page load only.
  }
  window.dispatchEvent(new Event(AUTH_CHANGED_EVENT));
}

export const setAuthToken = (token: string) => storeToken(token);
export const clearAuthToken = () => storeToken(null);

export function authHeaders(): Record<string, string> {
  const token = getAuthToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export class ApiError extends Error {
  public status: number;
  /** Failed checks sent with some errors (for example a rejected plan move). */
  public reasons: string[];

  constructor(status: number, message: string, reasons: string[] = []) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.reasons = reasons;
  }
}

export async function apiFetch<T>(path: string, options?: RequestInit): Promise<T> {
  const url = `${BASE}${path}`;
  const resp = await fetch(url, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...workspaceHeaders(), ...authHeaders(), ...options?.headers },
  });
  // An expired or revoked login: forget it so the UI falls back to the logged-out view.
  if (resp.status === 401 && getAuthToken()) clearAuthToken();
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    let reasons: string[] = [];
    try {
      const err = await resp.json();
      msg = err?.error?.message ?? err?.detail ?? msg;
      if (Array.isArray(err?.error?.reasons)) reasons = err.error.reasons.map(String);
    } catch {}
    throw new ApiError(resp.status, msg, reasons);
  }
  return resp.json() as Promise<T>;
}
