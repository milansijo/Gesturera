// MediaPipe hand landmark numbers (0 is the wrist)
export const FINGERS = [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12], [13, 14, 15, 16], [17, 18, 19, 20]];
export const PALM = [0, 1, 5, 9, 13, 17];
export const SIGNS = [...'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'SPACE'];

const mid = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
const towards = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
const at = ([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`;

/** SVG paths for a hand: the palm, and for each finger its curve and the joint that blends it into the palm. */
export function handPaths(xy) {
  const p = Array.from({ length: 21 }, (_, i) => [xy[i * 2], xy[i * 2 + 1]]);

  // One landmark marks the wrist, so give it a width: a point on the thumb side and one opposite
  const [wx, wy] = p[0];
  const length = Math.hypot(p[9][0] - wx, p[9][1] - wy);
  let across = [-(p[9][1] - wy) / length * 6, (p[9][0] - wx) / length * 6];
  if (across[0] * (p[1][0] - wx) + across[1] * (p[1][1] - wy) < 0) across = across.map(v => -v);
  const palm = [[wx + across[0], wy + across[1]], p[1], p[5], p[9], p[13], p[17], [wx - across[0], wy - across[1]]];

  const heart = towards(p[0], mid(p[5], p[17]), 0.55);
  return {
    palm: `M${palm.map(at).join('L')}Z`,
    fingers: FINGERS.map(ids => {
      const [a, b, c, d] = ids.map(i => p[i]);
      return {
        curve: `M${at(a)}L${at(mid(a, b))}Q${at(b)} ${at(mid(b, c))}Q${at(c)} ${at(mid(c, d))}L${at(d)}`,
        joint: `M${at(a)}L${at(towards(a, heart, 0.3))}`,
      };
    }),
  };
}
