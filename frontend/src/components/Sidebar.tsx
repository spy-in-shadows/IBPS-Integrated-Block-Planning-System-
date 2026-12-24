import { useEffect, useRef } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { LogIn, LogOut } from 'lucide-react';
import { useAuth } from '../auth/context';

const NAV_GROUPS = [
  {
    title: 'INGESTION',
    items: [
      { num: '01', to: '/ingestion', label: 'DATA INGESTION & AUDIT' },
    ],
  },
  {
    title: 'MONITOR',
    items: [
      { num: '02', to: '/dashboard', label: 'OVERVIEW' },
      { num: '03', to: '/tasks', label: 'MAINTENANCE WORKBANK' },
    ],
  },
  {
    title: 'PLANNING & OPERATIONS',
    items: [
      { num: '04', to: '/joint-plan', label: 'JOINT WEEKLY PLAN' },
      { num: '05', to: '/comparison', label: 'PLAN COMPARISON' },
      { num: '06', to: '/planning', label: 'SCHEDULE PLANNING' },
      { num: '07', to: '/blocks', label: 'BLOCK TIMETABLE' },
      { num: '08', to: '/contingency', label: 'CONTINGENCY CONTROL' },
    ],
  },
  {
    title: 'TECHNICAL',
    items: [
      { num: '09', to: '/diagnostics', label: 'DIAGNOSTICS & AUDIT' },
    ],
  },
];

export function Sidebar() {
  const navRef = useRef<HTMLElement>(null);
  const { pathname } = useLocation();

  // On phones the nav is a horizontal strip: keep the current page's link in view.
  useEffect(() => {
    const active = navRef.current?.querySelector<HTMLElement>('.nav-link.active');
    if (active && typeof active.scrollIntoView === 'function') {
      active.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
  }, [pathname]);

  return (
    <aside className="sidebar">
      <div className="sidebar-brand">
        <div className="brand-code">IBPS</div>
        <div className="brand-name">INTEGRATED BLOCK PLANNING SYSTEM</div>
        <div className="brand-sub">MINISTRY OF RAILWAYS — DECISION SUPPORT</div>
      </div>

      <nav ref={navRef} className="sidebar-nav" aria-label="Primary navigation">
        {NAV_GROUPS.map((group) => (
          <div key={group.title} className="nav-group">
            <div className="nav-label">{group.title}</div>
            {group.items.map(({ num, to, label }) => (
              <NavLink key={to} to={to} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}>
                <span className="nav-num mono">{num}</span>
                <span className="nav-text">{label}</span>
              </NavLink>
            ))}
          </div>
        ))}
      </nav>

      <AccountBox />

      <div className="sidebar-status sidebar-system">
        <div className="nav-label">SYSTEM STATUS</div>
        <StatusLine label="API CONNECTED" />
        <StatusLine label="SYNTHETIC DEMO DATA" alert />
        <p>Decision-support prototype. Synthetic data only. Final approval remains with railway personnel.</p>
      </div>
    </aside>
  );
}

function AccountBox() {
  const { user, logout } = useAuth();
  return (
    <div className="sidebar-status sidebar-account" aria-label="Account">
      <div className="nav-label">ACCOUNT</div>
      {user ? (
        <>
          <StatusLine label={`${user.display_name} · ${user.role}`} />
          <p>{user.can_edit ? 'Planner: can upload, plan and approve.' : 'Viewer: read-only access.'}</p>
          <button type="button" className="secondary-action" onClick={logout}>
            <LogOut size={13} /> Log out
          </button>
        </>
      ) : (
        <>
          <StatusLine label="VIEW ONLY (NOT LOGGED IN)" alert />
          <Link to="/login" className="secondary-action">
            <LogIn size={13} /> Log in
          </Link>
        </>
      )}
    </div>
  );
}

function StatusLine({ label, alert = false }: { label: string; alert?: boolean }) {
  return (
    <div className={`side-status-line ${alert ? 'alert' : ''}`}>
      <span className="status-square" />
      {label}
    </div>
  );
}

