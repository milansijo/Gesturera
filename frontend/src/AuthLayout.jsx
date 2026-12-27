import Brand from './Brand';

export default function AuthLayout({ title, error, children }) {
  return (
    <div className="auth">
      <header className="header"><Brand /></header>
      <main className="auth-form">
        <h1>{title}</h1>
        {error && <div className="auth-error" role="alert">{error}</div>}
        {children}
      </main>
    </div>
  );
}
