import { Link } from 'react-router-dom';

export default function NotFound() {
  return (
    <main className="message-page">
      <h1>Page not found</h1>
      <p>There is nothing at this address.</p>
      <Link className="btn btn-primary" to="/">Back to home</Link>
    </main>
  );
}
