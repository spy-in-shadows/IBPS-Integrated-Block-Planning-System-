import { Link, useLocation } from 'react-router-dom';
import { useAuth } from '../auth/context';
import { RAILWAY_TIME_ZONE } from '../lib/format';

export function AppTopbar() {
  const location = useLocation();
  const { isGuest } = useAuth();
  const labels: Record<string, string> = {
    '/dashboard': 'Operations overview',
    '/tasks': 'Maintenance workbank',
    '/blocks': 'Block timetable',
    '/joint-plan': 'Joint weekly plan',
    '/comparison': 'Plan comparison',
    '/planning': 'Schedule planning',
    '/contingency': 'Contingency control',
    '/ingestion': 'Data intake',
    '/diagnostics': 'Diagnostics',
    '/login': 'Log in',
  };

  return (
    <div className="app-topbar">
      <div className="topbar-context">
        <span className="topbar-kicker">IBPS / Control desk</span>
        <span className="topbar-separator">/</span>
        <strong>{labels[location.pathname] ?? 'Operations'}</strong>
      </div>
      <div className="topbar-meta">
        {isGuest && (
          <span
            className="topbar-guest"
            role="status"
            title="You can generate plans, run what-if re-plans and reset to the demo fixture. Your changes are kept only while this server runs and are not saved; approving plans and uploading data need a planner login."
          >
            Guest mode: changes are not saved · <Link to="/login">Log in</Link>
          </span>
        )}
        <span className="topbar-live"><span /> API connected</span>
        <span className="topbar-data">Synthetic planning environment</span>
        <span className="topbar-clock mono">{new Date().toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', timeZone: RAILWAY_TIME_ZONE })}</span>
      </div>
    </div>
  );
}
