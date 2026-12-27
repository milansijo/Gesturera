import React, { useState } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import AuthLayout from '../AuthLayout';
import PasswordField from '../PasswordField';
import { api } from '../api';

export default function Signup() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const navigate = useNavigate();

  const handleSignup = async (e) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await api('/api/signup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      });

      navigate('/login');
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthLayout title="Create an account" error={error}>
      <form onSubmit={handleSignup}>
        <label className="field-label" htmlFor="signup-email">Email</label>
        <input
          id="signup-email"
          type="email"
          className="input"
          autoComplete="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          required
        />
        <PasswordField
          id="signup-password"
          autoComplete="new-password"
          minLength={8}
          aria-describedby="signup-password-hint"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <p id="signup-password-hint" className="field-hint">At least 8 characters</p>
        <button id="signup-submit" type="submit" className="btn btn-primary" disabled={loading}>
          {loading ? 'Creating account…' : 'Create an account'}
        </button>
      </form>
      <p className="auth-link">Already have an account? <Link to="/login">Sign in</Link></p>
    </AuthLayout>
  );
}
