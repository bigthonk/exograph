// Invented nights for the tests and the demo. The same count always gives the same night.

import type { RecapChange, RecapGraph, RecapPlace } from './types';

const TOPICS = ['Harbor', 'Tide table', 'Berth', 'Crane', 'Ferry', 'Pilot', 'Lighthouse', 'Dock'];
const PAPERS = ['plan', 'survey', 'log', 'review', 'budget'];
const WRITERS = ['agent:scout', 'agent:ledger', 'person:alice'];
const START = Date.parse('2026-12-24T22:40:00Z');

export interface Night {
  changes: RecapChange[];
  graph: RecapGraph;
}

/** A small, fixed random sequence (mulberry32). */
function dice(seed: number) {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** The note `i`, in one of eight clusters around the middle. */
function place(i: number, roll: () => number): RecapPlace {
  const topic = i % TOPICS.length;
  const turn = (topic / TOPICS.length) * Math.PI * 2;
  const angle = roll() * Math.PI * 2;
  const out = 30 + 130 * Math.sqrt(roll());
  return {
    id: `note-${i}`,
    x: Math.cos(turn) * 520 + Math.cos(angle) * out,
    y: Math.sin(turn) * 260 + Math.sin(angle) * out * 0.7,
    title: `${TOPICS[topic] ?? ''} ${PAPERS[Math.floor(i / 8) % PAPERS.length] ?? ''} ${Math.floor(i / 40) + 1}`,
  };
}

/** A night of `count` changes in six sittings, on a map of 120 notes, given as it is now. */
export function syntheticNight(count: number): Night {
  const roll = dice(673);
  const pick = <T>(from: readonly T[]) => from[Math.floor(roll() * from.length)] as T;
  const notes = Array.from({ length: 120 }, (_, i) => place(i, roll));
  const edges: Array<{ id: string; from: string; to: string }> = Array.from(
    { length: 110 },
    (_, i) => ({ id: `old-${i}`, from: pick(notes).id, to: pick(notes).id }),
  );
  const changes = Array.from({ length: count }, (_, i): RecapChange => {
    const sitting = Math.floor((i * 6) / count);
    const minutes = sitting * 75 + (i - Math.ceil((sitting * count) / 6)) * (60 / count) * 2;
    const common = {
      id: `change-${i}`,
      at: new Date(START + Math.floor(minutes * 60_000)).toISOString(),
      contributor: WRITERS[(sitting + (roll() < 0.2 ? 1 : 0)) % WRITERS.length] as string,
    };
    const kind = i % 5;
    if (kind === 0) {
      const added = place(notes.length, roll);
      notes.push(added);
      return { ...common, kind: 'note', place: added };
    }
    if (kind < 3) return { ...common, kind: 'observation', place: pick(notes) };
    const from = kind === 3 ? (notes.at(-1) as RecapPlace) : pick(notes);
    const to = pick(notes);
    edges.push({ id: common.id, from: from.id, to: to.id });
    return { ...common, kind: 'edge', from, to };
  });
  return { changes, graph: { notes, edges } };
}

/** The same night, written in one instant. */
export function atOnce(count: number): Night {
  const night = syntheticNight(count);
  const at = '2026-12-25T02:00:00.000Z';
  return { ...night, changes: night.changes.map((change) => ({ ...change, at })) };
}

/** Notes and links whose other end the viewer may not see, or that have no place yet. */
export function missingEnds(): Night {
  const here = { id: 'here', x: 0, y: 0, title: 'Harbor plan' };
  const there = { id: 'there', x: 300, y: 120, title: 'Tide table' };
  const lost = { id: 'lost', x: Number.NaN, y: 0, title: 'Unplaced note' };
  const at = (minute: number) => `2026-12-25T01:${String(minute).padStart(2, '0')}:00Z`;
  return {
    graph: { notes: [here], edges: [{ id: 'dangling', from: 'here', to: 'nowhere' }] },
    changes: [
      {
        kind: 'edge',
        id: 'to-hidden',
        at: at(0),
        contributor: 'agent:scout',
        from: here,
        to: null,
      },
      { kind: 'edge', id: 'to-lost', at: at(1), contributor: 'agent:scout', from: here, to: lost },
      { kind: 'observation', id: 'in-hidden', at: at(2), place: null },
      { kind: 'edge', id: 'early', at: at(10), contributor: 'agent:scout', from: here, to: there },
      { kind: 'note', id: 'late', at: at(30), contributor: 'agent:ledger', place: there },
    ],
  };
}
