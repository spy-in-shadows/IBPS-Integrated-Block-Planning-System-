import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AppTopbar } from '../components/AppTopbar';
import { renderPage } from './renderPage';

describe('Guest mode banner', () => {
  it('tells a guest that changes are not saved', () => {
    renderPage(<AppTopbar />, { user: null, canEdit: false, isGuest: true, canSolve: true, publicDemo: true });
    expect(screen.getByRole('status')).toHaveTextContent('Guest mode: changes are not saved');
    expect(screen.getByRole('link', { name: 'Log in' })).toHaveAttribute('href', '/login');
  });

  it('is not shown to a planner', () => {
    renderPage(<AppTopbar />);
    expect(screen.queryByText(/Guest mode/)).not.toBeInTheDocument();
  });
});

describe('Download links', () => {
  it('mark a guest link (no login) so the server reads the guest workspace', async () => {
    const { clearAuthToken, setAuthToken, withWorkspaceQuery } = await import('../api/client');
    clearAuthToken();
    expect(withWorkspaceQuery('/api/x')).toMatch(/^\/api\/x\?workspace_id=[^&]+&guest=1$/);
    setAuthToken('token');
    expect(withWorkspaceQuery('/api/x?a=1')).toMatch(/^\/api\/x\?a=1&workspace_id=[^&]+$/);
    clearAuthToken();
  });
});
