import { createContext, useContext } from 'react';
import type { CurrentUser } from '../api/auth';

export interface AuthState {
  /** False until the first /auth/config answer (or failure). */
  ready: boolean;
  /** Anonymous visitors may view everything read-only. */
  publicDemo: boolean;
  user: CurrentUser | null;
  /** Logged in as a PLANNER: may upload, reset, optimise, pin/move/approve and run what-ifs. */
  canEdit: boolean;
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
