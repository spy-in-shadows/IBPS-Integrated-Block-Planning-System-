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
  /** Anonymous visitors may view everything read-only. */
  public_demo: boolean;
  user: CurrentUser | null;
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
