// A made-up project for the demo and the tests: fifteen weeks of an invented harbour
// festival. Every place comes from a fixed seed; nothing was taken from a real vault.

import { seeded } from '../../atlas/hash';
import type { MovieEdge, MovieFrame, MovieInput, MovieNode } from './types';

const WEEKS = 15;
/** Points after each week: slow at first, a busy middle, a quiet end. */
const POINTS = [5, 7, 10, 15, 22, 31, 42, 52, 61, 69, 76, 82, 87, 90, 92];
const HUBS = [
  { x: 0, y: 0 },
  { x: 300, y: -120 },
  { x: -310, y: -70 },
  { x: 170, y: 190 },
  { x: -190, y: 180 },
];
const GOLDEN = Math.PI * (3 - Math.sqrt(5));

/** The invented project as weekly frames, with three captions. The `at` is the week. */
export function fictionalProject(): MovieInput {
  const random = seeded(693);
  const total = POINTS.at(-1) ?? 0;
  const nodes: MovieNode[] = [];
  const edges: MovieEdge[] = [];
  for (let i = 0; i < total; i++) {
    const hub = i % HUBS.length;
    const nth = Math.floor(i / HUBS.length);
    const at = HUBS[hub] ?? { x: 0, y: 0 };
    const angle = nth * GOLDEN + hub;
    const reach = nth === 0 ? 0 : 26 + 25 * Math.sqrt(nth);
    nodes.push({
      id: `point ${i}`,
      x: at.x + Math.cos(angle) * reach,
      y: at.y + Math.sin(angle) * reach,
      r: nth === 0 ? 13 : 4 + 4 * random(),
    });
    if (nth === 0) {
      if (hub > 0) edges.push({ from: `point ${hub}`, to: 'point 0' });
      continue;
    }
    edges.push({ from: `point ${i}`, to: `point ${hub}` });
    // Some also link to an earlier point of any part of the project.
    const other = Math.floor(random() * i);
    if (random() < 0.45 && other !== hub) edges.push({ from: `point ${i}`, to: `point ${other}` });
  }
  const frames = Array.from({ length: WEEKS }, (_, week): MovieFrame => {
    // One early idea is dropped in week 9: a graph that grows still loses some.
    const has = (id: string) => {
      const i = Number(id.slice('point '.length));
      return i < (POINTS[week] ?? total) && !(i === 11 && week >= 9);
    };
    return {
      at: week,
      nodes: nodes.filter((n) => has(n.id)),
      edges: edges.filter((e) => has(e.from) && has(e.to)),
    };
  });
  return {
    frames,
    captions: [
      { at: 0, text: 'A made-up project: the first plan' },
      { at: 5, text: 'Five weeks in, the parts begin to connect' },
      { at: 13, text: 'Fifteen weeks later' },
    ],
  };
}
