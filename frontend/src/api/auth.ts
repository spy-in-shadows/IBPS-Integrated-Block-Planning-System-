import { apiFetch, clearAuthToken, setAuthToken } from './client';

export type Role = 'PLANNER' | 'VIEWER';

export interface CurrentUser {
  username: string;
  /** Name recorded as approver and in audit logs. */
  display_name: string;
  role: Role;
  /** True for PLANNER. */
  can_edit: boolean;
}

export interface AuthConfig {
  /** Public demo mode: anonymous visitors may view everything and use guest mode. */
  public_demo: boolean;
  user: CurrentUser | null;
  /** Anonymous visitor in public demo mode: may generate plans, run what-if and reset to
   * the demo fixture in a guest workspace that is not saved; approving needs a planner. */
  guest_mode?: boolean;
  /** Guest solves (optimise, what-if) allowed per window, per IP and per workspace. */
  guest_solve_limit?: number;
  guest_solve_window_seconds?: number;
  /** CP-SAT time cap of one guest solve. */
  guest_solve_time_limit_seconds?: number;
}

interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  username: string;
  display_name: string;
  role: Role;
}

export const fetchAuthConfig = () => apiFetch<AuthConfig>('/auth/config');

/** OAuth2 password flow: form-encoded username/password -> bearer token (stored). */
export async function login(username: string, password: string): Promise<void> {
  const body = new URLSearchParams({ username, password });
  const res = await apiFetch<TokenResponse>('/auth/token', {
    method: 'POST',
    body: body.toString(),
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
  });
  setAuthToken(res.access_token);
}

export const logout = () => clearAuthToken();
