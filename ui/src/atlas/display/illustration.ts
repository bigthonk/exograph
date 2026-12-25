// The anonymous picture: invented from constants alone. It takes no argument, so nothing
// about a real graph (its size included) can change it.

import { seeded } from '../hash';
import type { DisplayActivity, DisplayFrame, DisplayLink, DisplayNode } from './types';

const SEED = 694;
/** Each cluster's centre and its number of dots, spread wider than tall as a screen is. */
const CLUSTERS = [
  [0, 0, 34],
  [-430, -120, 26],
  [420, -150, 28],
  [-250, 215, 22],
  [265, 205, 24],
  [-690, 130, 15],
  [690, 110, 17],
  [40, -290, 14],
] as const;
/** Pairs of clusters whose centres are linked. */
const BRIDGES = [
  [0, 1],
  [0, 2],
  [0, 3],
  [0, 4],
  [1, 5],
  [2, 6],
  [0, 7],
  [3, 5],
  [4, 6],
] as const;

function draw(): DisplayFrame {
  const random = seeded(SEED);
  const nodes: DisplayNode[] = [];
  const links: DisplayLink[] = [];
  CLUSTERS.forEach(([cx, cy, count], c) => {
    const first = nodes.length;
    for (let i = 0; i < count; i++) {
      // A sunflower, loosened a little: even spacing with no rows.
      const angle = i * 2.399963 + c;
      const distance = i === 0 ? 0 : 27 * Math.sqrt(i) + random() * 9;
      const node = {
        id: `${c}-${i}`,
        x: cx + Math.cos(angle) * distance,
        y: cy + Math.sin(angle) * distance * 0.92,
        r: i === 0 ? 9 : 2.5 + random() ** 2 * 4.5,
      };
      if (i > 0) {
        // To the nearest dot before it, so each cluster is one connected spray.
        const near = nodes
          .slice(first)
          .reduce((a, b) =>
            Math.hypot(b.x - node.x, b.y - node.y) < Math.hypot(a.x - node.x, a.y - node.y) ? b : a,
          );
        links.push({ from: node.id, to: near.id });
        if (random() < 0.3 && near.id !== `${c}-0`) links.push({ from: node.id, to: `${c}-0` });
      }
      nodes.push(node);
    }
  });
  for (const [a, b] of BRIDGES) links.push({ from: `${a}-0`, to: `${b}-0` });
  return { nodes, links };
}

let made: DisplayFrame | null = null;

/** The same picture every time. */
export function illustration(): DisplayFrame {
  made ??= draw();
  return made;
}

/** An endless run of invented pulses along the picture's own links. */
export function illustrationBeats(): () => DisplayActivity {
  const random = seeded(SEED + 1);
  const { links } = illustration();
  return () => {
    const link = links[Math.floor(random() * links.length)];
    return link
      ? { kind: 'traverse', from: link.from, nodes: [link.to] }
      : { kind: 'read', nodes: [] };
  };
}
