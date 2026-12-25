import { describe, expect, it } from 'vitest';

import { ApiError } from '../../api/client';
import { recordingContext, withPath2D } from '../../atlas/test-helpers';
import type { GraphHistory, TimeMeaning } from '../history';
import { SyntheticServer, type SyntheticVaults } from '../history/synthetic';
import { HARBOR, HARBOR_VAULTS, REFUNDS, SHIPPING, YEAR, readerFor } from '../history/testing';
import { reflect } from '../reflections';
import { made, text } from '../reflections/testing';
import { MAX_LINKED, about, isEmpty, linkedWith, readEvidence } from './evidence';
import { overviewOf, paint } from './paint';
import { choicesFor, rangeFor, rangeProblem } from './range';
import { LAND_MS, STEP_MS, landedAt, pictureAt, stageOf, stepAt } from './stage';
import { vaultsOf } from './useHistory';
import {
  changedLinks,
  changedNotes,
  changesText,
  gapsOf,
  linkText,
  rangeNotes,
  skippedText,
  stepText,
} from './words';

const load = (time: TimeMeaning, vaults: SyntheticVaults = HARBOR_VAULTS, maxFrames = 24) =>
  readerFor(new SyntheticServer(vaults), Object.keys(vaults)).load({
    scope: { vaults: Object.keys(vaults) },
    ...YEAR,
    time,
    maxFrames,
  });

const wordsOf = (history: GraphHistory) => stageOf(history).steps.map(stepText);

/** A note that counts for one month only. */
const PASSING: SyntheticVaults = {
  'team/yard': [
    {
      path: 'plans/gate.md',
      title: 'Gate',
      lines: [
        { id: 'a', written: '2026-03-01', effective: { from: '2026-03-01', to: '2026-04-01' } },
      ],
    },
    { path: 'plans/wall.md', title: 'Wall', lines: [{ id: 'b', date: '2026-02-01' }] },
  ],
};

describe('a late correction', () => {
  it('counts from the day it applies in one reading, and from its stamp in the other', async () => {
    const effective = await load('effective');
    const known = await load('knowledge');
    const changed = (history: GraphHistory) =>
      stageOf(history).steps.flatMap(({ frame, changes }) =>
        changes?.nodes.changed.some(({ after }) => after.path === REFUNDS) ? [frame.day] : [],
      );
    expect(changed(effective)).toEqual(['2026-02-16']);
    expect(changed(known)).toEqual(['2026-03-10']);
  });

  it('names nothing before its day, in either reading', async () => {
    for (const time of ['effective', 'knowledge'] as const) {
      const { steps } = stageOf(await load(time));
      const [first] = steps;
      expect(first?.frame.day).toBe('2026-01-01');
      expect(first?.notes).toEqual([]);
      const before = steps.filter(({ frame }) => frame.day < '2026-02-02');
      expect(JSON.stringify(before.map((s) => [s.changes, s.notes]))).not.toMatch(/Harbor/);
    }
  });

  it('is marked as a replacement once it is there, and says which line stopped', async () => {
    const { steps } = stageOf(await load('knowledge'));
    const step = steps.find(({ frame }) => frame.day === '2026-03-10');
    expect(step?.changes && changedNotes(step.changes, step.frame)).toMatchObject([
      {
        node: { title: 'Harbor refunds' },
        tags: ['replacement'],
        says: '2 lines written down, 1 of them applies. Before: 1 line written down, 1 of them applies. 1 line stopped applying',
      },
    ]);
  });
});

describe('the stage', () => {
  it('lets a note come, stay and go, and draws any moment the same from anywhere', async () => {
    const stage = stageOf(await load('effective', PASSING));
    const days = stage.steps.map(({ frame }) => frame.day);
    const came = days.indexOf('2026-03-01');
    const went = days.indexOf('2026-04-01');
    const gate = (ms: number, still = false) =>
      pictureAt(stage, ms, still).frame.notes.find(({ id }) => id.includes('gate'));
    expect(gate(came * STEP_MS)).toBeUndefined();
    const [little, more] = [LAND_MS / 9, LAND_MS / 3].map((ms) => gate(came * STEP_MS + ms)?.grown);
    expect(little).toBeGreaterThan(0);
    expect(more).toBeGreaterThan(little ?? 1);
    expect(more).toBeLessThan(1);
    expect(gate(landedAt(came))?.grown).toBe(1);
    expect(gate(went * STEP_MS)?.grown).toBe(1);
    expect(gate(went * STEP_MS + LAND_MS / 3)?.grown).toBeCloseTo(1 - (more ?? 0));
    expect(gate(landedAt(went))).toBeUndefined();
    // Without motion a day is whole from its first moment.
    expect(gate(came * STEP_MS, true)?.grown).toBe(1);
    expect(gate(went * STEP_MS, true)).toBeUndefined();
    expect(pictureAt(stage, came * STEP_MS + 10, true).frame.rings).toEqual([]);
    expect(pictureAt(stage, 700, false)).toEqual(pictureAt(stage, 700, false));
  });

  it('starts and ends inside its days', async () => {
    const stage = stageOf(await load('effective'));
    const last = stage.steps.length - 1;
    expect(stepAt(stage, -5)).toBe(0);
    expect(stepAt(stage, stage.duration)).toBe(last);
    expect(stepAt(stage, stage.duration * 9)).toBe(last);
    expect(landedAt(last)).toBe(stage.duration);
    expect(stage.steps.map((_, i) => stepAt(stage, landedAt(i)))).toEqual(
      stage.steps.map((_, i) => i),
    );
  });

  it('is empty for a history without a note, and takes no time for one day', () => {
    const none = stageOf({
      frames: [],
      places: new Map(),
      time: 'effective',
      changes: { days: 0, known: true },
    } as unknown as GraphHistory);
    expect(none.duration).toBe(0);
    expect(pictureAt(none, 0, false).frame.notes).toEqual([]);
  });
});

describe('the painter', () => {
  it('dashes the links that have no date, and only those', async () => {
    withPath2D();
    const history = await load('effective');
    const stage = stageOf(history);
    const { ctx, calls } = recordingContext();
    const viewport = { width: 400, height: 300 };
    const picture = pictureAt(stage, stage.duration, false);
    expect(picture.undated.length).toBeGreaterThan(0);
    const camera = overviewOf(stage.bounds, viewport);
    paint(ctx, picture, camera, viewport, 1, { ink: '#000', paper: '#fff' });
    const dashes = calls.filter(({ name }) => name === 'setLineDash').map(({ args }) => args[0]);
    expect(dashes.at(-2)).toEqual([2, 5]);
    expect(dashes.at(-1)).toEqual([]);
    const from = calls.findLastIndex(({ name }) => name === 'beginPath');
    const drawn = calls.slice(from).filter(({ name }) => name === 'lineTo');
    expect(drawn).toHaveLength(picture.undated.length);
  });

  it('has everything in view, and a single note in the middle', () => {
    const viewport = { width: 480, height: 280 };
    const camera = overviewOf({ minX: 0, minY: -50, maxX: 800, maxY: 50 }, viewport);
    expect(camera).toEqual({ x: 400, y: 0, zoom: 0.5 });
    const one = { minX: 7, minY: 9, maxX: 7, maxY: 9 };
    expect(overviewOf(one, viewport)).toEqual({ x: 7, y: 9, zoom: 1 });
  });
});

describe('the words', () => {
  it('tell every day, with what came and what stopped', async () => {
    expect(wordsOf(await load('effective', PASSING))).toEqual(
      [
        '2026-01-01: 0 notes. ',
        '2026-02-01: 1 note. 1 note came.',
        '2026-03-01: 2 notes. 1 note came.',
        '2026-04-01: 1 note. 1 note has no line that counts any more.',
        '2026-12-31: 1 note. No change.',
      ].map((line) => line.trim()),
    );
  });

  it('say how many days were left out', async () => {
    const history = await load('effective', HARBOR_VAULTS, 3);
    expect(history.frames.some((frame) => frame.skipped > 0)).toBe(true);
    expect(rangeNotes(history)[0]).toMatch(/possible days of change are left out/);
    const last = history.frames.at(-1);
    expect(last && skippedText(last, 'effective')).toMatch(/^\d+ possible days? of change before/);
  });

  it('say which vault is not shown, and why', async () => {
    const server = new SyntheticServer({ ...HARBOR_VAULTS, ...PASSING });
    const reader = readerFor(server, [HARBOR, 'team/yard']);
    server.closed.add('team/yard');
    const { frames } = await reader.load({
      scope: { vaults: [HARBOR, 'team/yard'] },
      ...YEAR,
      time: 'effective',
    });
    for (const frame of frames) {
      expect(gapsOf(frame, 0)).toContain(
        'team/yard is not shown: you cannot read it, or no longer can.',
      );
      expect(JSON.stringify(frame)).not.toMatch(/Gate|Wall/);
    }
  });

  it('do not take silence for no change', async () => {
    // Stamps of days still to come: nothing is known of either.
    const reader = readerFor(new SyntheticServer(HARBOR_VAULTS), [HARBOR], '2026-06-01');
    const history = await reader.load({
      scope: { vaults: [HARBOR] },
      from: '2027-01-01',
      to: '2027-02-01',
      time: 'knowledge',
    });
    expect(wordsOf(history)).toEqual([
      '2027-01-01: Not known.',
      '2027-02-01: Not known. What changed is not known.',
    ]);
    const [step] = stageOf(await load('effective')).steps.filter(({ changes }) => changes);
    const none = { entered: [], ended: [], removed: [], unknown: [], changed: [] };
    const nothing = { before: '', after: '', ...step?.changes, nodes: none, edges: none };
    expect(changesText(nothing, 'whole')).toBe('No change');
    expect(changesText(nothing, 'part')).toBe('No change that is known');
  });

  it('list a note and a link of the day whose past is not known', async () => {
    const server = new SyntheticServer(HARBOR_VAULTS);
    server.onCall = (call) => {
      if (call.route === 'graph' && call.query.as_of === '2026-02-20') {
        throw new ApiError(500, 'internal', 'no');
      }
    };
    const history = await readerFor(server, [HARBOR]).load({
      scope: { vaults: [HARBOR] },
      from: '2026-02-20',
      to: '2026-06-01',
      time: 'effective',
      maxFrames: 2,
    });
    const step = stageOf(history).steps.at(-1);
    if (!step?.changes) throw new Error('no step');
    expect(history.frames[0]?.state).toBe('missing');
    const notes = changedNotes(step.changes, step.frame);
    expect(notes.map(({ node }) => node.title).sort()).toEqual([
      'Harbor refunds',
      'Harbor shipping',
    ]);
    for (const { says } of notes) expect(says).toMatch(/Whether it was there before is not known$/);
    const links = changedLinks(step.changes, step.frame);
    expect(links).toHaveLength(step.frame.edges.length);
    expect(links[0]?.says).toBe('not known whether it was there before');
  });

  it('leave open what a replacement without a day leaves open', async () => {
    const vaults: SyntheticVaults = {
      [HARBOR]: [
        {
          path: 'a.md',
          title: 'Quay',
          lines: [
            { id: 'one', written: '2026-02-01', date: '2026-02-01' },
            { id: 'two', supersedes: 'a.md#one', date: '2026-03-01' },
            { id: 'three', written: '2026-04-01', date: '2026-04-01' },
          ],
        },
      ],
    };
    const { frames } = await load('knowledge', vaults);
    const node = frames.at(-1)?.nodes[0];
    expect(node).toMatchObject({ lines: 2, applies: 1, unclear: 1 });
    const { steps } = stageOf(await load('knowledge', vaults));
    const said = steps.flatMap(({ frame, changes }) =>
      changes ? changedNotes(changes, frame).map(({ says }) => says) : [],
    );
    expect(said.join(' ')).toMatch(/of them applies, not known of 1/);
    // One that applied and is in doubt now did not surely stop.
    const [step] = steps.filter(({ changes }) => changes?.nodes.changed.length);
    const [change] = step?.changes?.nodes.changed ?? [];
    if (!step?.changes || !change) throw new Error('no change');
    const before = { ...change.before, applies: 1, unclear: 0, applyingIds: ['one'] };
    const nodes = { ...step.changes.nodes, changed: [{ ...change, before }] };
    const [listed] = changedNotes({ ...step.changes, nodes }, step.frame);
    expect(listed?.says).not.toMatch(/stopped applying/);
  });

  it('name a link by the titles known by then, else by its path', async () => {
    const { frames } = await load('knowledge');
    const edge = frames.at(-1)?.edges.find(({ name }) => name === 'contradicts');
    if (!edge) throw new Error('no link');
    expect(linkText(edge, new Map())).toBe(`Link: ${SHIPPING} → ${REFUNDS} (contradicts)`);
    const titles = new Map(frames.at(-1)?.nodes.map((n) => [n.id, n.title]));
    expect(linkText(edge, titles)).toBe('Link: Harbor shipping → Harbor refunds (contradicts)');
  });
});

describe('the range', () => {
  it('runs from the day in view, else the first of the map, to today', () => {
    const ticks = ['2026-02-02', '2026-03-01'];
    expect(rangeFor(ticks, null, '2026-06-01')).toEqual({ from: '2026-02-02', to: '2026-06-01' });
    expect(rangeFor(ticks, '2026-03-01', '2026-06-01').from).toBe('2026-03-01');
    // A day still to come begins no range that ends today.
    expect(rangeFor(ticks, '2027-01-01', '2026-06-01').from).toBe('2026-02-02');
    expect(rangeFor([], null, '2026-06-01')).toEqual({ from: '2026-06-01', to: '2026-06-01' });
  });

  it('begins today when today is the day in view', () => {
    expect(rangeFor(['2026-02-02'], '2026-06-01', '2026-06-01').from).toBe('2026-06-01');
  });

  it('has two real days in order', () => {
    expect(rangeProblem('', '2026-06-01')).toMatch(/Choose/);
    expect(rangeProblem('2026-06-02', '2026-06-01')).toMatch(/after/);
    expect(rangeProblem('2026-06-01', '2026-06-01')).toBeNull();
  });

  it('never offers a vault that the viewer cannot read', () => {
    const offered = choicesFor(['a', 'b'], { vault: 'secret', folder: 'plans' });
    expect(JSON.stringify(offered)).not.toContain('secret');
    expect(offered[0]?.scope.vaults).toEqual(['a', 'b']);
    const [first, second] = choicesFor(['a', 'b'], { vault: 'b', folder: 'plans' });
    expect(first?.scope).toEqual({ vaults: ['b'] });
    expect(second?.scope).toEqual({ vaults: ['b'], folder: 'plans' });
    expect(choicesFor([], { vault: null, folder: null })).toEqual([]);
  });
});

it('finds each vault that a history tells of, at the far end of a link too', async () => {
  const vaults: SyntheticVaults = {
    [HARBOR]: [
      {
        path: 'a.md',
        lines: [
          {
            id: 'a',
            date: '2026-02-01',
            links: [{ name: 'uses', vault: 'team/yard', note: 'b.md' }],
          },
        ],
      },
    ],
    'team/yard': [{ path: 'b.md', lines: [{ id: 'b', date: '2026-02-01' }] }],
  };
  const history = await readerFor(new SyntheticServer(vaults), Object.keys(vaults)).load({
    scope: { vaults: [HARBOR] },
    ...YEAR,
    time: 'effective',
  });
  expect([...vaultsOf(history)].sort()).toEqual([HARBOR, 'team/yard']);
});

describe('the evidence', () => {
  const A = 'aaaaaaaaaaaa';
  const B = 'bbbbbbbbbbbb';
  const notes = made({
    'plan.md': [{ id: A, text: `[decision] ${text('We paint it red', '2026-03-02')}` }],
    'later.md': [
      { id: B, text: `[supersedes] ${text(`[[plan#^${A}]] We paint it blue`, '2026-04-02')}` },
    ],
    'aside.md': [{ id: 'cccccccccccc', text: `[fact] ${text('It rained', '2026-04-03')}` }],
  });
  const note = { vault: 'team/yard', path: 'plan.md', title: 'plan' };
  function api(fail: Record<string, Error> = {}) {
    const asked: string[] = [];
    return {
      asked,
      call: ((_tool: string, { note: name }: { note: string }) => {
        asked.push(name);
        const read = notes.find((r) => 'note' in r.loc && r.loc.note === name);
        const error = fail[name] ?? (read ? undefined : new ApiError(404, 'not_found', 'none'));
        return error ? Promise.reject(error) : Promise.resolve(read);
      }) as never,
    };
  }
  const signal = new AbortController().signal;

  it('reads the replacement in another note first, and shows the pair', async () => {
    const client = api();
    const found = await readEvidence(client, note, ['aside.md'], signal);
    expect(client.asked).toEqual(['plan.md', 'later.md', 'aside.md']);
    const all = reflect({ reads: found.reads, today: '2026-10-20' });
    const cards = about(all, 'team/yard', found.path);
    expect(cards.changes).toHaveLength(1);
    expect(isEmpty(cards)).toBe(false);
    expect(isEmpty(about(all, 'team/yard', 'aside.md'))).toBe(true);
    // The same path in another vault is another note.
    expect(isEmpty(about(all, 'team/other', 'plan.md'))).toBe(true);
  });

  it('counts a linked note that closed, and reads no more than its limit', async () => {
    const many = Array.from({ length: 12 }, (_, i) => `n${String(i)}.md`);
    const client = api();
    const found = await readEvidence(client, note, many, signal);
    expect(client.asked).toHaveLength(1 + MAX_LINKED);
    // later.md is one of the eight.
    expect(found).toMatchObject({ skipped: 5, failed: MAX_LINKED - 1 });
  });

  it('fails when the note itself is closed, or the viewer is signed out on the way', async () => {
    const closed = new ApiError(404, 'not_found', 'none');
    await expect(readEvidence(api({ 'plan.md': closed }), note, [], signal)).rejects.toBe(closed);
    const out = new ApiError(401, 'refused', 'signed out');
    await expect(readEvidence(api({ 'later.md': out }), note, [], signal)).rejects.toBe(out);
  });

  it('finds the notes linked with one, in its vault, and no source', async () => {
    const history = await load('effective');
    const refunds = { vault: HARBOR, path: REFUNDS, title: '' };
    expect(linkedWith(history, refunds)).toEqual([SHIPPING]);
    expect(linkedWith(history, { ...refunds, vault: 'team/other' })).toEqual([]);
  });
});
