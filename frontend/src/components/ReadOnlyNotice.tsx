import { Link } from 'react-router-dom';
import { Lock } from 'lucide-react';
import { useAuth } from '../auth/context';

/** Shown on pages with editing actions when the visitor is not a logged-in planner. */
export function ReadOnlyNotice({ what }: { what: string }) {
  const { canEdit, user, isGuest } = useAuth();
  if (canEdit) return null;
  if (isGuest) {
    return (
      <div className="alert-box" style={{ marginBottom: 16 }}>
        <Lock size={14} /> Guest mode: you can generate plans and run what-if re-plans, but changes are not saved.{' '}
        <Link to="/login">Log in as a planner</Link> to {what}.
      </div>
    );
  }
  return (
    <div className="alert-box" style={{ marginBottom: 16 }}>
      <Lock size={14} /> View only: {user ? `${user.display_name} is a ${user.role.toLowerCase()}` : 'you are not logged in'}.{' '}
      {user ? `Only planners can ${what}.` : <><Link to="/login">Log in as a planner</Link> to {what}.</>}
    </div>
  );
}
