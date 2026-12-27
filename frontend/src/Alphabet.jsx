import { memo } from 'react';
import Hand from './Hand';
import { SIGNS } from './handShape';

/** Every sign the model knows. `active` highlights the one being signed. */
function Alphabet({ active }) {
  return (
    <ul className="alphabet">
      {SIGNS.map(sign => (
        <li key={sign} className={sign === active ? 'is-active' : undefined}>
          <Hand sign={sign} />
          {sign === 'SPACE' ? 'Space' : sign}
        </li>
      ))}
    </ul>
  );
}

export default memo(Alphabet);
