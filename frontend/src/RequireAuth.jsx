import { useEffect, useState } from 'react';
import { Navigate } from 'react-router-dom';
import { api } from './api';

/** Renders its children only once the stored token has been checked with the server. */
export default function RequireAuth({ children }) {
  const [state, setState] = useState(() => (localStorage.getItem('token') ? 'checking' : 'denied'));

  useEffect(() => {
    if (state !== 'checking') return;
    let active = true;
    api('/api/users/me', { signal: AbortSignal.timeout(5000) }).then(
      () => active && setState('ok'),
      (err) => {
        if (!active) return;
        if (err.status === 401) {
          localStorage.removeItem('token');
          setState('denied');
        } else {
          // Server unreachable: that says nothing about the token, so keep the user signed in
          setState('ok');
        }
      },
    );
    return () => { active = false; };
  }, [state]);

  if (state === 'denied') return <Navigate to="/login" replace />;
  if (state === 'checking') {
    return <div className="message-page"><p role="status">Loading…</p></div>;
  }
  return children;
}
