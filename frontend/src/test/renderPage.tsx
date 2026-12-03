import type { ReactElement } from 'react';
import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AuthContext } from '../auth/context';
import type { AuthState } from '../auth/context';

const PLANNER: AuthState = {
  ready: true,
  publicDemo: false,
  user: { username: 'planner', display_name: 'Test Planner', role: 'PLANNER', can_edit: true },
  canEdit: true,
  isGuest: false,
  canSolve: true,
  guestLimits: {},
  login: async () => undefined,
  logout: () => undefined,
};

/** Render a page inside a router and a logged-in planner session (no network). */
export function renderPage(ui: ReactElement, auth: Partial<AuthState> = {}) {
  return render(
    <MemoryRouter>
      <AuthContext.Provider value={{ ...PLANNER, ...auth }}>{ui}</AuthContext.Provider>
    </MemoryRouter>,
  );
}
