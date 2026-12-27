import { useState } from 'react';
import Hand from './Hand';

const MAX_LETTERS = 8;

/** Type a word and see it fingerspelled. */
export default function Speller() {
  const [word, setWord] = useState('HELLO');

  return (
    <div className="speller">
      <div className="speller-word" aria-hidden="true">
        {[...word].map((letter, i) => (
          <div key={i}>
            <Hand sign={letter} />
            {letter}
          </div>
        ))}
      </div>
      <label htmlFor="speller-input">Type a word to see it in signs</label>
      <input
        id="speller-input"
        className="input"
        value={word}
        onChange={(e) => setWord(e.target.value.toUpperCase().replace(/[^A-Z]/g, '').slice(0, MAX_LETTERS))}
        autoComplete="off"
        spellCheck="false"
      />
    </div>
  );
}
