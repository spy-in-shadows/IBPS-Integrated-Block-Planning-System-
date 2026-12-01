import { useEffect, useRef, useState } from 'react';

export type LoadState<T> = { data: T | null; loading: boolean; error: string | null };

type Settled<T> = { key: string; data: T | null; error: string | null };

/**
 * Runs `loader` on mount and again whenever `key` changes, and returns its state.
 *
 * `key` replaces a deps array: pass a string that changes when the request should be re-run
 * (for example a record id or `JSON.stringify(filters)`). Loading is derived during render
 * (the last settled result belongs to a different key), so the effect never calls setState
 * synchronously. While a new key loads, the previous data stays visible, as before.
 */
export function useAsync<T>(loader: () => Promise<T>, key = ''): LoadState<T> {
  const [settled, setSettled] = useState<Settled<T> | null>(null);
  // Always call the latest loader without making it an effect dependency (callers pass inline lambdas).
  const loaderRef = useRef(loader);
  useEffect(() => {
    loaderRef.current = loader;
  });

  useEffect(() => {
    let active = true;
    loaderRef.current().then(
      (data) => {
        if (active) setSettled({ key, data, error: null });
      },
      (err: unknown) => {
        if (active) setSettled({ key, data: null, error: err instanceof Error ? err.message : String(err) });
      },
    );
    return () => {
      active = false;
    };
  }, [key]);

  if (settled === null) return { data: null, loading: true, error: null };
  if (settled.key !== key) return { data: settled.data, loading: true, error: null };
  return { data: settled.data, loading: false, error: settled.error };
}
