import { createContext, useContext } from 'react';
import type { AuthConfig, CurrentUser } from '../api/auth';

export interface AuthState {
  /** False until the first /auth/config answer (or failure). */
  ready: boolean;
  /** Anonymous visitors may view everything read-only. */
  publicDemo: boolean;
  user: CurrentUser | null;
  /** Logged in as a PLANNER: may upload, reset, optimise, pin/move/approve and run what-ifs. */
  canEdit: boolean;
  /** Anonymous visitor in public demo mode: changes go to a guest workspace that is not saved. */
  isGuest: boolean;
  /** May generate plans, run what-if re-plans and reset to the demo fixture: a planner or a guest. */
  canSolve: boolean;
  /** Guest solve limits from the server (guest mode only). */
  guestLimits: Pick<AuthConfig, 'guest_solve_limit' | 'guest_solve_window_seconds' | 'guest_solve_time_limit_seconds'>;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
}

export const AuthContext = createContext<AuthState | null>(null);

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>');
  return ctx;
}

/** Tooltip for buttons a logged-out visitor or VIEWER cannot use. */
export const PLANNER_ONLY_HINT = 'Log in as a planner to change data';

/** Tooltip on the approval buttons for guests and viewers. */
export const APPROVE_NEEDS_PLANNER_HINT = 'A planner login is needed to review or approve plans';
