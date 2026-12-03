import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ServerWarmup } from '../components/ServerWarmup';

const healthy = () => new Response(JSON.stringify({ status: 'ok' }), { status: 200 });

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ServerWarmup', () => {
  it('opens the app straight away when /api/health answers', async () => {
    const fetchMock = vi.fn().mockResolvedValue(healthy());
    vi.stubGlobal('fetch', fetchMock);

    render(<ServerWarmup><p>App ready</p></ServerWarmup>);

    expect(await screen.findByText('App ready')).toBeInTheDocument();
    // One health check, then one background solver warm-up.
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[0][0])).toBe('/api/health');
    expect(String(fetchMock.mock.calls[1][0])).toBe('/api/health/warm');
    expect(fetchMock.mock.calls[1][1]).toMatchObject({ method: 'POST' });
    expect(screen.queryByText(/Waking up the planning server/)).not.toBeInTheDocument();
  });

  it('does not warm the solver when asked not to, or before the server is healthy', async () => {
    const fetchMock = vi.fn().mockResolvedValue(healthy());
    vi.stubGlobal('fetch', fetchMock);

    render(<ServerWarmup warmSolver={false}><p>App ready</p></ServerWarmup>);

    expect(await screen.findByText('App ready')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('explains the cold start and retries until the server is up', async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce(new Response('Bad gateway', { status: 502 }))
      .mockResolvedValue(healthy());
    vi.stubGlobal('fetch', fetchMock);

    render(
      <ServerWarmup retryMs={150} showAfterMs={0}>
        <p>App ready</p>
      </ServerWarmup>,
    );

    expect(await screen.findByText('Waking up the planning server')).toBeInTheDocument();
    expect(screen.getByText(/sleeps after about 15 minutes/)).toBeInTheDocument();
    expect(screen.getByRole('status')).toBeInTheDocument();
    expect(screen.queryByText('App ready')).not.toBeInTheDocument();

    expect(await screen.findByText('App ready', {}, { timeout: 3000 })).toBeInTheDocument();
    // Three health checks, then the warm-up once the third answered.
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(fetchMock.mock.calls.map((call) => String(call[0]))).toEqual([
      '/api/health', '/api/health', '/api/health', '/api/health/warm',
    ]);
  });

  it('"Check now" retries without waiting for the next poll', async () => {
    const fetchMock = vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValue(healthy());
    vi.stubGlobal('fetch', fetchMock);

    render(
      <ServerWarmup retryMs={60_000} showAfterMs={0}>
        <p>App ready</p>
      </ServerWarmup>,
    );

    await waitFor(() => expect(screen.getByText(/1 check so far/)).toBeInTheDocument());
    await userEvent.click(screen.getByRole('button', { name: /Check now/ }));
    expect(await screen.findByText('App ready')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('says so when the wake-up takes longer than usual', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));

    render(
      <ServerWarmup retryMs={50} showAfterMs={0} slowAfterMs={0}>
        <p>App ready</p>
      </ServerWarmup>,
    );

    expect(await screen.findByText(/taking longer than usual/)).toBeInTheDocument();
    expect(screen.queryByText('App ready')).not.toBeInTheDocument();
  });
});
