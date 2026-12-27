import { Link } from 'react-router-dom';
import Alphabet from '../Alphabet';
import Brand from '../Brand';
import Speller from '../Speller';

export default function Landing() {
  return (
    <div className="landing">
      <header className="header">
        <Brand />
        <nav className="header-actions">
          <Link className="btn" to="/login">Sign in</Link>
          <Link className="btn btn-primary" to="/signup">Sign up</Link>
        </nav>
      </header>

      <main>
        <section className="intro">
          <h1>Sign a letter. See it typed.</h1>
          <p>
            Gesturera reads the American Sign Language alphabet through your webcam
            and turns it into text while you sign.
          </p>
        </section>

        <Speller />

        <section>
          <h2>How it works</h2>
          <ol className="columns">
            <li>
              <h3>Turn on your camera</h3>
              <p>Any laptop or phone with a recent browser will do. There is nothing to install.</p>
            </li>
            <li>
              <h3>Hold a letter</h3>
              <p>Keep your hand steady for about half a second and the letter is added to your text.</p>
            </li>
            <li>
              <h3>Keep going</h3>
              <p>For a double letter, keep the sign and slide your hand a little to the side.</p>
            </li>
          </ol>
        </section>

        <section>
          <h2>The signs it knows</h2>
          <Alphabet />
          <p className="note">
            Drawn from the recordings that taught Gesturera each sign, and mirrored like your camera.
            J and Z are movements, so they show a single moment.
          </p>
        </section>

        <section>
          <h2>Your video stays with you</h2>
          <div className="columns">
            <div>
              <h3>On your device</h3>
              <p>The camera picture. It is never uploaded.</p>
            </div>
            <div>
              <h3>Sent to the server</h3>
              <p>The position of 21 points on your hand, as numbers, to work out the letter.</p>
            </div>
            <div>
              <h3>Saved to your account</h3>
              <p>Each letter you hold steady, and when you signed it.</p>
            </div>
          </div>
        </section>
      </main>

      <footer className="footer">© {new Date().getFullYear()} Gesturera</footer>
    </div>
  );
}
