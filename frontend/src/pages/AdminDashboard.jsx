import React, { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../api';
import Brand from '../Brand';

export default function AdminDashboard() {
  const [metrics, setMetrics] = useState(null);
  const [users, setUsers] = useState([]);
  const [modelInfo, setModelInfo] = useState(null);
  const [denied, setDenied] = useState(false);
  const [error, setError] = useState(null);
  const [reloadStatus, setReloadStatus] = useState(null);
  const [reloadMsg, setReloadMsg] = useState('');
  const navigate = useNavigate();

  useEffect(() => {
    if (!localStorage.getItem('token')) {
      navigate('/login');
      return;
    }

    let active = true;
    let detailsLoaded = false;
    const load = async (path, setData) => {
      const data = await api(path);
      if (active) setData(data);
    };

    const refresh = async () => {
      try {
        const requests = [load('/api/admin/system', setMetrics)];
        // Users and model info are only needed once, but retry them until they arrive
        if (!detailsLoaded) {
          requests.push(load('/api/admin/model-info', setModelInfo), load('/api/admin/users', setUsers));
        }
        await Promise.all(requests);
        if (!active) return;
        detailsLoaded = true;
        setError(null);
      } catch (err) {
        if (!active) return;
        if (err.status === 401) {
          localStorage.removeItem('token');
          navigate('/login');
        } else if (err.status === 403) {
          clearInterval(interval);
          setDenied(true);
        } else {
          // Temporary failure: keep the last data on screen and let the next poll recover
          setError(err.message);
        }
      }
    };

    // Poll metrics every 5 seconds to get live active users
    const interval = setInterval(refresh, 5000);
    refresh();

    return () => {
      active = false;
      clearInterval(interval);
    };
  }, [navigate]);

  const handleReloadModel = async () => {
    setReloadStatus('loading');
    setReloadMsg('');
    try {
      const data = await api('/api/admin/reload-model', { method: 'POST' });
      setReloadStatus('success');
      setReloadMsg(data.message || 'Model reloaded successfully');
    } catch (err) {
      if (err.status === 401) {
        localStorage.removeItem('token');
        navigate('/login');
        return;
      }
      setReloadStatus('error');
      setReloadMsg(err.message);
    }
    api('/api/admin/model-info').then(setModelInfo, () => {});
    setTimeout(() => {
      setReloadStatus(null);
      setReloadMsg('');
    }, 5000);
  };

  const reloading = reloadStatus === 'loading';

  if (denied) {
    return (
      <main className="message-page">
        <h1>Access denied</h1>
        <p>You need administrator privileges to view this page.</p>
        <Link className="btn btn-primary" to="/workspace">Open workspace</Link>
      </main>
    );
  }

  return (
    <div className="app">
      <header className="header">
        <Brand />
        <div className="header-actions">
          <Link className="btn" to="/workspace">Workspace</Link>
          <button className="btn" onClick={() => {
            localStorage.removeItem('token');
            navigate('/login');
          }}>Logout</button>
        </div>
      </header>

      <main className="admin">
        <h1>Admin</h1>
        {error && <div className="toast toast-error" role="alert">{error} Retrying…</div>}

        <dl className="stats">
          <div>
            <dt>Server</dt>
            <dd className={error ? 'is-bad' : metrics ? 'is-good' : undefined}>
              {error ? 'Unavailable' : metrics ? 'Running' : '…'}
            </dd>
          </div>
          <div>
            <dt>Accounts</dt>
            <dd>{metrics ? metrics.total_users : '…'}</dd>
          </div>
          <div>
            <dt>Signing now</dt>
            <dd>{metrics ? metrics.active_connections : '…'}</dd>
          </div>
        </dl>

        <section className="panel">
          <div className="panel-header">
            <h2>Sign model</h2>
            <button className="btn" onClick={handleReloadModel} disabled={reloading}>
              {reloading ? 'Reloading…' : 'Reload model'}
            </button>
          </div>

          {reloadStatus && !reloading && (
            <div role="status" className={`toast ${reloadStatus === 'success' ? 'toast-success' : 'toast-error'}`}>
              {reloadMsg}
            </div>
          )}

          {modelInfo ? (
            <>
              {!modelInfo.loaded_at && (
                <div className="toast toast-error" role="status">
                  No sign model is loaded, so signs can't be translated. {modelInfo.model_file_exists ? 'Check the model file' : 'Add the model file'} on the server, then reload the model.
                </div>
              )}
              <dl className="details">
                <div>
                  <dt>Loaded</dt>
                  <dd>{modelInfo.loaded_at ? new Date(modelInfo.loaded_at).toLocaleString() : 'Never'}</dd>
                </div>
                <div>
                  <dt>File changed</dt>
                  <dd>{modelInfo.model_file_modified ? new Date(modelInfo.model_file_modified).toLocaleString() : 'No file'}</dd>
                </div>
                <div>
                  <dt>File size</dt>
                  <dd>{modelInfo.model_file_size_kb} KB</dd>
                </div>
                {modelInfo.loaded_at && (
                  <div>
                    <dt>Reads movement</dt>
                    <dd>{modelInfo.input_size === 126 ? 'Yes' : 'No, handshapes only'}</dd>
                  </div>
                )}
              </dl>
              {modelInfo.loaded_at && (
                <>
                  <h3>Recognised signs ({modelInfo.num_classes})</h3>
                  <ul className="sign-list">
                    {(modelInfo.classes ?? []).map(c => <li key={c}>{c}</li>)}
                  </ul>
                </>
              )}
            </>
          ) : (
            <p className="quiet">Loading model details…</p>
          )}
        </section>

        <section className="panel">
          <div className="panel-header"><h2>Accounts</h2></div>
          {users.length > 0 ? (
            <div className="table-scroll" tabIndex={0} role="region" aria-label="Accounts">
              <table className="admin-table">
                <thead>
                  <tr>
                    <th scope="col">Email</th>
                    <th scope="col">Role</th>
                    <th scope="col">Joined</th>
                    <th scope="col">ID</th>
                  </tr>
                </thead>
                <tbody>
                  {users.map(u => (
                    <tr key={u.id}>
                      <td>{u.email}</td>
                      <td><span className={`role role-${u.role}`}>{u.role}</span></td>
                      <td>{new Date(u.created_at).toLocaleDateString()}</td>
                      <td>{u.id}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="quiet">Loading accounts…</p>
          )}
        </section>
      </main>
    </div>
  );
}
