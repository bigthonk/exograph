import { renderPortrait, type PortraitSnapshot } from './index';

// Invented branching stems with occasional cross-links, no Atlas or server.
function garden(size: number): PortraitSnapshot {
  const key = (i: number) => `seed-${String(i).padStart(3, '0')}`;
  const nodes = Array.from({ length: size }, (_, i) => ({ key: key(i) }));
  const edges = [];
  for (let i = 1; i < size; i++) {
    const parent = Math.floor((i - 1) / 5);
    edges.push({ from: key(parent), to: key(i) });
    if (i > 7 && i % 3 === 0) edges.push({ from: key(i - 7), to: key(i) });
  }
  return { source: 'fictional', nodes, edges };
}

const before = garden(61);
const after = garden(181);

export const snapshot = renderPortrait({ snapshot: after });
export const pair = renderPortrait({ before, after }, 'dark');
