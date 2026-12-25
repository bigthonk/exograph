// What the trails draw at each moment: which steps join two places, how long each lasts,
// and what is said of an end that is not drawn.

import { renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { finishedCall } from '../../live/fixture';
import { AtlasEngine } from '../engine';
import { useAtlasFiring } from '../firing';
import { NO_FILTERS, buildScene, buildWorld } from '../model';
import { quietCanvas } from '../test-helpers';
import {
  BEDS,
  FROST,
  LINKS,
  PLAN,
  READ,
  READ_LINKED,
  SEARCH,
  SEEDS,
  TOOLS,
  WRITE,
  linkedOnMap,
  projectOnMap,
} from './example/session';
import {
  MAX_STROKES,
  PULSES_PER_SECOND,
  TIMING,
  TrailPainter,
  type Mark,
  type View,
} from './painter';
import { evidenceOf, stepOf } from './testing';
import type { Project, TrailStep } from './types';

const VIEW: View = { project: projectOnMap(), linked: linkedOnMap, still: false };
const place = ({ vault, note }: { vault: string; note: string }) => ({ vault, note });

function marksAt(steps: readonly TrailStep[], now: number, view: Partial<View> = {}) {
  return new TrailPainter().frame(steps, now, { ...VIEW, ...view }).marks;
}
const shapes = (marks: readonly Mark[]) => marks.map((m) => `${m.kind} ${m.shape}`);

/** The map without one note: `why` it is not drawn. */
const without =
  (note: string, why: 'missing' | 'refused'): Project =>
  (at) =>
    at.note === note ? { state: why } : VIEW.project(at);

describe('what joins two places', () => {
  it('joins nothing for a search, a read and a write, however close in time', () => {
    const steps = [SEARCH, READ, READ_LINKED, WRITE].map((e, i) => stepOf(e, i, String(i)));
    for (const now of [100, 400, 700, 1000]) {
      expect(marksAt(steps, now).every((m) => m.shape === 'ring')).toBe(true);
    }
  });

  it('runs a line along a link the map has, from the subject', () => {
    const [stroke] = marksAt([stepOf(LINKS)], TIMING.traverse.draw);
    expect(stroke).toMatchObject({ kind: 'traverse', shape: 'stroke', head: null });
    if (stroke?.shape !== 'stroke') throw new Error('no stroke');
    // From rim to rim: beside the discs, not across them.
    expect(Math.hypot(stroke.curve.from.x - 150, stroke.curve.from.y - 90)).toBeLessThan(16);
    expect(Math.hypot(stroke.curve.to.x - 390, stroke.curve.to.y - 120)).toBeLessThan(16);
  });

  it('draws no line to a place reached without a direct link on the map', () => {
    // As a deeper walk answers: TOOLS is behind BEDS, and the event does not say so.
    const deep = finishedCall({ tool: 'links', subject: FROST, touched: [FROST, BEDS, TOOLS] });
    const marks = marksAt([stepOf(deep)], 100);
    expect(shapes(marks)).toEqual(['traverse stroke', 'traverse ring']);
    expect(marks[1]).toMatchObject({ x: 530, y: 260 });
  });

  it('runs a write’s evidence back from its note, without asking the map', () => {
    const marks = marksAt([evidenceOf([place(FROST), place(BEDS)])], 500, {
      linked: () => false,
    });
    expect(shapes(marks)).toEqual(['evidence stroke', 'evidence stroke']);
  });

  it('keeps the lines of one step to a number that can be read', () => {
    const places = Array.from({ length: 40 }, (_, i) => ({ vault: 'v', note: `${i}.md` }));
    const project: Project = (at) => ({ state: 'shown', x: at.note?.length ?? 0, y: 9, r: 4 });
    const marks = marksAt([evidenceOf(places)], 200, { project });
    expect(marks.filter((m) => m.shape === 'stroke')).toHaveLength(MAX_STROKES);
    // Each in a region of its own, so that the limit of pulses hides nothing.
    const apart = places.map((at, i) => ({ ...at, vault: `v${i}` }));
    const early = marksAt([evidenceOf(apart)], 200, { project });
    expect(shapes(early)).toEqual(Array(MAX_STROKES).fill('evidence stroke'));
  });
});

describe('timing', () => {
  it('keeps a line for seconds after it arrives, then fades it and asks for no more frames', () => {
    const painter = new TrailPainter();
    const steps = [stepOf(LINKS)];
    const at = (now: number) => painter.frame(steps, now, VIEW);
    expect(at(200).marks[0]).toMatchObject({ shape: 'stroke', opacity: 1 });
    expect(at(TIMING.traverse.draw + 3000).marks[0]).toMatchObject({ shape: 'stroke', opacity: 1 });
    expect(at(TIMING.traverse.last - 100).marks[0]?.opacity).toBeCloseTo(0.2);
    expect(at(TIMING.traverse.last)).toEqual({ marks: [], active: false });
  });

  it('shows hits in the order of their rank', () => {
    expect(marksAt([stepOf(SEARCH)], 10)).toHaveLength(1);
    expect(marksAt([stepOf(SEARCH)], 200)).toHaveLength(2);
  });

  it('does not start a hit again when one of a better rank comes onto the map', () => {
    const painter = new TrailPainter();
    const steps = [stepOf(SEARCH)];
    const alone = painter.frame(steps, 10, { ...VIEW, project: without(FROST.note, 'missing') });
    expect(alone.marks).toMatchObject([{ x: 90, y: 230 }]);
    const seeds = painter.frame(steps, 40, VIEW).marks.filter((m) => m.key.includes(SEEDS.note));
    expect(seeds).toMatchObject([{ x: 90, y: 230 }]);
  });

  it('follows the camera without starting again or pulsing again', () => {
    const painter = new TrailPainter();
    const steps = [stepOf(READ)];
    const before = painter.frame(steps, 250, VIEW).marks;
    const moved = { ...VIEW, project: projectOnMap({ x: 100, y: 20, zoom: 2 }) };
    const after = painter.frame(steps, 250, moved).marks;
    expect(before).toMatchObject([{ x: 150, y: 90 }]);
    expect(after).toMatchObject([{ x: 100, y: 140 }]);
    const sweep = (marks: Mark[]) => marks.map((m) => (m.shape === 'ring' ? m.sweep : null));
    expect(sweep(after)).toEqual(sweep(before));
    // Fifty frames of one step are still one pulse of its region.
    for (let i = 0; i < 50; i += 1) painter.frame(steps, 250 + i, moved);
    const more = [...steps, stepOf(READ_LINKED, 300, 'b'), stepOf(WRITE, 300, 'c')];
    expect(painter.frame(more, 310, moved).marks).toHaveLength(3);
  });
});

describe('an end that is not drawn', () => {
  it.each(['missing', 'refused'] as const)('leaves the same tick wherever it is: %s', (why) => {
    const marks = marksAt([stepOf(LINKS)], 100, { project: without(BEDS.note, why) });
    expect(marks).toHaveLength(1);
    expect(marks[0]).toMatchObject({ shape: 'stub', why, x: 150, y: 90 });
  });

  it('marks the place reached when the start is the end not drawn', () => {
    const marks = marksAt([stepOf(LINKS)], 100, { project: without(FROST.note, 'refused') });
    expect(shapes(marks)).toEqual(['traverse stub', 'traverse ring']);
    expect(marks[0]).toMatchObject({ why: 'refused', x: 390, y: 120 });
  });

  it('draws nothing for a hit or a read that is not on the map', () => {
    expect(marksAt([stepOf(READ)], 100, { project: without(FROST.note, 'missing') })).toEqual([]);
    expect(
      marksAt([stepOf(SEARCH)], 200, { project: without(SEEDS.note, 'refused') }),
    ).toHaveLength(1);
  });

  it('goes on the frame after the place leaves the map', () => {
    const painter = new TrailPainter();
    const steps = [stepOf(LINKS)];
    expect(shapes(painter.frame(steps, 100, VIEW).marks)).toEqual(['traverse stroke']);
    const gone = { ...VIEW, project: without(BEDS.note, 'refused') };
    expect(shapes(painter.frame(steps, 116, gone).marks)).toEqual(['traverse stub']);
  });
});

describe('reduced motion', () => {
  const still = { still: true };

  it('shows lines whole and rings as still outlines, the same at every moment', () => {
    const steps = [stepOf(LINKS, 0, 'a'), stepOf(WRITE, 0, 'b')];
    const painter = new TrailPainter();
    const view = { ...VIEW, ...still };
    const first = painter.frame(steps, 0, view).marks;
    expect(shapes(first)).toEqual(['traverse stroke', 'traverse ring', 'write ring']);
    expect(first[0]).toMatchObject({ head: null, opacity: 1 });
    expect(painter.frame(steps, 1900, view).marks).toEqual(first);
    // The outlines go after 2 seconds; the line stays as long as it does with motion.
    expect(shapes(painter.frame(steps, 2000, view).marks)).toEqual(['traverse stroke']);
    expect(painter.frame(steps, TIMING.traverse.last, view).active).toBe(false);
  });
});

describe('the pulses of a region', () => {
  afterEach(() => {
    document.documentElement.style.removeProperty('--duration-fast');
  });

  const burst = (count: number, at = 0) =>
    Array.from({ length: count }, (_, i) => stepOf(READ, at, `${at}-${i}`));

  it('are as many as the engine lets through', () => {
    quietCanvas();
    document.documentElement.style.setProperty('--duration-fast', '120ms');
    const world = buildWorld([{ id: 'org', notes: 1 }], []);
    const noop = () => undefined;
    const box = document.createElement('div');
    const engine = new AtlasEngine(document.createElement('canvas'), box, {
      scene: buildScene(world, []),
      selected: null,
      focusedVault: null,
      completeVaults: new Set(),
      neighbourhood: null,
      filters: NO_FILTERS,
      asOf: null,
      treeFocus: null,
      lineMarks: null,
      extraEdges: [],
      counts: new Map(),
      onSelectNote: noop,
      onFocusVault: noop,
      onFocusNote: noop,
      onOpenNote: noop,
      onView: noop,
    });
    const { result } = renderHook(() => useAtlasFiring());
    for (let i = 0; i < 6; i += 1) {
      result.current.fire({ kind: 'read', places: [{ vault: 'org' }] });
    }
    const painted = engine.livePulses.length;
    engine.dispose();
    expect(painted).toBe(PULSES_PER_SECOND);
    expect(marksAt(burst(6), 100)).toHaveLength(painted);
  });

  it('are counted by region, and again a second later', () => {
    const painter = new TrailPainter();
    const project: Project = () => ({ state: 'shown', x: 1, y: 1, r: 4 });
    const other = finishedCall({
      tool: 'read',
      subject: { kind: 'note', vault: 'org', note: 'a.md' },
    });
    const view = { ...VIEW, project };
    const steps = [...burst(5), stepOf(other, 0, 'other')];
    expect(painter.frame(steps, 0, view).marks).toHaveLength(4);
    const later = burst(5, 1000);
    expect(painter.frame(later, 1000, view).marks).toHaveLength(3);
  });

  it('count a ring at the end of a line for when it opens', () => {
    const painter = new TrailPainter();
    const opens = TIMING.traverse.draw;
    const steps = [stepOf(LINKS, 0, 'a'), stepOf(LINKS, 0, 'b'), stepOf(LINKS, 0, 'c')];
    painter.frame(steps, 0, VIEW);
    // Three rings open at `opens`, so a read within a second after that gets none, though
    // the links were called more than a second before it.
    const soon = [...steps, stepOf(READ, opens + 400, 'soon')];
    expect(shapes(painter.frame(soon, opens + 450, VIEW).marks)).not.toContain('read ring');
    const later = [...steps, stepOf(READ, opens + 1000, 'later')];
    expect(shapes(painter.frame(later, opens + 1050, VIEW).marks)).toContain('read ring');
  });

  it('past the limit, a line is drawn whole and nothing moves or opens', () => {
    const steps = [...burst(3), stepOf(LINKS, 0, 'links')].map((step, i) =>
      i < 3 ? step : { ...step, at: 50 },
    );
    const painter = new TrailPainter();
    painter.frame(steps.slice(0, 3), 0, VIEW);
    // The line's ring would open while those three still count.
    const [stroke, ...rest] = painter
      .frame(steps, 60, VIEW)
      .marks.filter((m) => m.kind === 'traverse');
    expect(stroke).toMatchObject({ shape: 'stroke', head: null, opacity: 1 });
    expect(rest).toEqual([]);
  });

  it('are not used up by places that come onto the map after their ring', () => {
    const painter = new TrailPainter();
    const steps = ['a', 'b', 'c'].map((id) => stepOf(LINKS, 0, id));
    painter.frame(steps, 0, { ...VIEW, project: without(BEDS.note, 'missing') });
    expect(shapes(painter.frame(steps, 2000, VIEW).marks)).toEqual(
      Array(3).fill('traverse stroke'),
    );
    const read = [...steps, stepOf(READ, 2100, 'read')];
    expect(shapes(painter.frame(read, 2200, VIEW).marks)).toContain('read ring');
  });

  it('do not start again when the same place is seen at a later frame', () => {
    const painter = new TrailPainter();
    const steps = burst(4);
    expect(painter.frame(steps, 0, VIEW).marks).toHaveLength(3);
    // The fourth was left out for good, not put off.
    expect(painter.frame(steps, 1500, VIEW).marks).toHaveLength(3);
  });
});

describe('a refusal', () => {
  it('marks the caller’s vault, never what was asked for', () => {
    const refused = finishedCall({
      tool: 'read',
      ok: false,
      subject: PLAN,
      chain: ['agent:helper', 'person:ann'],
      error: { code: 'refused' },
    });
    const project: Project = (at) =>
      at.vault === 'agent/helper' ? { state: 'shown', x: 5, y: 6, r: 20 } : VIEW.project(at);
    expect(marksAt([stepOf(refused)], 100, { project })).toMatchObject([
      { kind: 'refused', shape: 'ring', x: 5, y: 6 },
    ]);
    // With no caller to mark, nothing is, though the subject is on the map.
    delete refused.chain;
    expect(marksAt([stepOf(refused)], 100, { project })).toEqual([]);
  });
});
