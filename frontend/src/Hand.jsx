import { memo } from 'react';
import signs from './signs.json';
import { handPaths } from './handShape';

const drawings = Object.fromEntries(Object.entries(signs).map(([sign, { p, o }]) => {
  const { palm, fingers } = handPaths(p);
  return [sign, { palm, fingers: o.map(f => fingers[f]) }];
}));

/**
 * Line drawing of a sign, mirrored like the camera view. Always shown next to the letter it stands for.
 *
 * signs.json holds one typical recorded hand per sign (see src/export_signs.py in the project folder):
 * p = 21 landmarks as x,y pairs in a 100x100 box, o = fingers ordered from far to near.
 */
function Hand({ sign }) {
  const { palm, fingers } = drawings[sign];
  return (
    <svg className="hand" viewBox="0 0 100 100" aria-hidden="true">
      <path className="hand-line" d={palm} />
      <path className="hand-skin hand-palm" d={palm} />
      {fingers.map(({ curve, joint }) => (
        <g key={curve}>
          <path className="hand-line" d={curve} />
          <path className="hand-skin" d={curve} />
          <path className="hand-skin" d={joint} />
        </g>
      ))}
    </svg>
  );
}

export default memo(Hand);
