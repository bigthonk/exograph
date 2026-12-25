import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { recordingContext, RecordingPath, withPath2D } from '../test-helpers';
import { AMPLITUDE, FADE_IN_MS, makeBreath, paintBreath, PERIOD_MS, PHASES, veil } from './breath';
import { FRAME_MS } from './layer';

const marks = Array.from({ length: 200 }, (_, i) => ({
  key: `org\u0000note-${String(i)}.md`,
  x: i * 10,
  y: i * 7,
  r: 5,
}));
const view = {
  camera: { x: 40, y: 30, zoom: 0.75 },
  viewport: { width: 800, height: 600 },
  dpr: 2,
  ground: '#fff',
};

beforeEach(() => {
  withPath2D();
});
afterEach(() => {
  vi.unstubAllGlobals();
});

function painted(elapsed: number) {
  const recorded = recordingContext();
  Object.assign(recorded.ctx, { canvas: { width: 1600, height: 1200 } });
  paintBreath(recorded.ctx, makeBreath(marks, view), elapsed);
  return recorded.calls.map(({ name, args, alpha }) => ({
    name,
    alpha,
    args: args.map((a) => (a instanceof RecordingPath ? a.ops : a)),
  }));
}

describe('a breath', () => {
  it('is the same picture for the same moment, and never moves a mark', () => {
    expect(painted(4321)).toEqual(painted(4321));
    const still = (elapsed: number) => painted(elapsed).map(({ name, args }) => ({ name, args }));
    expect(still(4321)).toEqual(still(98_765));
    const arcs = painted(4321)
      .flatMap((c) => c.args)
      .flatMap((a) => (Array.isArray(a) ? (a as RecordingPath['ops']) : []))
      .filter((o) => o.op === 'arc')
      .map((o) => o.args.slice(0, 3).join());
    expect(arcs.sort()).toEqual(marks.map((m) => [m.x, m.y, m.r].join()).sort());
  });

  it('is drawn with the transform of the map, in the colour of the ground', () => {
    // As drawFrame: dpr * zoom, and the camera's point at the middle of the viewport.
    expect(painted(1).find((c) => c.name === 'setTransform' && c.args[0] !== 1)?.args).toEqual([
      1.5, 0, 0, 1.5, 740, 555,
    ]);
  });

  it('begins from the still map and stays faint', () => {
    for (let phase = 0; phase < PHASES; phase++) {
      expect(veil(phase, 0)).toBe(0);
      for (let t = 0; t < FADE_IN_MS + PERIOD_MS; t += FRAME_MS) {
        expect(veil(phase, t)).toBeGreaterThanOrEqual(0);
        expect(veil(phase, t)).toBeLessThanOrEqual(AMPLITUDE);
        // #222 to white is 221 levels: larger steps could be seen as a flicker.
        expect(Math.abs(veil(phase, t + FRAME_MS) - veil(phase, t)) * 221).toBeLessThan(3);
      }
    }
  });

  it('repeats exactly, however long it has run', () => {
    const year = Math.round((365 * 86_400_000) / PERIOD_MS) * PERIOD_MS;
    for (let phase = 0; phase < PHASES; phase++) {
      expect(veil(phase, year + 5000)).toBeCloseTo(veil(phase, PERIOD_MS + 5000), 6);
    }
  });

  it('never lightens or darkens the whole map at once', () => {
    const mean = (t: number) =>
      Array.from({ length: PHASES }, (_, p) => veil(p, t)).reduce((a, b) => a + b) / PHASES;
    for (let t = FADE_IN_MS; t < FADE_IN_MS + PERIOD_MS; t += 100)
      expect(mean(t)).toBeCloseTo(AMPLITUDE / 2, 6);
  });
});
