import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { fetchAuthConfig, login as apiLogin, logout as apiLogout } from '../api/auth';
import type { AuthConfig } from '../api/auth';
import { AUTH_CHANGED_EVENT } from '../api/client';
import { AuthContext } from './context';
import type { AuthState } from './context';

/** Loads who is logged in (GET /auth/config) and reloads it whenever the token changes. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [config, setConfig] = useState<AuthConfig>({ public_demo: true, user: null });

  // Promise callbacks only: no state is set synchronously inside the effect.
  const refresh = useCallback(
    () =>
      fetchAuthConfig().then(
        (next) => {
          setConfig(next);
          setReady(true);
        },
        () => {
          // API unreachable or token rejected (the client then clears it and fires the
          // event again): show the logged-out view.
          setConfig((prev) => ({ ...prev, user: null }));
          setReady(true);
        },
      ),
    [],
  );

  useEffect(() => {
    const onChange = () => void refresh();
    onChange();
    window.addEventListener(AUTH_CHANGED_EVENT, onChange);
    return () => window.removeEventListener(AUTH_CHANGED_EVENT, onChange);
  }, [refresh]);

  const value = useMemo<AuthState>(
    () => ({
      ready,
      publicDemo: config.public_demo,
      user: config.user,
      canEdit: Boolean(config.user?.can_edit),
      login: async (username: string, password: string) => {
        await apiLogin(username, password);
        await refresh();
      },
      logout: apiLogout,
    }),
    [ready, config, refresh],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
