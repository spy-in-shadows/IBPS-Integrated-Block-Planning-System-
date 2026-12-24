import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { AppTopbar } from './components/AppTopbar';
import { Sidebar } from './components/Sidebar';
import { Loader } from './components/ui';
import { useAuth } from './auth/context';
import './App.css';

// Each page is its own chunk, fetched the first time its route is opened.
const LoginPage = lazy(() => import('./pages/LoginPage'));
const IngestionPage = lazy(() => import('./pages/IngestionPage'));
const DashboardPage = lazy(() => import('./pages/DashboardPage'));
const TasksPage = lazy(() => import('./pages/TasksPage'));
const BlocksPage = lazy(() => import('./pages/BlocksPage'));
const ComparisonPage = lazy(() => import('./pages/ComparisonPage'));
const JointPlanPage = lazy(() => import('./pages/JointPlanPage'));
const PlanningPage = lazy(() => import('./pages/PlanningPage'));
const WhatIfPage = lazy(() => import('./pages/WhatIfPage'));
const DiagnosticsPage = lazy(() => import('./pages/DiagnosticsPage'));

function App() {
  const { ready, publicDemo, user } = useAuth();
  const location = useLocation();
  // With public demo mode off, every page except /login needs a login.
  const mustLogIn = ready && !publicDemo && !user && location.pathname !== '/login';

  if (!ready) {
    return <div className="app-shell"><main className="main-pane"><Loader /></main></div>;
  }

  return (
    <div className="app-shell">
      <Sidebar />
      <main className="main-pane">
        <AppTopbar />
        {mustLogIn ? (
          <Navigate to="/login" replace state={{ from: location.pathname }} />
        ) : (
        <Suspense fallback={<Loader />}>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/" element={<Navigate to="/dashboard" replace />} />
            <Route path="/ingestion" element={<IngestionPage />} />
            <Route path="/dashboard" element={<DashboardPage />} />
            <Route path="/tasks" element={<TasksPage />} />
            <Route path="/blocks" element={<BlocksPage />} />
            <Route path="/joint-plan" element={<JointPlanPage />} />
            <Route path="/comparison" element={<ComparisonPage />} />
            <Route path="/planning" element={<PlanningPage />} />
            <Route path="/contingency" element={<WhatIfPage />} />
            <Route path="/what-if" element={<Navigate to="/contingency" replace />} />
            <Route path="/diagnostics" element={<DiagnosticsPage />} />
          </Routes>
        </Suspense>
        )}
      </main>
    </div>
  );
}

export default App;
