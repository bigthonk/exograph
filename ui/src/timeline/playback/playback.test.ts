import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import type { LinksResult } from '../../api/generated';
import { recordingContext, withPath2D } from '../../atlas/test-helpers';
import type { GraphHistory, TimeMeaning } from '../history';
import { SyntheticServer, type SyntheticVaults } from '../history/synthetic';
import { HARBOR, HARBOR_VAULTS, REFUNDS, SHIPPING, YEAR, readerFor } from '../history/testing';
import { reflect } from '../reflections';
import { made, text } from '../reflections/testing';
import {
  MAX_LINKED,
  about,
  availabilitySummary,
  evidenceAvailability,
  isEmpty,
  itemRecordingText,
  readEvidence,
} from './evidence';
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
  totalsText,
} from './words';

const load = (time: TimeMeaning, vaults: SyntheticVaults = HARBOR_VAULTS, maxFrames = 24) =>
  readerFor(new SyntheticServer(vaults), Object.keys(vaults)).load({
    scope: { vaults: Object.keys(vaults) },
    ...YEAR,
    time,
    maxFrames,
  });

const wordsOf = (history: GraphHistory) => stageOf(history).steps.map((step) => stepText(step));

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

  it('draws no link without a date before both of its notes', async () => {
    const stage = stageOf(await load('effective'));
    const at = stage.steps.findIndex(({ undated }) => undated.length > 0);
    expect(stage.steps[at]?.undated.every(({ comes }) => comes)).toBe(true);
    expect(pictureAt(stage, at * STEP_MS, false).undated).toEqual([]);
    expect(pictureAt(stage, landedAt(at), false).undated).toHaveLength(
      stage.steps[at]?.undated.length ?? 0,
    );
    // On the next day both are there from the start.
    expect(pictureAt(stage, (at + 1) * STEP_MS, false).undated.length).toBeGreaterThan(0);
  });

  it('tells two notes of one title apart, from the day of the second', async () => {
    const vaults: SyntheticVaults = {
      [HARBOR]: [{ path: 'plan.md', title: 'Plan', lines: [{ id: 'a', date: '2026-02-01' }] }],
      'team/yard': [{ path: 'plan.md', title: 'Plan', lines: [{ id: 'b', date: '2026-03-01' }] }],
    };
    const { steps } = stageOf(await load('effective', vaults));
    const called = (day: string) => [
      ...(steps.find(({ frame }) => frame.day === day)?.names.values() ?? []),
    ];
    expect(called('2026-02-01')).toEqual(['Plan']);
    expect(called('2026-03-01').sort()).toEqual([
      'Plan (team/harbor, plan.md)',
      'Plan (team/yard, plan.md)',
    ]);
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
        '2026-12-31: 1 note. No change in the counts.',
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
    expect(changesText(nothing, 'counts')).toBe('No change in the counts');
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

  it('name the vault of a note outside the scope', async () => {
    const line = (vault: string) => ({ name: 'uses', vault, note: 'plan.md' });
    const vaults: SyntheticVaults = {
      [HARBOR]: [
        {
          path: 'a.md',
          title: 'Quay',
          lines: [
            { id: 'a', written: '2026-02-01', links: [line('team/dock'), line('team/yard')] },
          ],
        },
      ],
      'team/dock': [{ path: 'plan.md', lines: [{ id: 'd', date: '2026-02-01' }] }],
      'team/yard': [{ path: 'plan.md', lines: [{ id: 'y', date: '2026-02-01' }] }],
    };
    const history = await readerFor(new SyntheticServer(vaults), Object.keys(vaults)).load({
      scope: { vaults: [HARBOR] },
      ...YEAR,
      time: 'knowledge',
    });
    const step = stageOf(history).steps.at(-1);
    const edges = [...(step?.frame.edges ?? []), ...(step?.frame.undatedEdges ?? [])];
    expect(edges.map((edge) => linkText(edge, step?.names ?? new Map())).sort()).toEqual([
      'Link: Quay → plan.md (team/dock) (uses)',
      'Link: Quay → plan.md (team/yard) (uses)',
    ]);
  });

  it('call a day known in part what it is, and not empty', async () => {
    const server = new SyntheticServer({ ...HARBOR_VAULTS, 'team/yard': [] });
    const reader = readerFor(server, [HARBOR, 'team/yard']);
    server.closed.add(HARBOR);
    const { frames } = await reader.load({
      scope: { vaults: [HARBOR, 'team/yard'] },
      ...YEAR,
      time: 'effective',
    });
    expect(frames[0]).toMatchObject({ state: 'part', nodes: [] });
    expect(frames[0] && totalsText(frames[0])).toBe('0 notes (known in part)');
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
  const loc = (note: string, vault = 'team/yard') => ({ vault, note, checksum: '' });
  /** Links from each of `inward` to the note, and from the note to each of `outward`. */
  const linked = (inward: string[], outward: string[] = [], more = false): LinksResult => ({
    more,
    edges: [
      ...inward.map((n) => ({ from: loc(n), to: loc('plan.md') })),
      ...outward.map((n) => ({ from: loc('plan.md'), to: loc(n) })),
    ].map((ends) => ({ kind: 'relation', depth: 1, ...ends })),
  });
  function api(links: LinksResult | Error = linked([]), fail: Record<string, Error> = {}) {
    const asked: string[] = [];
    return {
      asked,
      call: ((tool: string, { note: name }: { note: string }) => {
        if (tool === 'links') {
          return links instanceof Error ? Promise.reject(links) : Promise.resolve(links);
        }
        asked.push(name);
        const read = notes.find((r) => 'note' in r.loc && r.loc.note === name);
        const error = fail[name] ?? (read ? undefined : new ApiError(404, 'not_found', 'none'));
        return error ? Promise.reject(error) : Promise.resolve(read);
      }) as never,
    };
  }
  const { signal } = new AbortController();
  const quiet = () => undefined;

  it('reads the replacement in another note first, and shows the pair', async () => {
    const client = api(linked(['aside.md'], ['later.md', 'sources/log.md']));
    const refused = vi.fn();
    const found = await readEvidence(client, note, signal, refused);
    expect(client.asked).toEqual(['plan.md', 'later.md', 'aside.md']);
    expect(refused).not.toHaveBeenCalled();
    expect(found).toMatchObject({ skipped: 0, failed: 0, unsure: false });
    const all = reflect({ reads: found.reads, today: '2026-10-20' });
    const cards = about(all, 'team/yard', found.path);
    expect(cards.changes).toHaveLength(1);
    expect(isEmpty(cards)).toBe(false);
    expect(isEmpty(about(all, 'team/yard', 'aside.md'))).toBe(true);
    // The same path in another vault is another note.
    expect(isEmpty(about(all, 'team/other', 'plan.md'))).toBe(true);
  });

  it('finds the replacement also when the note is titled as its path', async () => {
    const titled = notes.map((r) =>
      'note' in r.loc && r.loc.note === 'plan.md'
        ? { ...r, text: r.text.replace('# plan', '# later.md') }
        : r,
    );
    const client = {
      call: ((tool: string, { note: name }: { note: string }) =>
        Promise.resolve(
          tool === 'links'
            ? linked([])
            : titled.find((r) => 'note' in r.loc && r.loc.note === name),
        )) as never,
    };
    const found = await readEvidence(client, note, signal, quiet);
    expect(reflect({ reads: found.reads, today: '2026-10-20' }).changes).toHaveLength(1);
  });

  it('finds the outcome that points at a prediction', async () => {
    const all = made({
      'plan.md': [{ id: A, text: `[prediction] ${text('We sell ten', '2026-03-02')}` }],
      'result.md': [
        {
          id: B,
          text: `[outcome] ${text(`fulfilled: ten sold, for [[plan#^${A}]]`, '2026-04-02')}`,
        },
      ],
    });
    const client = {
      call: ((tool: string, { note: name }: { note: string }) =>
        Promise.resolve(
          tool === 'links'
            ? linked(['result.md'])
            : all.find((r) => 'note' in r.loc && r.loc.note === name),
        )) as never,
    };
    const found = await readEvidence(client, note, signal, quiet);
    const paths = found.reads.map((r) => ('note' in r.loc ? r.loc.note : ''));
    expect(paths).toEqual(['plan.md', 'result.md']);
  });

  it('counts a linked note that closed, and reads no more than its limit', async () => {
    const many = Array.from({ length: 12 }, (_, i) => `n${String(i)}.md`);
    const client = api(linked(many, [], true));
    const found = await readEvidence(client, note, signal, quiet);
    expect(client.asked).toHaveLength(1 + MAX_LINKED);
    // later.md is one of the eight.
    expect(found).toMatchObject({ skipped: 5, failed: MAX_LINKED - 1, unsure: true });
  });

  it('does without the links when they cannot be had, and says so', async () => {
    const refused = vi.fn();
    const broken = new ApiError(500, 'internal', 'no');
    const found = await readEvidence(api(broken), note, signal, refused);
    expect(found).toMatchObject({ failed: 0, unsure: true });
    expect(found.reads).toHaveLength(2);
    // A server in trouble has refused nothing.
    expect(refused).not.toHaveBeenCalled();
    await readEvidence(api(new ApiError(404, 'not_found', 'none')), note, signal, refused);
    expect(refused).toHaveBeenCalledTimes(1);
  });

  it('tells of a refusal at once, though the rest is still on its way', async () => {
    const refused = vi.fn();
    const base = api(linked(['slow.md']), { 'later.md': new ApiError(404, 'not_found', 'none') });
    const client = {
      call: ((tool: string, args: { note: string }) =>
        args.note === 'slow.md'
          ? new Promise(() => undefined)
          : (base.call as (t: string, a: unknown) => unknown)(tool, args)) as never,
    };
    void readEvidence(client, note, signal, refused);
    await vi.waitFor(() => {
      expect(refused).toHaveBeenCalledTimes(1);
    });
  });

  it('hears a refusal after the reader has left, and not its own calling off', async () => {
    const refused = vi.fn();
    const gone = new AbortController();
    const late: Array<(error: unknown) => void> = [];
    const base = api(linked(['one.md', 'two.md']));
    const client = {
      call: ((tool: string, args: { note: string }) =>
        ['one.md', 'two.md'].includes(args.note)
          ? new Promise((_, reject) => late.push(reject))
          : (base.call as (t: string, a: unknown) => unknown)(tool, args)) as never,
    };
    const reading = readEvidence(client, note, gone.signal, refused).catch(() => undefined);
    await vi.waitFor(() => {
      expect(late).toHaveLength(2);
    });
    gone.abort();
    late[0]?.(new DOMException('Aborted', 'AbortError'));
    await Promise.resolve();
    expect(refused).not.toHaveBeenCalled();
    late[1]?.(new ApiError(404, 'not_found', 'none'));
    await reading;
    await vi.waitFor(() => {
      expect(refused).toHaveBeenCalledTimes(1);
    });
  });

  it('fails when the note itself is closed, or the viewer is signed out on the way', async () => {
    const closed = new ApiError(404, 'not_found', 'none');
    const none = api(linked([]), { 'plan.md': closed });
    await expect(readEvidence(none, note, signal, quiet)).rejects.toBe(closed);
    const out = new ApiError(401, 'refused', 'signed out');
    const gone = api(linked([]), { 'later.md': out });
    await expect(readEvidence(gone, note, signal, quiet)).rejects.toBe(out);
    await expect(readEvidence(api(out), note, signal, quiet)).rejects.toBe(out);
  });

  it('marks a backdated correction as recorded after the selected day, and already recorded past its stamp', () => {
    const harbor = made({
      'refunds.md': [
        { id: A, text: `[decision] ${text('Limit is 50 euros', '2026-02-02')}` },
        {
          id: B,
          text: `[supersedes] @effective[2026-02-16,) ${text(`[[refunds#^${A}]] Limit is 80 euros`, '2026-02-13', '#stated', '2026-03-10')}`,
        },
      ],
    });
    const evidence = { reads: harbor, path: 'refunds.md', skipped: 0, failed: 0, unsure: false };
    const cards = about(reflect({ reads: harbor, today: '2026-06-01' }), 'team/yard', 'refunds.md');

    const before = evidenceAvailability(evidence, cards, 'team/yard', '2026-02-16');
    expect(before.incomplete).toBe(false);
    expect(before.after.map((item) => item.loc.line_id)).toEqual([B]);
    expect(before.by.map((item) => item.loc.line_id)).toEqual([A]);
    expect(before.unknown).toEqual([]);
    const [late] = before.after;
    if (!late) throw new Error('expected late item');
    expect(late).toMatchObject({
      roles: ['Replacement'],
      daysAfter: 22,
      backdatedOnDay: true,
    });
    expect(itemRecordingText(late, '2026-02-16')).toBe(
      'Stamped 2026-03-10 (22 days after 2026-02-16). Applies on 2026-02-16 by effective dates (backdated).',
    );
    expect(availabilitySummary(before)).toBe(
      '1 item stamped after 2026-02-16; 1 item stamped on or before 2026-02-16.',
    );

    const onDay = evidenceAvailability(evidence, cards, 'team/yard', '2026-03-10');
    expect(onDay.after).toEqual([]);
    expect(onDay.unknown).toEqual([]);
    expect(onDay.by.map((item) => item.loc.line_id)).toEqual([A, B]);
    expect(availabilitySummary(onDay)).toBe(
      'All 2 read items carry stamps on or before 2026-03-10; none is stamped after 2026-03-10.',
    );
  });

  it('never infers recording time from effective or observation dates, and labels coarse stamps unknown when spanning the day', () => {
    const unstamped = made({
      'policy.md': [
        {
          id: A,
          text: '[decision] @effective[2026-01-05,2026-02-01) Early effective rule #stated src:[[Log]] @m1 (2026-01-05)',
        },
        {
          id: B,
          text: `[fact] ${text('Month stamped note', '2026-02-04', '#stated', '2026-02')}`,
        },
        {
          id: 'cccccccccccc',
          text: `[fact] ${text('Day stamped note', '2026-02-01', '#stated', '2026-02-01')}`,
        },
      ],
    });
    const evidence = { reads: unstamped, path: 'policy.md', skipped: 0, failed: 0, unsure: false };
    const cards = about(
      reflect({ reads: unstamped, today: '2026-06-01' }),
      'team/yard',
      'policy.md',
    );

    const midFeb = evidenceAvailability(evidence, cards, 'team/yard', '2026-02-16');
    expect(midFeb.after).toEqual([]);
    expect(midFeb.by.map((item) => item.loc.line_id)).toEqual(['cccccccccccc']);
    expect(midFeb.unknown.map((item) => [item.loc.line_id, item.status])).toEqual([
      [A, 'unknown'],
      [B, 'unclear'],
    ]);
    const [missingStamp, coarseStamp] = midFeb.unknown;
    if (!missingStamp || !coarseStamp) throw new Error('expected unknown items');
    expect(itemRecordingText(missingStamp, '2026-02-16')).toMatch(
      /No stamp on this line.*Effective and observation dates do not establish recording time/,
    );
    expect(itemRecordingText(coarseStamp, '2026-02-16')).toMatch(/Stamp 2026-02 spans 2026-02-16/);
    expect(availabilitySummary(midFeb)).toBe(
      'No read item is stamped after 2026-02-16, but recording time is unknown for 2 items, so whether they became available after 2026-02-16 is not known.',
    );

    // Moving to March places the February month stamp on or before 2026-03-01, while the
    // unstamped line stays unknown despite its January effective range.
    const march = evidenceAvailability(evidence, cards, 'team/yard', '2026-03-01');
    expect(march.by.map((item) => item.loc.line_id)).toEqual(['cccccccccccc', B]);
    expect(march.unknown.map((item) => item.loc.line_id)).toEqual([A]);

    // Moving to January places the February month stamp strictly after 2026-01-31.
    const jan = evidenceAvailability(evidence, cards, 'team/yard', '2026-01-31');
    expect(jan.after.map((item) => item.loc.line_id)).toEqual(['cccccccccccc', B]);
    expect(jan.unknown.map((item) => item.loc.line_id)).toEqual([A]);

    // Inclusive final-day boundaries for a non-leap month, leap-year February, and a year stamp.
    expect(
      evidenceAvailability(evidence, cards, 'team/yard', '2026-02-27').unknown.map(
        (item) => item.loc.line_id,
      ),
    ).toEqual([A, B]);
    expect(
      evidenceAvailability(evidence, cards, 'team/yard', '2026-02-28').by.map(
        (item) => item.loc.line_id,
      ),
    ).toEqual(['cccccccccccc', B]);

    const coarseBoundaries = made({
      'coarse.md': [
        { id: A, text: `[fact] ${text('Leap month', '2024-02-10', '#stated', '2024-02')}` },
        { id: B, text: `[fact] ${text('Whole year', '2026-06-10', '#stated', '2026')}` },
      ],
    });
    const coarseEv = {
      reads: coarseBoundaries,
      path: 'coarse.md',
      skipped: 0,
      failed: 0,
      unsure: false,
    };
    const coarseCards = about(
      reflect({ reads: coarseBoundaries, today: '2026-12-31' }),
      'team/yard',
      'coarse.md',
    );
    expect(
      evidenceAvailability(coarseEv, coarseCards, 'team/yard', '2024-02-28').unknown.map(
        (item) => item.loc.line_id,
      ),
    ).toEqual([A]);
    expect(
      evidenceAvailability(coarseEv, coarseCards, 'team/yard', '2024-02-29').by.map(
        (item) => item.loc.line_id,
      ),
    ).toEqual([A]);
    expect(
      evidenceAvailability(coarseEv, coarseCards, 'team/yard', '2025-12-31').after.map(
        (item) => item.loc.line_id,
      ),
    ).toEqual([B]);
    expect(
      evidenceAvailability(coarseEv, coarseCards, 'team/yard', '2026-12-30').unknown.map(
        (item) => item.loc.line_id,
      ),
    ).toEqual([B]);
    expect(
      evidenceAvailability(coarseEv, coarseCards, 'team/yard', '2026-12-31').by.map(
        (item) => item.loc.line_id,
      ),
    ).toEqual([A, B]);
  });

  it('includes cross-note replacements and standalone lines of the note without pulling unrelated linked lines', async () => {
    const client = api(linked(['aside.md'], ['later.md']));
    const found = await readEvidence(client, note, signal, quiet);
    const cards = about(
      reflect({ reads: found.reads, today: '2026-10-20' }),
      'team/yard',
      found.path,
    );
    const info = evidenceAvailability(found, cards, 'team/yard', '2026-03-15');
    // plan.md#A is stamped 2026-03-02 (by); later.md#B is stamped 2026-04-02 (after);
    // aside.md#cccccccccccc is unrelated and must not appear.
    expect(info.by.map((item) => `${item.loc.note}#${item.loc.line_id ?? ''}`)).toEqual([
      `plan.md#${A}`,
    ]);
    expect(info.after.map((item) => `${item.loc.note}#${item.loc.line_id ?? ''}`)).toEqual([
      `later.md#${B}`,
    ]);
    expect(info.unknown).toEqual([]);
  });

  it('does not treat a prediction period as a backdated effective range, and handles invalid days safely', () => {
    const pred = made({
      'forecast.md': [
        {
          id: A,
          text: `[prediction] @effective[2026-03-01,2026-05-01) ${text('Forty crates arrive', '2026-03-10', '#stated', '2026-04-01')}`,
        },
      ],
    });
    const evidence = { reads: pred, path: 'forecast.md', skipped: 0, failed: 0, unsure: false };
    const cards = about(reflect({ reads: pred, today: '2026-06-01' }), 'team/yard', 'forecast.md');
    const info = evidenceAvailability(evidence, cards, 'team/yard', '2026-03-15');
    const [afterPred] = info.after;
    if (!afterPred) throw new Error('expected prediction item');
    expect(afterPred.backdatedOnDay).toBe(false);
    expect(itemRecordingText(afterPred, '2026-03-15')).not.toMatch(/backdated/);

    const badDay = evidenceAvailability(evidence, cards, 'team/yard', 'not-a-day');
    expect(badDay.validDay).toBe(false);
    expect(badDay.unknown).toHaveLength(1);
    expect(availabilitySummary(badDay)).toMatch(/not a calendar day/);
  });

  it('keeps prediction classification consistent for a cross-note prediction replacement, cut predictions, outcomes and disputes', () => {
    const C = 'cccccccccccc';
    const D = 'dddddddddddd';
    const E = 'eeeeeeeeeeee';
    const three = made({
      'a.md': [
        {
          id: A,
          text: `[prediction] @effective[2026-03-01,2026-05-01) ${text('Forty crates arrive', '2026-02-01')}`,
        },
      ],
      'b.md': [
        {
          id: B,
          text: `[supersedes] @effective[2026-03-01,2026-05-01) ${text(`[[a#^${A}]] Fifty crates arrive`, '2026-03-10', '#stated', '2026-04-01')}`,
        },
      ],
      'c.md': [
        {
          id: C,
          text: `[outcome] ${text(`fulfilled: fifty crates arrived, for [[b#^${B}]]`, '2026-05-02')}`,
        },
        {
          id: D,
          text: `[outcome] ${text(`unclear: rumor only, for [[b#^${B}]]`, '2026-04-15', '#inferred')}`,
        },
        {
          id: E,
          text: `[contradiction] ${text(`disputes [[b#^${B}]]`, '2026-04-20')}`,
        },
      ],
    });
    const all = reflect({ reads: three, today: '2026-06-01' });
    const fromA = evidenceAvailability(
      { reads: three, path: 'a.md', skipped: 0, failed: 0, unsure: false },
      about(all, 'team/yard', 'a.md'),
      'team/yard',
      '2026-03-15',
    );
    const fromB = evidenceAvailability(
      { reads: three, path: 'b.md', skipped: 0, failed: 0, unsure: false },
      about(all, 'team/yard', 'b.md'),
      'team/yard',
      '2026-03-15',
    );
    const bFromA = fromA.after.find((item) => item.loc.line_id === B);
    const bFromB = fromB.after.find((item) => item.loc.line_id === B);
    expect(bFromA).toMatchObject({ isPrediction: true, backdatedOnDay: false });
    expect(bFromB).toMatchObject({ isPrediction: true, backdatedOnDay: false });
    // Linked qualifying outcome, excluded outcome (aside), and dispute are all classified as after.
    expect(fromB.after.find((item) => item.loc.line_id === C)?.roles).toContain('Outcome');
    expect(fromB.after.find((item) => item.loc.line_id === D)?.roles).toContain(
      'Outcome not counted',
    );
    expect(fromB.after.find((item) => item.loc.line_id === E)?.roles).toContain('Dispute');

    // A cut prediction with cleared `superseded_by` restored via `read.superseded` still
    // classifies its replacement B as a prediction (never backdated).
    const [readA, readB] = three;
    if (!readA?.lines?.[0] || !readB) throw new Error('expected reads');
    const cutLine = { ...readA.lines[0], cut: true as const, superseded_by: [] };
    const cutReadA = {
      ...readA,
      lines: [cutLine],
      superseded: [
        { line: readA.lines[0].loc.lines?.[0] ?? 3, by: readA.lines[0].superseded_by ?? [] },
      ],
    };
    const cutAll = reflect({ reads: [cutReadA, readB], today: '2026-06-01' });
    const fromCutA = evidenceAvailability(
      { reads: [cutReadA, readB], path: 'a.md', skipped: 0, failed: 0, unsure: false },
      about(cutAll, 'team/yard', 'a.md'),
      'team/yard',
      '2026-03-15',
    );
    expect(fromCutA.after.find((item) => item.loc.line_id === B)).toMatchObject({
      isPrediction: true,
      backdatedOnDay: false,
    });
  });

  it('flags an unread downstream replacement across multiple hops even after card filtering', () => {
    const C = 'cccccccccccc';
    const D = 'dddddddddddd';
    const chain = made({
      'a.md': [{ id: A, text: `[decision] ${text('First limit 50', '2026-02-01')}` }],
      'b.md': [
        {
          id: B,
          text: `[supersedes] ${text(`[[a#^${A}]] Second limit 70`, '2026-02-10')}`,
        },
        {
          id: C,
          text: `[supersedes] ${text(`[[b#^${B}]] Third limit 75`, '2026-02-15')}`,
        },
      ],
      'd.md': [
        {
          id: D,
          text: `[supersedes] ${text(`[[b#^${C}]] Fourth limit 80`, '2026-03-10')}`,
        },
      ],
    });
    // Reading only a.md and b.md leaves d.md unread two hops past B (A -> B -> C -> unread D).
    const abOnly = chain.slice(0, 2);
    const cards = about(reflect({ reads: abOnly, today: '2026-06-01' }), 'team/yard', 'a.md');
    const info = evidenceAvailability(
      { reads: abOnly, path: 'a.md', skipped: 0, failed: 0, unsure: false },
      cards,
      'team/yard',
      '2026-02-20',
    );
    expect(info.hasUnread).toBe(true);
    expect(info.incomplete).toBe(true);
    expect(availabilitySummary(info)).toMatch(/some evidence was not read whole/);

    // When all downstream replacements ARE read (A -> B -> C where C is stamped later),
    // C is included in `after` rather than silently dropped by `about()`.
    const readChain = made({
      'a.md': [{ id: A, text: `[decision] ${text('First limit 50', '2026-02-01')}` }],
      'b.md': [
        {
          id: B,
          text: `[supersedes] ${text(`[[a#^${A}]] Second limit 70`, '2026-02-10')}`,
        },
        {
          id: C,
          text: `[supersedes] ${text(`[[b#^${B}]] Third limit 80`, '2026-03-10')}`,
        },
      ],
    });
    const readCards = about(
      reflect({ reads: readChain, today: '2026-06-01' }),
      'team/yard',
      'a.md',
    );
    const readInfo = evidenceAvailability(
      { reads: readChain, path: 'a.md', skipped: 0, failed: 0, unsure: false },
      readCards,
      'team/yard',
      '2026-02-20',
    );
    expect(readInfo.incomplete).toBe(false);
    expect(readInfo.after.map((item) => item.loc.line_id)).toEqual([C]);
    expect(readInfo.by.map((item) => item.loc.line_id)).toEqual([A, B]);
    expect(availabilitySummary(readInfo)).toBe(
      '1 item stamped after 2026-02-20; 2 items stamped on or before 2026-02-20.',
    );
  });

  it('preserves prediction ancestry from a prediction without line_id and across long chains without stack overflow', () => {
    const noIdPred = made({
      'forecast.md': [
        {
          id: A,
          text: `[prediction] @effective[2026-03-01,2026-05-01) ${text('Forty crates arrive', '2026-02-01')}`,
        },
        {
          id: B,
          text: `[supersedes] @effective[2026-03-01,2026-05-01) ${text(`[[forecast#^${A}]] Fifty crates arrive`, '2026-03-10', '#stated', '2026-04-01')}`,
        },
      ],
    });
    const first = noIdPred[0]?.lines?.[0];
    if (!first) throw new Error('expected prediction line');
    delete first.loc.line_id;
    const noIdInfo = evidenceAvailability(
      { reads: noIdPred, path: 'forecast.md', skipped: 0, failed: 0, unsure: false },
      about(reflect({ reads: noIdPred, today: '2026-06-01' }), 'team/yard', 'forecast.md'),
      'team/yard',
      '2026-03-15',
    );
    expect(noIdInfo.after.find((item) => item.loc.line_id === B)).toMatchObject({
      isPrediction: true,
      backdatedOnDay: false,
    });

    // Long chain of 2,500 replacements starting from a prediction completes iteratively.
    const chainLen = 2500;
    const checksum = `sha256:${'a'.repeat(64)}`;
    const idOf = (i: number) => i.toString(16).padStart(12, '0');
    const longLines = Array.from({ length: chainLen }, (_, i) => {
      const id = idOf(i);
      const nextId = i + 1 < chainLen ? idOf(i + 1) : undefined;
      return {
        loc: {
          vault: 'team/yard',
          note: 'long.md',
          checksum,
          lines: [i + 3, i + 3] as [number, number],
          line_id: id,
        },
        category: i === 0 ? 'prediction' : 'supersedes',
        provenance: 'stated' as const,
        author: {
          id: '00000000',
          kind: 'human' as const,
          actor: 'person:ada',
          chain: ['person:ada'],
          owners: {},
          identity_trust: 'local' as const,
          origin: 'record' as const,
        },
        written: i === chainLen - 1 ? '2026-04-01' : '2026-02-01',
        date: '2026-02-01',
        valid: { from: '2026-03-01', to: '2026-05-01' },
        sources: [],
        pointers: [],
        anchors: [],
        ...(nextId
          ? {
              superseded_by: [
                {
                  vault: 'team/yard',
                  note: 'long.md',
                  checksum,
                  lines: [i + 4, i + 4] as [number, number],
                  line_id: nextId,
                },
              ],
            }
          : {}),
      };
    });
    const longRead = {
      loc: { vault: 'team/yard', note: 'long.md', checksum },
      text: `# long\n\n${longLines.map((_, i) => `- [${i === 0 ? 'prediction' : 'supersedes'}] @effective[2026-03-01,2026-05-01) step ${String(i)}`).join('\n')}\n`,
      truncated: false,
      lines: longLines,
    };
    const emptyCards = {
      today: '2026-06-01',
      changes: [],
      predictions: [],
      open: [],
      withheld: [],
      unlinked: [],
      incomplete: [],
    };
    const longInfo = evidenceAvailability(
      { reads: [longRead], path: 'long.md', skipped: 0, failed: 0, unsure: false },
      emptyCards,
      'team/yard',
      '2026-03-15',
    );
    expect(longInfo.after).toHaveLength(1);
    expect(longInfo.after[0]).toMatchObject({
      loc: { line_id: idOf(chainLen - 1) },
      isPrediction: true,
      backdatedOnDay: false,
    });
  });

  it('distinguishes missing or incomplete data from a negative result', () => {
    const complete = made({
      'plan.md': [{ id: A, text: `[decision] ${text('We paint it red', '2026-03-02')}` }],
    });
    const cards = about(reflect({ reads: complete, today: '2026-06-01' }), 'team/yard', 'plan.md');

    const failedLink = evidenceAvailability(
      { reads: complete, path: 'plan.md', skipped: 0, failed: 1, unsure: false },
      cards,
      'team/yard',
      '2026-04-01',
    );
    expect(failedLink.incomplete).toBe(true);
    expect(availabilitySummary(failedLink)).toBe(
      'The 1 read item is not stamped after 2026-04-01, but some evidence was not read whole, so later-recorded items or items with unknown recording time may be missing.',
    );

    const completeSingle = evidenceAvailability(
      { reads: complete, path: 'plan.md', skipped: 0, failed: 0, unsure: false },
      cards,
      'team/yard',
      '2026-04-01',
    );
    expect(completeSingle.incomplete).toBe(false);
    expect(availabilitySummary(completeSingle)).toBe(
      'The 1 read item carries a stamp on or before 2026-04-01; none is stamped after 2026-04-01.',
    );

    const skippedLink = evidenceAvailability(
      { reads: complete, path: 'plan.md', skipped: 2, failed: 0, unsure: false },
      cards,
      'team/yard',
      '2026-04-01',
    );
    expect(skippedLink.incomplete).toBe(true);

    const truncatedMain = complete.map((read) => ({ ...read, truncated: true }));
    const truncatedCards = about(
      reflect({ reads: truncatedMain, today: '2026-06-01' }),
      'team/yard',
      'plan.md',
    );
    const partial = evidenceAvailability(
      { reads: truncatedMain, path: 'plan.md', skipped: 0, failed: 0, unsure: false },
      truncatedCards,
      'team/yard',
      '2026-04-01',
    );
    expect(partial.incomplete).toBe(true);
    expect(availabilitySummary(partial)).toMatch(/some evidence was not read whole/);

    // Unread replacement (in a note not in `reads`) prevents a clean negative result.
    const [planOnly] = notes;
    if (!planOnly) throw new Error('expected plan read');
    const unreadCards = about(
      reflect({ reads: [planOnly], today: '2026-06-01' }),
      'team/yard',
      'plan.md',
    );
    const unread = evidenceAvailability(
      { reads: [planOnly], path: 'plan.md', skipped: 0, failed: 0, unsure: false },
      unreadCards,
      'team/yard',
      '2026-04-01',
    );
    expect(unread.hasUnread).toBe(true);
    expect(unread.incomplete).toBe(true);
    expect(availabilitySummary(unread)).toMatch(/some evidence was not read whole/);
  });

  it('claims no backdating for a replacement when a line it replaces was not read', () => {
    const C = 'cccccccccccc';
    const period = '@effective[2026-03-01,2026-05-01)';
    const forecasts = made({
      'a.md': [
        { id: A, text: `[prediction] ${period} ${text('Forty crates arrive', '2026-02-01')}` },
      ],
      'b.md': [
        {
          id: B,
          text: `[supersedes] ${period} ${text(`[[a#^${A}]] Fifty crates arrive`, '2026-03-10', '#stated', '2026-04-01')}`,
        },
      ],
      'c.md': [
        {
          id: C,
          text: `[supersedes] ${period} ${text(`[[b#^${B}]] Sixty crates arrive`, '2026-03-12', '#stated', '2026-04-05')}`,
        },
      ],
    });
    const [readA, readB, readC] = forecasts;
    if (!readA || !readB || !readC) throw new Error('expected three reads');
    const opened = (reads: typeof forecasts, failed: number) =>
      evidenceAvailability(
        { reads, path: 'b.md', skipped: 0, failed, unsure: false },
        reflect({ reads, today: '2026-06-01' }),
        'team/yard',
        '2026-03-15',
      );
    const idsAfter = (info: ReturnType<typeof opened>) => info.after.map((i) => i.loc.line_id);

    // Without the prediction, nothing says whether its replacements are forecasts. Their
    // stamps still place both after the day; the period is not called a backdated range,
    // here or one replacement further on.
    const withoutA = opened([readB, readC], 1);
    expect(idsAfter(withoutA)).toEqual([B, C]);
    expect(withoutA.incomplete).toBe(true);
    expect(withoutA.after.map((item) => item.backdatedOnDay)).toEqual([false, false]);
    const [lateB, lateC] = withoutA.after;
    if (!lateB || !lateC) throw new Error('expected two late items');
    expect(itemRecordingText(lateB, '2026-03-15')).toBe(
      'Stamped 2026-04-01 (17 days after 2026-03-15). Not marked as backdated: what it replaces was not read whole, so its effective dates may be a forecast period.',
    );
    expect(itemRecordingText(lateC, '2026-03-15')).toMatch(/^Stamped 2026-04-05 .*Not marked as/);
    for (const item of withoutA.after) {
      expect(item).toMatchObject({ isPrediction: false, backdatingUnknown: true });
    }

    // With it, both are forecasts: their period is no backdating, and nothing is left open.
    const withA = opened([readB, readA, readC], 0);
    expect(idsAfter(withA)).toEqual([B, C]);
    for (const item of withA.after) {
      expect(item).toMatchObject({
        isPrediction: true,
        backdatedOnDay: false,
        backdatingUnknown: false,
      });
      expect(itemRecordingText(item, '2026-03-15')).toMatch(
        /^Stamped 2026-04-0[15] \(\d+ days after 2026-03-15\)\.$/,
      );
    }

    // Once the stamps are reached there is nothing to say of backdating either way.
    const later = evidenceAvailability(
      { reads: [readB, readC], path: 'b.md', skipped: 0, failed: 1, unsure: false },
      reflect({ reads: [readB, readC], today: '2026-06-01' }),
      'team/yard',
      '2026-04-05',
    );
    expect(later.after).toEqual([]);
    expect(later.by.map((item) => [item.loc.line_id, item.backdatingUnknown])).toEqual([
      [B, false],
      [C, false],
    ]);

    // The same holds when the earlier line was not a prediction as far as anyone can tell:
    // a replacement of a decision that was read is backdated, of one that was not is unknown.
    const decided = made({
      'a.md': [{ id: A, text: `[decision] ${text('Limit is 50 euros', '2026-02-02')}` }],
      'b.md': [
        {
          id: B,
          text: `[supersedes] @effective[2026-02-16,) ${text(`[[a#^${A}]] Limit is 80 euros`, '2026-02-13', '#stated', '2026-03-10')}`,
        },
      ],
    });
    const [decisionA, decisionB] = decided;
    if (!decisionA || !decisionB?.lines?.[0]) throw new Error('expected two reads');
    const limit = (reads: typeof decided) =>
      evidenceAvailability(
        { reads, path: 'b.md', skipped: 0, failed: 0, unsure: false },
        reflect({ reads, today: '2026-06-01' }),
        'team/yard',
        '2026-02-20',
      ).after.find((item) => item.loc.line_id === B);
    expect(limit([decisionB, decisionA])).toMatchObject({
      backdatedOnDay: true,
      backdatingUnknown: false,
    });
    expect(limit([decisionB])).toMatchObject({ backdatedOnDay: false, backdatingUnknown: true });
    // A shortened replacement may name fewer lines than it replaces.
    const shortB = { ...decisionB, lines: [{ ...decisionB.lines[0], cut: true as const }] };
    expect(limit([shortB, decisionA])).toMatchObject({
      backdatedOnDay: false,
      backdatingUnknown: true,
    });
  });

  it('keeps a read replacement that only a shortened list of replacements names', async () => {
    const X = 'cccccccccccc';
    const limits = made({
      'a.md': [{ id: A, text: `[decision] ${text('Limit is 50 euros', '2026-02-01')}` }],
      'x.md': [
        { id: X, text: `[supersedes] ${text(`[[a#^${A}]] Limit is 60 euros`, '2026-02-10')}` },
      ],
      'b.md': [
        { id: B, text: `[supersedes] ${text(`[[a#^${A}]] Limit is 80 euros`, '2026-03-10')}` },
      ],
    });
    const [readA, readX, readB] = limits;
    const first = readA?.lines?.[0];
    if (!readA || !readX || !readB || !first) throw new Error('expected three reads');
    const [locX, locB] = first.superseded_by ?? [];
    if (!locX || !locB) throw new Error('expected two replacements');
    expect([locX.line_id, locB.line_id]).toEqual([X, B]);
    const number = first.loc.lines?.[0] ?? 0;
    /** `a.md` as the server cuts it: `inline` on the line, `listed` in the note's own list. */
    const shortened = (inline: (typeof locX)[], listed: (typeof locX)[]) => ({
      ...readA,
      lines: [{ ...first, cut: true as const, superseded_by: inline }],
      superseded: [{ line: number, by: listed, cut: true as const }],
    });
    const opened = async (cutA: ReturnType<typeof shortened>) => {
      const asked: string[] = [];
      const client = {
        call: ((tool: string, { note: name }: { note: string }) => {
          if (tool === 'links') return Promise.resolve(linked([]));
          asked.push(name);
          return Promise.resolve(
            [cutA, readX, readB].find((r) => 'note' in r.loc && r.loc.note === name),
          );
        }) as never,
      };
      const found = await readEvidence(
        client,
        { vault: 'team/yard', path: 'a.md', title: 'a' },
        signal,
        quiet,
      );
      const all = reflect({ reads: found.reads, today: '2026-06-01' });
      return { asked, info: evidenceAvailability(found, all, 'team/yard', '2026-02-20') };
    };

    // The line keeps one replacement and the note's list two: both notes are read, and the
    // one stamped on 10 March is not lost on the way.
    const both = await opened(shortened([locX], [locX, locB]));
    expect(both.asked).toEqual(['a.md', 'x.md', 'b.md']);
    expect(both.info.after.map((item) => [item.loc.line_id, item.roles])).toEqual([
      [B, ['Replacement']],
    ]);
    expect(both.info.by.map((item) => item.loc.line_id)).toEqual([A, X]);
    expect(both.info.unknown).toEqual([]);
    expect(both.info.total).toBe(3);
    expect(both.info.incomplete).toBe(true);
    expect(availabilitySummary(both.info)).toBe(
      '1 item stamped after 2026-02-20; 2 items stamped on or before 2026-02-20. Some evidence was not read whole, so more items from after 2026-02-20 or with unknown recording time may be missing.',
    );

    // The line keeps none, and the note's list only the later one.
    const one = await opened(shortened([], [locB]));
    expect(one.asked).toEqual(['a.md', 'b.md']);
    expect(one.info.after.map((item) => item.loc.line_id)).toEqual([B]);
    expect(one.info.by.map((item) => item.loc.line_id)).toEqual([A]);
    expect(one.info.incomplete).toBe(true);
  });

  it('lists what the cards hold on a replacement in another note, and nothing unrelated', () => {
    const [C, D, E, F, G, H] = ['c', 'd', 'e', 'f', '1', '2'].map((c) => c.repeat(12));
    if (!C || !D || !E || !F || !G || !H) throw new Error('expected ids');
    const crates = made({
      'a.md': [{ id: A, text: `[prediction] ${text('Forty crates arrive', '2026-02-01')}` }],
      'b.md': [
        { id: B, text: `[supersedes] ${text(`[[a#^${A}]] Fifty crates arrive`, '2026-02-10')}` },
        {
          id: C,
          text: `[outcome] ${text(`fulfilled: fifty crates arrived, for [[b#^${B}]]`, '2026-03-10')}`,
        },
        {
          id: D,
          text: `[outcome] ${text(`unclear: a rumour, for [[b#^${B}]]`, '2026-03-11', '#inferred')}`,
        },
        { id: E, text: `[contradiction] ${text(`disputes [[b#^${C}]]`, '2026-03-12')}` },
        // None of these is about a line of a.md, or about one that replaces it.
        { id: F, text: `[fact] ${text('It rained', '2026-03-13')}` },
        { id: G, text: `[prediction] ${text('Ten vans come', '2026-02-11')}` },
        {
          id: H,
          text: `[outcome] ${text(`fulfilled: ten vans came, for [[b#^${G}]]`, '2026-03-14')}`,
        },
      ],
    });
    const all = reflect({ reads: crates, today: '2026-06-01' });
    // The cards on screen stay those of the note: the outcome is on a card of b.md.
    const shown = about(all, 'team/yard', 'a.md');
    expect(shown.changes.map((c) => [c.before.line.loc.line_id, c.after.line.loc.line_id])).toEqual(
      [[A, B]],
    );
    expect(shown.predictions).toEqual([]);
    expect(all.predictions.map((c) => c.prediction.line.loc.line_id).sort()).toEqual([G, B]);

    const info = evidenceAvailability(
      { reads: crates, path: 'a.md', skipped: 0, failed: 0, unsure: false },
      all,
      'team/yard',
      '2026-02-20',
    );
    expect(info.by.map((item) => item.loc.line_id)).toEqual([A, B]);
    expect(info.after.map((item) => [item.loc.line_id, item.roles])).toEqual([
      [C, ['Outcome']],
      [D, ['Outcome not counted']],
      [E, ['Dispute']],
    ]);
    expect(info.unknown).toEqual([]);
    expect(info.incomplete).toBe(false);
    expect(availabilitySummary(info)).toBe(
      '3 items stamped after 2026-02-20; 2 items stamped on or before 2026-02-20.',
    );

    // What disputes a replacement two steps on is evidence of the note as well.
    const limits = made({
      'a.md': [{ id: A, text: `[decision] ${text('First limit 50', '2026-02-01')}` }],
      'b.md': [
        { id: B, text: `[supersedes] ${text(`[[a#^${A}]] Second limit 70`, '2026-02-10')}` },
        { id: C, text: `[supersedes] ${text(`[[b#^${B}]] Third limit 80`, '2026-02-12')}` },
        { id: D, text: `[contradiction] ${text(`disputes [[b#^${C}]]`, '2026-03-10')}` },
        { id: E, text: `[contradiction] ${text(`disputes [[b#^${F}]]`, '2026-03-11')}` },
        { id: F, text: `[decision] ${text('Gate opens at nine', '2026-02-03')}` },
      ],
    });
    const chain = evidenceAvailability(
      { reads: limits, path: 'a.md', skipped: 0, failed: 0, unsure: false },
      reflect({ reads: limits, today: '2026-06-01' }),
      'team/yard',
      '2026-02-20',
    );
    expect(chain.by.map((item) => item.loc.line_id)).toEqual([A, B, C]);
    expect(chain.after.map((item) => [item.loc.line_id, item.roles])).toEqual([[D, ['Dispute']]]);
  });

  it('lists the outcome of a replacement that only a shortened list names, with the lists whole or short', async () => {
    const [X, C, F, G, H] = ['c', 'd', 'e', 'f', '1'].map((c) => c.repeat(12));
    if (!X || !C || !F || !G || !H) throw new Error('expected ids');
    const crates = made({
      'a.md': [{ id: A, text: `[prediction] ${text('Forty crates arrive', '2026-02-01')}` }],
      'x.md': [
        {
          id: X,
          text: `[supersedes] ${text(`[[a#^${A}]] Forty-five crates arrive`, '2026-02-05')}`,
        },
      ],
      'b.md': [
        { id: B, text: `[supersedes] ${text(`[[a#^${A}]] Fifty crates arrive`, '2026-02-10')}` },
        {
          id: C,
          text: `[outcome] ${text(`fulfilled: fifty crates arrived, for [[b#^${B}]]`, '2026-03-10')}`,
        },
        // None of these is about a line of a.md, or about one that replaces it.
        { id: F, text: `[fact] ${text('It rained', '2026-03-13')}` },
        { id: G, text: `[prediction] ${text('Ten vans come', '2026-02-11')}` },
        {
          id: H,
          text: `[outcome] ${text(`fulfilled: ten vans came, for [[b#^${G}]]`, '2026-03-14')}`,
        },
      ],
    });
    const [readA, readX, readB] = crates;
    const first = readA?.lines?.[0];
    const lineB = readB?.lines?.[0];
    if (!readA || !readX || !readB || !first || !lineB) throw new Error('expected three reads');
    const [locX, locB] = first.superseded_by ?? [];
    if (!locX || !locB) throw new Error('expected two replacements');
    expect([locX.line_id, locB.line_id]).toEqual([X, B]);
    const number = first.loc.lines?.[0] ?? 0;
    type Locs = (typeof locX)[];
    /** `a.md` with its line cut: `inline` on the line, `listed` in the note's own list. */
    const cutA = (inline: Locs, listed: Locs, short: boolean) => ({
      ...readA,
      lines: [{ ...first, cut: true as const, superseded_by: inline }],
      superseded: [{ line: number, by: listed, ...(short ? { cut: true as const } : {}) }],
    });
    /** `b.md` as far as its replacement: the outcome is in the part that did not come. */
    const partB = {
      ...readB,
      truncated: true,
      text: readB.text.split('\n').slice(0, 3).join('\n') + '\n',
      lines: [lineB],
    };
    const opened = async (noteA: typeof readA, noteB: typeof readB) => {
      const asked: string[] = [];
      const client = {
        call: ((tool: string, { note: name }: { note: string }) => {
          if (tool === 'links') return Promise.resolve(linked([]));
          asked.push(name);
          return Promise.resolve(
            [noteA, readX, noteB].find((r) => 'note' in r.loc && r.loc.note === name),
          );
        }) as never,
      };
      const found = await readEvidence(
        client,
        { vault: 'team/yard', path: 'a.md', title: 'a' },
        signal,
        quiet,
      );
      const all = reflect({ reads: found.reads, today: '2026-06-01' });
      // The cards on screen are those of the note, and never the card of the replacement.
      const shown = about(all, 'team/yard', 'a.md');
      expect(shown.predictions).toEqual([]);
      expect(shown.unlinked).toEqual([]);
      const info = evidenceAvailability(found, all, 'team/yard', '2026-02-20');
      const ids = (items: typeof info.after) => items.map((item) => item.loc.line_id);
      return { asked, info, after: info.after.map((item) => [item.loc.line_id, item.roles]), ids };
    };

    const cases: Array<{
      name: string;
      noteA: typeof readA;
      /** The lines of 20 February or before, in order. */
      by: string[];
      /** Whether the evidence is whole when `b.md` is. */
      whole: boolean;
    }> = [
      { name: 'the line whole', noteA: readA, by: [A, X, B], whole: true },
      {
        name: 'the line cut, the list whole',
        noteA: cutA([locX], [locX, locB], false),
        by: [A, X, B],
        whole: false,
      },
      {
        name: 'the line cut to one, the list cut to both',
        noteA: cutA([locX], [locX, locB], true),
        by: [A, X, B],
        whole: false,
      },
      {
        name: 'the line cut to none, the list cut to the later one',
        noteA: cutA([], [locB], true),
        by: [A, B],
        whole: false,
      },
      {
        name: 'the line cut to both, the list cut to one',
        noteA: cutA([locX, locB], [locX], true),
        by: [A, X, B],
        whole: false,
      },
    ];
    for (const { name, noteA, by, whole } of cases) {
      // The outcome was read with its replacement: it is listed once, as an outcome.
      const read = await opened(noteA, readB);
      expect(read.asked, name).toEqual(
        by.map((id) => (id === A ? 'a.md' : id === X ? 'x.md' : 'b.md')),
      );
      expect(read.after, name).toEqual([[C, ['Outcome']]]);
      expect(read.ids(read.info.by), name).toEqual(by);
      expect(read.info.unknown, name).toEqual([]);
      expect(read.info.total, name).toBe(by.length + 1);
      expect(read.info.incomplete, name).toBe(!whole);
      expect(availabilitySummary(read.info), name).toBe(
        `1 item stamped after 2026-02-20; ${String(by.length)} items stamped on or before 2026-02-20.${
          whole
            ? ''
            : ' Some evidence was not read whole, so more items from after 2026-02-20 or with unknown recording time may be missing.'
        }`,
      );

      // The outcome was not read: nothing stands in for it, and the evidence is not whole.
      const unread = await opened(noteA, partB);
      expect(unread.after, name).toEqual([]);
      expect(unread.ids(unread.info.by), name).toEqual(by);
      expect(unread.info.unknown, name).toEqual([]);
      expect(unread.info.incomplete, name).toBe(true);
      expect(availabilitySummary(unread.info), name).toBe(
        `None of the ${String(by.length)} read items is stamped after 2026-02-20, but some evidence was not read whole, so later-recorded items or items with unknown recording time may be missing.`,
      );
    }
  });

  it('lists the outcome of a line of the note that only a shortened list makes a replacement', async () => {
    const [P, R, O, F] = ['a', 'b', 'c', 'd'].map((c) => c.repeat(12));
    if (!P || !R || !O || !F) throw new Error('expected ids');
    const crates = made({
      'p.md': [{ id: P, text: `[prediction] ${text('Forty crates arrive', '2026-02-01')}` }],
      'r.md': [
        { id: R, text: `[supersedes] ${text(`[[p#^${P}]] Fifty crates arrive`, '2026-02-10')}` },
      ],
      'o.md': [
        {
          id: O,
          text: `[outcome] ${text(`fulfilled: fifty crates arrived, for [[r#^${R}]]`, '2026-03-10')}`,
        },
        // Not about a line of r.md.
        { id: F, text: `[fact] ${text('It rained', '2026-03-13')}` },
      ],
    });
    const [readP, readR, readO] = crates;
    const first = readP?.lines?.[0];
    if (!readP || !readR || !readO || !first) throw new Error('expected three reads');
    const [locR] = first.superseded_by ?? [];
    if (!locR) throw new Error('expected a replacement');
    /** `p.md` as the server cuts it: nothing on the line, and a shortened list in the note. */
    const cutP = {
      ...readP,
      lines: [{ ...first, cut: true as const, superseded_by: [] }],
      superseded: [{ line: first.loc.lines?.[0] ?? 0, by: [locR], cut: true as const }],
    };
    const links: LinksResult = {
      more: false,
      edges: [
        { kind: 'relation', depth: 1, from: loc('o.md'), to: loc('r.md') },
        { kind: 'relation', depth: 1, from: loc('r.md'), to: loc('p.md') },
      ],
    };
    const opened = async (noteP: typeof readP, outcome: boolean) => {
      const client = {
        call: ((tool: string, { note: name }: { note: string }) => {
          if (tool === 'links') return Promise.resolve(links);
          if (name === 'o.md' && !outcome)
            return Promise.reject(new ApiError(500, 'internal', 'no'));
          return Promise.resolve(
            [noteP, readR, readO].find((r) => 'note' in r.loc && r.loc.note === name),
          );
        }) as never,
      };
      const found = await readEvidence(
        client,
        { vault: 'team/yard', path: 'r.md', title: 'r' },
        signal,
        quiet,
      );
      expect(found.failed).toBe(outcome ? 0 : 1);
      const all = reflect({ reads: found.reads, today: '2026-06-01' });
      const info = evidenceAvailability(found, all, 'team/yard', '2026-02-20');
      return {
        info,
        after: info.after.map((item) => [item.loc.line_id, item.roles]),
        by: info.by.map((item) => [item.loc.line_id, item.roles]),
      };
    };

    const earlier = [
      [P, ['Earlier line']],
      [R, ['Replacement', 'Prediction']],
    ];
    for (const [name, noteP] of [
      ['the list whole', readP],
      ['the list shortened', cutP],
    ] as const) {
      const read = await opened(noteP, true);
      expect(read.after, name).toEqual([[O, ['Outcome']]]);
      expect(read.by, name).toEqual(earlier);
      expect(read.info.unknown, name).toEqual([]);
      expect(read.info.incomplete, name).toBe(noteP === cutP);

      // The note of the outcome fails: no outcome is made up, and the evidence says so.
      const unread = await opened(noteP, false);
      expect(unread.after, name).toEqual([]);
      // Without an outcome, the cards have no prediction in the replacement.
      expect(unread.by, name).toEqual([
        [P, ['Earlier line']],
        [R, ['Replacement']],
      ]);
      expect(unread.info.unknown, name).toEqual([]);
      expect(unread.info.incomplete, name).toBe(true);
    }
  });
});
