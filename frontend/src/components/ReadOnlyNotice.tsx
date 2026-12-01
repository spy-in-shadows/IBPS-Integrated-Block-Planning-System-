import { Link } from 'react-router-dom';
import { Lock } from 'lucide-react';
import { useAuth } from '../auth/context';

/** Shown on pages with editing actions when the visitor is not a logged-in planner. */
export function ReadOnlyNotice({ what }: { what: string }) {
  const { canEdit, user } = useAuth();
  if (canEdit) return null;
  return (
    <div className="alert-box" style={{ marginBottom: 16 }}>
      <Lock size={14} /> View only: {user ? `${user.display_name} is a ${user.role.toLowerCase()}` : 'you are not logged in'}.{' '}
      {user ? `Only planners can ${what}.` : <><Link to="/login">Log in as a planner</Link> to {what}.</>}
    </div>
  );
}
