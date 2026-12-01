import { useState } from 'react';
import type { FormEvent } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { LogIn } from 'lucide-react';
import { useAuth } from '../auth/context';
import { Card, CardHeader } from '../components/ui';

/** OAuth2 password login. Planners can change data; viewers (and, in public demo mode, anyone) can look. */
export default function LoginPage() {
  const { user, publicDemo, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? '/dashboard';
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (user) return <Navigate to={from} replace />;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username.trim(), password);
      navigate(from, { replace: true });
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page" style={{ maxWidth: 440, margin: '48px auto' }}>
      <Card>
        <CardHeader title="Log In" sub="Planners can upload data, generate and approve plans" />
        <form onSubmit={submit} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <label className="field">
            <span>Username</span>
            <input value={username} autoComplete="username" required onChange={(e) => setUsername(e.target.value)} />
          </label>
          <label className="field">
            <span>Password</span>
            <input
              type="password"
              value={password}
              autoComplete="current-password"
              required
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          {error && <div className="alert-box" role="alert">{error}</div>}
          <button className="primary-action" type="submit" disabled={busy || !username.trim() || !password}>
            <LogIn size={14} /> {busy ? 'Logging in...' : 'Log In'}
          </button>
          {publicDemo && (
            <p className="dim tiny">
              No account? You can browse the whole demo read-only without logging in.
            </p>
          )}
        </form>
      </Card>
    </div>
  );
}
