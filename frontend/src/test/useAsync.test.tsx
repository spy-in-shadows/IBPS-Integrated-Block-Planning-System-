import { renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { useAsync } from '../hooks/useAsync';

describe('useAsync', () => {
  it('loads once per key, keeps old data while a new key loads, and reports errors', async () => {
    let resolveSecond: (value: string) => void = () => undefined;
    const loader = vi
      .fn<(id: string) => Promise<string>>()
      .mockResolvedValueOnce('first')
      .mockImplementationOnce(() => new Promise((resolve) => { resolveSecond = resolve; }))
      .mockRejectedValueOnce(new Error('boom'));

    const { result, rerender } = renderHook(({ id }) => useAsync(() => loader(id), id), { initialProps: { id: 'a' } });
    expect(result.current).toEqual({ data: null, loading: true, error: null });
    await waitFor(() => expect(result.current).toEqual({ data: 'first', loading: false, error: null }));

    // Re-rendering with the same key does not re-run the loader, even with a new lambda.
    rerender({ id: 'a' });
    expect(loader).toHaveBeenCalledTimes(1);

    rerender({ id: 'b' });
    expect(result.current).toEqual({ data: 'first', loading: true, error: null });
    resolveSecond('second');
    await waitFor(() => expect(result.current).toEqual({ data: 'second', loading: false, error: null }));
    expect(loader).toHaveBeenLastCalledWith('b');

    rerender({ id: 'c' });
    await waitFor(() => expect(result.current).toEqual({ data: null, loading: false, error: 'boom' }));
    expect(loader).toHaveBeenCalledTimes(3);
  });
});
