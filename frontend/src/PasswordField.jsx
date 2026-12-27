import { useState } from 'react';

export default function PasswordField({ id, ...props }) {
  const [visible, setVisible] = useState(false);
  return (
    <>
      <label className="field-label" htmlFor={id}>Password</label>
      <div className="password-field">
        <input id={id} type={visible ? 'text' : 'password'} className="input" required {...props} />
        <button type="button" className="password-toggle" aria-controls={id} onClick={() => setVisible(v => !v)}>
          {visible ? 'Hide' : 'Show'}
        </button>
      </div>
    </>
  );
}
