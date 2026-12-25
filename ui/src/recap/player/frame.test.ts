// What the map shows at each moment, for nights of 0, 1 and 1,000 changes, writes in one
// instant, missing ends and seeking backwards.

import { describe, expect, it } from 'vitest';

import { worldToScreen } from '../../atlas/camera';
import { drawFrame, overview } from './draw';
import { atOnce, missingEnds, syntheticNight, type Night } from './fixture';
import { drawnCurve, frameAt } from './frame';
import {
  burstAt,
  instant,
  MAX_BURSTS,
  nextStop,
  planRecap,
  previousStop,
  RECAP_MS,
  type RecapPlan,
} from './plan';
import type { RecapChange } from './types';

const planOf = ({ changes, graph }: Night) => planRecap(changes, graph);
const HERE = { id: 'a', x: 0, y: 0 };
const THERE = { id: 'b', x: 100, y: 50 };
const noteAt = (id: string, at: string): RecapChange => ({
  kind: 'note',
  id,
  at,
  place: { ...HERE, id },
});
const times = (plan: RecapPlan, step = 50) =>
  Array.from({ length: Math.floor(plan.duration / step) + 1 }, (_, i) => i * step);

/** Every call and style a frame gives the canvas, in order. */
function painted(plan: RecapPlan, ms: number, still = false): string[] {
  const log: string[] = [];
  const ctx = new Proxy({} as CanvasRenderingContext2D, {
    get:
      (_, name) =>
      (...args: unknown[]) =>
        log.push(`${String(name)}(${args.join()})`),
    set: (_, name, value) => log.push(`${String(name)}=${String(value)}`) > 0,
  });
  const viewport = { width: 800, height: 320 };
  const ink = { ink: 'INK', paper: 'PAPER' };
  drawFrame(ctx, frameAt(plan, ms, still), overview(plan, viewport), viewport, 2, ink);
  return log;
}

describe('a night without changes', () => {
  it('is the map as it is, with nothing to play', () => {
    const plan = planOf(syntheticNight(0));
    expect(plan.duration).toBe(0);
    const frame = frameAt(plan, 0);
    expect(frame.notes).toHaveLength(120);
    expect(frame.edges).toHaveLength(110);
    expect(new Set([...frame.notes, ...frame.edges].map((x) => x.tone))).toEqual(
      new Set(['before']),
    );
    expect(frame.rings).toEqual([]);
  });

  it('draws an empty map without a graph', () => {
    const plan = planRecap([]);
    expect(frameAt(plan, 0)).toEqual({ burst: null, notes: [], edges: [], rings: [] });
    expect(painted(plan, 0).join()).not.toMatch(/NaN|Infinity/);
  });
});

describe('a single change', () => {
  const plan = planRecap(
    [{ kind: 'edge', id: 'e', at: '2026-12-25T01:00:00Z', from: HERE, to: THERE }],
    { notes: [HERE, THERE], edges: [{ id: 'e', from: 'a', to: 'b' }] },
  );

  it('is kept back from today’s graph, then drawn along its curve to its destination', () => {
    expect(plan.duration).toBeLessThan(RECAP_MS);
    expect(frameAt(plan, 0).edges).toEqual([]);
    const seen = times(plan, 20).map((ms) => frameAt(plan, ms));
    const drawn = seen.map((frame) => frame.edges[0]?.drawn ?? 0);
    expect(drawn).toEqual([...drawn].sort((a, b) => a - b));
    expect(drawn.filter((d) => d > 0 && d < 1).length).toBeGreaterThan(10);
    // The head never leaps, and it ends on the note itself.
    const heads = seen.flatMap((f) => (f.edges[0] ? [drawnCurve(f.edges[0]).head] : []));
    heads.slice(1).forEach((head, i) => {
      const last = heads[i] ?? head;
      expect(Math.hypot(head.x - last.x, head.y - last.y)).toBeLessThan(12);
    });
    expect(heads.at(-1)).toEqual({ x: 100, y: 50 });
    // The ring opens where the curve lands, and only then.
    const ring = seen.find((frame) => frame.rings.length > 0);
    expect(ring?.rings[0]).toMatchObject({ x: 100, y: 50 });
    expect(ring?.edges[0]?.drawn).toBe(1);
  });

  it('is part of the finished map', () => {
    expect(frameAt(plan, plan.duration)).toMatchObject({
      burst: null,
      edges: [{ id: 'e', drawn: 1, tone: 'changed' }],
      rings: [],
    });
  });
});

describe('a line added to a note', () => {
  it('marks the note from the moment the line plays, and not before', () => {
    const plan = planRecap(
      [{ kind: 'observation', id: 'o', at: '2026-12-25T01:00:00Z', place: HERE }],
      { notes: [HERE], edges: [] },
    );
    const start = plan.notes[0]?.lines[0]?.start ?? 0;
    const noteOf = (ms: number) => frameAt(plan, ms).notes[0];
    expect(start).toBeGreaterThan(0);
    expect(noteOf(start)).toMatchObject({ lines: 0, tone: 'before' });
    expect(noteOf(start + 1)).toMatchObject({ lines: 1, tone: 'now' });
    expect(noteOf(plan.duration)).toMatchObject({ lines: 1, tone: 'changed' });
  });
});

describe('a night of 1,000 changes', () => {
  const night = syntheticNight(1000);
  const plan = planOf(night);

  it('plays in 15 seconds, in a few bursts that hold every change in order', () => {
    expect(plan.duration).toBeLessThanOrEqual(RECAP_MS);
    expect(plan.duration).toBeGreaterThan(RECAP_MS - 100);
    // The six sittings of the fixture, an hour of quiet between them, are never mixed.
    expect(plan.bursts.length).toBeGreaterThanOrEqual(6);
    expect(plan.bursts.length).toBeLessThanOrEqual(MAX_BURSTS);
    for (const burst of plan.bursts) {
      expect((burst.last ?? 0) - (burst.first ?? 0)).toBeLessThan(30 * 60_000);
    }
    expect(plan.bursts.flatMap((burst) => burst.changes)).toEqual(night.changes);
  });

  it('finishes on the whole graph', () => {
    const last = frameAt(plan, plan.duration);
    expect(new Set(last.notes.map((n) => n.id))).toEqual(
      new Set(night.graph.notes.map((n) => n.id)),
    );
    expect(new Set(last.edges.map((e) => e.id))).toEqual(
      new Set(night.graph.edges.map((e) => e.id)),
    );
    expect([...last.notes.map((n) => n.grown), ...last.edges.map((e) => e.drawn)]).not.toContain(0);
    expect(last.edges.every((e) => e.drawn === 1) && last.notes.every((n) => n.grown === 1)).toBe(
      true,
    );
    expect(last.notes.reduce((sum, n) => sum + n.lines, 0)).toBe(400);
  });

  it('only ever adds, and never draws a link before both of its notes', () => {
    let before = { notes: 0, edges: 0 };
    for (const ms of times(plan)) {
      const frame = frameAt(plan, ms);
      const at = new Set(frame.notes.map((n) => `${n.x},${n.y}`));
      for (const { from, to } of frame.edges) {
        expect(at.has(`${from.x},${from.y}`) && at.has(`${to.x},${to.y}`)).toBe(true);
      }
      expect(frame.notes.length).toBeGreaterThanOrEqual(before.notes);
      expect(frame.edges.length).toBeGreaterThanOrEqual(before.edges);
      before = { notes: frame.notes.length, edges: frame.edges.length };
    }
  });

  it('draws the same frame again after seeking backwards, from the plan or a new one', () => {
    const forward = times(plan, 500).map((ms) => painted(plan, ms));
    const backward = times(plan, 500)
      .reverse()
      .map((ms) => painted(plan, ms))
      .reverse();
    expect(backward).toEqual(forward);
    expect(painted(planOf(syntheticNight(1000)), 7_000)).toEqual(forward[14]);
    expect(forward[14]).not.toEqual(forward[15]);
  });

  it('keeps everything in view from a camera that has no time to depend on', () => {
    for (const viewport of [
      { width: 800, height: 320 },
      { width: 280, height: 320 },
    ]) {
      const camera = overview(plan, viewport);
      for (const { id, x, y } of [
        ...plan.notes,
        ...plan.edges.map((e) => ({ id: e.id, ...e.control })),
      ]) {
        const p = worldToScreen(camera, viewport, x, y);
        expect([id, p.x >= 0 && p.x <= viewport.width]).toEqual([id, true]);
        expect([id, p.y >= 0 && p.y <= viewport.height]).toEqual([id, true]);
      }
    }
  });

  it('uses one ink and one paper', () => {
    const styles = times(plan, 700)
      .flatMap((ms) => painted(plan, ms))
      .filter((call) => /Style=/.test(call));
    expect(new Set(styles)).toEqual(
      new Set(['fillStyle=PAPER', 'fillStyle=INK', 'strokeStyle=INK']),
    );
  });
});

describe('writes in one instant', () => {
  it('play as one burst, notes before the lines and links that need them', () => {
    const plan = planOf(atOnce(1000));
    expect(plan.bursts).toHaveLength(1);
    expect(plan.duration).toBeLessThanOrEqual(RECAP_MS);
    const starts = new Map(plan.notes.map((note) => [`${note.x},${note.y}`, note.start]));
    for (const { from, to, start } of plan.edges) {
      expect(start).toBeGreaterThanOrEqual(starts.get(`${from.x},${from.y}`) ?? Infinity);
      expect(start).toBeGreaterThanOrEqual(starts.get(`${to.x},${to.y}`) ?? Infinity);
    }
  });

  it('are never split from each other, however the night around them is cut', () => {
    const at = (minute: number) => new Date(Date.UTC(2026, 11, 25, 1, minute)).toISOString();
    const changes = Array.from({ length: 200 }, (_, i) =>
      noteAt(`n${i}`, at(Math.floor(i / 10) * 3)),
    );
    const bursts = planRecap(changes).bursts;
    expect(bursts).toHaveLength(MAX_BURSTS);
    const days = bursts.map((burst) => new Set(burst.changes.map((change) => change.at)));
    expect(days.reduce((sum, set) => sum + set.size, 0)).toBe(20);
    // An even stream is cut evenly: no burst holds most of the night.
    expect(Math.max(...bursts.map((burst) => burst.changes.length))).toBeLessThanOrEqual(50);
  });
});

describe('missing ends', () => {
  const plan = planOf(missingEnds());

  it('draws nothing of a change with a hidden or unplaced end, and counts it', () => {
    expect([...plan.hidden].map((change) => change.id)).toEqual([
      'to-hidden',
      'to-lost',
      'in-hidden',
    ]);
    const last = frameAt(plan, plan.duration);
    expect(last.notes.map((n) => n.id)).toEqual(['here', 'there']);
    expect(last.edges.map((e) => e.id)).toEqual(['early']);
    for (const ms of times(plan)) {
      expect(painted(plan, ms).join()).not.toMatch(/NaN|Infinity/);
    }
  });

  it('does not put a visible note on the map only for a link to a hidden one', () => {
    const change: RecapChange = {
      kind: 'edge',
      id: 'e',
      at: '2026-12-25T01:00:00Z',
      from: HERE,
      to: null,
    };
    expect(planRecap([change]).notes).toEqual([]);
    expect(planRecap([{ ...change, from: null, to: HERE }]).notes).toEqual([]);
  });

  it('does not draw a hidden link from the graph instead', () => {
    const plan = planRecap(
      [{ kind: 'edge', id: 'e', at: '2026-12-25T01:00:00Z', from: HERE, to: null }],
      { notes: [HERE, THERE], edges: [{ id: 'e', from: 'a', to: 'b' }] },
    );
    expect(plan.hidden.size).toBe(1);
    expect(plan.edges).toEqual([]);
  });

  it('lets a link that was written before its note wait for it', () => {
    const born = plan.notes.find((n) => n.id === 'there');
    expect(born?.burst).toBe(plan.bursts.length - 1);
    expect(plan.edges.find((e) => e.id === 'early')?.start).toBeGreaterThanOrEqual(
      born?.start ?? Infinity,
    );
    expect(plan.bursts[3]?.changes.map((c) => c.id)).toEqual(['early']);
  });
});

describe('the input', () => {
  const graph = { notes: [HERE], edges: [] };

  it('plays a repeated change once', () => {
    const change: RecapChange = {
      kind: 'observation',
      id: 'o',
      at: '2026-12-25T01:00:00Z',
      place: HERE,
    };
    const plan = planRecap([change, { ...change }, { ...change, kind: 'note' }], graph);
    expect(plan.repeated).toBe(1);
    expect(plan.changes.map((c) => c.kind)).toEqual(['observation', 'note']);
  });

  it('draws a note once, where the graph has it', () => {
    const moved: RecapChange = {
      kind: 'observation',
      id: 'o',
      at: '2026-12-25T01:00:00Z',
      place: { ...HERE, x: 999 },
    };
    expect(planRecap([moved], graph).notes).toMatchObject([{ id: 'a', x: 0, added: false }]);
  });

  it('reads exact instants only, and keeps the caller’s order around the others', () => {
    expect(instant('2026-12-25T01:00:00+02:00')).toBe(Date.UTC(2026, 11, 24, 23));
    for (const text of ['2026-12-25', '2026-12', '2026-12-25T01:00', 'soon', '2026-13-40T01:00Z']) {
      expect([text, instant(text)]).toEqual([text, null]);
    }
    const plan = planRecap([
      noteAt('day', '2026-12-25'),
      noteAt('two', '2026-12-25T02:00:00Z'),
      noteAt('one', '2026-12-25T01:00:00Z'),
      noteAt('five', '2026-12-25T05:00:00Z'),
    ]);
    expect(plan.bursts.map((b) => b.changes.map((c) => c.id))).toEqual([
      ['day', 'two', 'one'],
      ['five'],
    ]);
    expect(plan.bursts[0]?.first).toBe(Date.UTC(2026, 11, 25, 1));
  });

  it('draws a link from a note to itself without failing', () => {
    const plan = planRecap(
      [{ kind: 'edge', id: 'e', at: '2026-12-25T01:00:00Z', from: HERE, to: HERE }],
      graph,
    );
    for (const ms of times(plan)) expect(painted(plan, ms).join()).not.toMatch(/NaN|Infinity/);
  });
});

describe('with motion reduced', () => {
  const plan = planOf(syntheticNight(300));

  it('shows each burst whole and nothing on its way', () => {
    for (const ms of times(plan)) {
      const frame = frameAt(plan, ms, true);
      expect(frame.rings).toEqual([]);
      expect(frame.edges.every((e) => e.drawn === 1)).toBe(true);
      expect(frame.notes.every((n) => n.grown === 1)).toBe(true);
    }
  });

  it('changes only from one burst to the next', () => {
    const pictures = new Set(times(plan).map((ms) => painted(plan, ms, true).join()));
    // Before, each burst, and after.
    expect(pictures.size).toBe(plan.bursts.length + 2);
  });

  it('steps to every burst and back', () => {
    const stops = [0];
    while ((stops.at(-1) ?? 0) < plan.duration) stops.push(nextStop(plan, stops.at(-1) ?? 0));
    expect(stops).toEqual([0, ...plan.bursts.map((b) => b.start), plan.duration]);
    expect(stops.map((ms) => burstAt(plan, ms))).toEqual([
      null,
      ...plan.bursts.map((_, i) => i),
      null,
    ]);
    const back = [plan.duration];
    while ((back.at(-1) ?? 0) > 0) back.push(previousStop(plan, back.at(-1) ?? 0));
    expect(back.reverse()).toEqual(stops);
  });
});
