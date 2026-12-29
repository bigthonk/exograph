// A decision written twice to one note, while the note changes under the page. The answers
// are a real server's (capture.py, `repeated`): the two writings share a `line_id` and stand
// on lines 12 and 13, `links` was asked before an unrelated line was added to the note and
// `read` after it, and `links again` is the same question asked once more. The table below
// them holds the rule to a plain one over every arrangement of such writes.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Link, LinksResult, ReadResult, Session } from '../../api/generated';
import { ALICE, fakeApi } from '../../compose/testing';
import type { Activity } from '../data';
import { loadImpact } from '../impact/report';
import {
  BERTH,
  PLAN,
  S1,
  S2,
  S3,
  VAULT,
  at,
  byPerson,
  inputOf,
  link,
  loc,
  written,
} from './fixture';
import { measureValue } from './measure';
import recorded from './repeated.json';
import { snapshot } from './snapshot';
import type { ValueInput } from './types';

interface Recorded {
  window: { since: string; until: string };
  session: Session;
  /** The write log as the page lists it for the agent. */
  log: Activity;
  links: Record<string, LinksResult>;
  reads: Record<string, ReadResult>;
  'links again': Record<string, LinksResult>;
  activity: Activity;
}

const CASES = recorded as unknown as Record<string, Recorded>;
const BOTH_ORDERS = [false, true];

function reusedOf(input: ValueInput) {
  return measureValue(input).values.find((v) => v.id === 'reused');
}

function measured(input: ValueInput) {
  return summaryOf(reusedOf(input));
}

function summaryOf(value: ReturnType<typeof reusedOf>) {
  if (!value || (value.state !== 'complete' && value.state !== 'partial') || !value.breakdown) {
    throw new Error(`no reuse was measured: ${String(value?.state)}`);
  }
  const { breakdown } = value;
  return {
    reuse: `${value.state} ${String(value.count)} of ${String(value.of)}`,
    citations: breakdown.citations,
    decisions: breakdown.decisions.length,
    /** The part each record has in a note that is counted, missed or left open. */
    records: [...value.counted, ...value.missed, ...value.undecided].flatMap((item) =>
      item.cited.flatMap((c) => (c.kind === 'place' ? [`${c.role} ${String(c.write_id)}`] : [])),
    ),
    /** Why something is in neither number. */
    open: [
      ...new Set([
        ...value.undecided.map((item) => item.miss),
        ...breakdown.unresolved.flatMap((group) => group.unresolvedReasons ?? []),
      ]),
    ].sort(),
  };
}

function readNote(call: { args: unknown }): string | undefined {
  return (call.args as { note?: string }).note;
}

type Answer = (route: string, place: { note: string; line_id: string }, nth: number) => unknown;

/** The page's snapshot over one recorded case. `answer` may say something else instead. */
async function inspect(
  name: string,
  {
    reversed = false,
    answer,
    session,
    until,
  }: {
    reversed?: boolean;
    answer?: Answer;
    session?: Session;
    /** The last day of the window, when it is not the day of the recording. None: to now. */
    until?: string | null;
  },
) {
  const record = CASES[name];
  if (!record) throw new Error(`no recording of ${name}`);
  const order = <T>(list: readonly T[] = []) => (reversed ? [...list].reverse() : [...list]);
  const asked = new Map<string, number>();
  const api = fakeApi((route, args) => {
    const { note = '', line_id = '' } = args as { note?: string; line_id?: string };
    const nth = asked.get(`${route} ${note} ${line_id}`) ?? 0;
    asked.set(`${route} ${note} ${line_id}`, nth + 1);
    const other = answer?.(route, { note, line_id }, nth);
    if (other !== undefined) return other;
    const key = `${note}#${line_id}`;
    const page = (nth === 0 ? record.links : record['links again'])[key];
    const read = record.reads[note];
    switch (route) {
      case 'activity':
        return { ...record.activity, writes: order(record.activity.writes) };
      case 'links':
        return page ? { ...page, edges: order(page.edges) } : new Error(`no links of ${key}`);
      case 'read':
        return read ? { ...read, lines: order(read.lines) } : new Error(`no read of ${note}`);
      default:
        // The trace is not part of these cases.
        return new Error(`${route} was not recorded`);
    }
  });
  const day = record.window.until.slice(0, 10);
  const input = await snapshot(
    api,
    session ?? record.session,
    {
      agent: 'relay',
      vault: 'org',
      since: day,
      ...(until === null ? {} : { until: until ?? day }),
    },
    { items: order(record.log.writes), more: false, cut: false, error: undefined },
    new AbortController().signal,
  );
  const count = (tool: string) => api.calls.filter((call) => call.tool === tool).length;
  return { api, input, links: count('links'), reads: count('read'), ...measured(input) };
}

/** The same answer as if the note had changed once more: no two calls see one version. */
function changed<T>(answer: T, nth: number, route: string): T {
  const text = JSON.stringify(answer).replace(
    /"checksum":"sha256:[0-9a-f]{8}/g,
    `"checksum":"sha256:${route === 'links' ? 'aaaa' : 'bbbb'}${String(nth).padStart(4, '0')}`,
  );
  return JSON.parse(text) as T;
}

describe('a decision written twice, from what a real server answered', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2027-01-01T00:00:00Z'));
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('has the two writings on two lines, and `links` and `read` in two versions', () => {
    for (const record of Object.values(CASES)) {
      const crane = record.reads['crane.md'];
      const [first, second, added] = crane?.lines ?? [];
      expect(first?.loc.line_id).toBe(second?.loc.line_id);
      expect([first?.loc.lines, second?.loc.lines, added?.loc.lines]).toEqual([
        [12, 12],
        [13, 13],
        [14, 14],
      ]);
      expect(first?.write_id).not.toBe(second?.write_id);
      const key = `crane.md#${String(first?.loc.line_id)}`;
      const before = new Set(record.links[key]?.edges?.map((edge) => loc(edge.from as never)));
      expect(before.size).toBeGreaterThan(0);
      const version = (edges: Link[] = []) => [
        ...new Set(edges.map(({ from }) => ('checksum' in from ? from.checksum : ''))),
      ];
      expect(version(record.links[key]?.edges)).not.toEqual([first?.loc.checksum]);
      expect(version(record['links again'][key]?.edges)).toEqual([first?.loc.checksum]);
      // One second for every write of the case.
      expect(new Set(record.log.writes.map((write) => write.t)).size).toBe(1);
    }
  });

  // `links` is asked again once, sees the version `read` saw, and each writing is judged
  // by the edges that leave its own line.
  it.each(BOTH_ORDERS)(
    'asks `links` again and counts per writing (reversed: %s)',
    async (reversed) => {
      // Only the second writing was served the rule note, and by then the session had written
      // to that note itself: neither writing cites it. The session's line in the rule note
      // was served it and names nothing, which is the one miss.
      expect(await inspect('once', { reversed })).toMatchObject({
        reuse: 'complete 0 of 1',
        citations: 0,
        decisions: 0,
        open: [],
        links: 3,
        reads: 2,
      });
      // Control: the first writing was served the note, when it was not yet the session's own.
      expect(await inspect('once, first writing served', { reversed })).toMatchObject({
        reuse: 'complete 1 of 1',
        citations: 1,
        decisions: 1,
        open: [],
      });
      // Two sessions in one second, neither naming the rule note, one of them served it:
      // whether it is a miss depends on which was first, and nothing says.
      expect(await inspect('tied, second writer served', { reversed })).toMatchObject({
        reuse: 'partial 0 of 0',
        citations: 0,
        decisions: 0,
        open: ['time-unknown'],
        links: 2,
        reads: 2,
      });
      // In the records each writer has the part its own edges give it: the one on line 13
      // was served the note, the other only wrote the line.
      const [first, second] = CASES['tied, second writer served']?.reads['crane.md']?.lines ?? [];
      expect((await inspect('tied, second writer served', { reversed })).records.sort()).toEqual(
        [`served ${String(second?.write_id)}`, `write ${String(first?.write_id)}`].sort(),
      );
      // Control: both were served it, so it is a miss whichever was first.
      expect(await inspect('tied, both served', { reversed })).toMatchObject({
        reuse: 'complete 0 of 1',
        citations: 0,
        decisions: 0,
        open: [],
      });
    },
  );

  it.each(BOTH_ORDERS)(
    'counts nothing from two versions of the note (reversed: %s)',
    async (reversed) => {
      for (const name of Object.keys(CASES)) {
        // `links` answers from the old version every time.
        const stale: Answer = (route, { note, line_id }) =>
          route === 'links' ? CASES[name]?.links[`${note}#${line_id}`] : undefined;
        // The note changes before every call: no `links` and no `read` see one version.
        const moving: Answer = (route, { note, line_id }, nth) =>
          route === 'links'
            ? changed(CASES[name]?.links[`${note}#${line_id}`], nth, route)
            : route === 'read'
              ? changed(CASES[name]?.reads[note], nth, route)
              : undefined;
        for (const answer of [stale, moving]) {
          const found = await inspect(name, { reversed, answer });
          // Also where the first writing, or both tied writers, were in fact served the note.
          expect([name, found]).toMatchObject([
            name,
            { reuse: 'partial 0 of 0', citations: 0, decisions: 0, open: ['evidence-unplaced'] },
          ]);
          // Each line that is still in two versions is asked twice more, and its note too.
          const lines = Object.keys(CASES[name]?.links ?? {}).length;
          expect(found.links).toBeLessThanOrEqual(lines * 3);
          expect(found.reads).toBeLessThanOrEqual(2 * 3);
          expect(found.api.calls.length).toBeLessThanOrEqual(38);
          // A note is read whole, the first time and again: by vault and note, no line.
          for (const call of found.api.calls.filter((c) => c.tool === 'read')) {
            expect(call.args).toEqual({
              vault: 'org',
              note: readNote(call),
              verbosity: 'detailed',
            });
          }
        }
        expect(await inspect(name, { reversed, answer: moving })).toMatchObject(
          name.startsWith('once') ? { links: 6, reads: 6 } : { links: 3, reads: 4 },
        );
      }
    },
  );

  it('keeps every call of one opening within the 36 it had before', async () => {
    // Twelve lines of one note, each with evidence, and the note changes before every call.
    const ids = Array.from({ length: 12 }, (_, i) => String(i + 1).padStart(12, '0'));
    const t = '2026-12-31T09:00:00Z';
    let version = 0;
    const next = () => `sha256:${String(++version).padStart(64, '0')}`;
    const asked = new Map<string, number>();
    const nth = (route: string, id = '') => {
      asked.set(route + id, (asked.get(route + id) ?? 0) + 1);
      return (asked.get(route + id) ?? 1) - 1;
    };
    const at = (line_id: string, i: number) => ({
      ...{ vault: 'org', note: 'd.md', line_id, lines: [12 + i, 12 + i] },
      checksum: next(),
    });
    const api = fakeApi((route, args) => {
      const { note, line_id } = args as { note?: string; line_id?: string };
      if (route === 'activity') return { more: false, writes: [] };
      if (route === 'links') {
        const from = at(line_id ?? '', ids.indexOf(line_id ?? ''));
        // The third answer names a note that the two before did not.
        const to = {
          vault: 'org',
          note: nth('links', line_id) < 2 ? 'a.md' : 'c.md',
          checksum: next(),
        };
        return { more: false, edges: [{ kind: 'evidence', depth: 1, from, to }] };
      }
      if (route !== 'read') return new Error(route);
      const lines = ids.map((id, i) => ({ loc: at(id, i), write_id: `${S2}.${String(i + 1)}` }));
      return {
        loc: { vault: 'org', note },
        truncated: false,
        lines: note === 'd.md' ? lines : [],
      };
    });
    const items = ids.map((line_id, i) => ({
      ...{ t, vault: 'org', note: 'd.md', write_id: `${S2}.${String(i + 1)}` },
      lines: [{ line_id, category: 'decision', provenance: 'stated', text: '' }],
    }));
    const session = CASES.once?.session;
    if (!session) throw new Error('no session was recorded');
    const input = await snapshot(
      api,
      session,
      { vault: 'org', since: '2026-12-31', until: '2026-12-31' },
      { items: items as never, more: false, cut: false, error: undefined },
      new AbortController().signal,
    );
    const count = (tool: string) => api.calls.filter((call) => call.tool === tool).length;
    // 12 and 2 at first, then 12 and 1, then the 9 that are left.
    expect([count('links'), count('read')]).toEqual([33, 3]);
    expect(api.calls.length).toBe(38);
    // No call was left to read the note the last answers named, and the reading says so.
    expect(api.calls.some((call) => call.tool === 'read' && readNote(call) === 'c.md')).toBe(false);
    expect(input.lines.state === 'read' && input.lines.gaps).toContain('more');
  });

  it('does not date a line by a log that does not list its write', async () => {
    // The notes are read after the end of the window is fixed. The log to that end does
    // not list the write of the rule here: it was made after it, or it dropped out of the
    // log since. The rule's day stamp is the day of the decision.
    const name = 'once, first writing served';
    const record = CASES[name];
    const rule = record?.reads['berths.md']?.lines?.[0]?.write_id;
    if (!record || !rule) throw new Error('no recording');
    const day = new Date(record.window.until);
    const next = new Date(day.getTime() + 86_400_000).toISOString().slice(0, 10);
    const decided = Math.max(...record.log.writes.map((write) => Date.parse(write.t)));
    const second = new Date(decided + 500).toISOString();
    for (const [window, now, clock] of [
      // A past window that ends on the day of the decision, or on the day after it.
      [{}, '2027-01-01T00:00:00Z', true],
      [{ until: next }, '2027-01-01T00:00:00Z', true],
      // A window to now, opened just after the decision.
      [{ until: null }, record.window.until, true],
      [{ until: null }, record.window.until, false],
      // The same, opened within the second of the decision: the log on the page lists it,
      // so it was written by then, whenever the notes were read.
      [{ until: null }, second, true],
      [{ until: null }, second, false],
    ] as const) {
      const check = (remove: boolean) => {
        vi.setSystemTime(new Date(now));
        return inspect(name, {
          ...window,
          answer: (route) => {
            if (clock) vi.setSystemTime(Date.now() + 1000);
            if (remove && route === 'activity') {
              const history = record.activity;
              return {
                ...history,
                writes: history.writes.filter((write) => write.write_id !== rule),
              };
            }
            return undefined;
          },
        });
      };
      // With the write in the log, the rule was there before the decision, which cites it.
      const listed = await check(false);
      expect(listed).toMatchObject({ reuse: 'complete 1 of 1', decisions: 1 });
      const { lines } = listed.input;
      expect(lines.state === 'read' && Date.parse(lines.at) > Date.parse(now) + 1).toBe(clock);
      // Without it, nothing says the rule was there before.
      expect(await check(true)).toMatchObject({
        reuse: 'partial 0 of 0',
        citations: 0,
        decisions: 0,
        open: ['time-unknown'],
      });
    }
  });

  it('says what a call that was asked again left out', async () => {
    const again = CASES.once?.['links again'] ?? {};
    const crane = CASES.once?.reads['crane.md']?.lines?.[0]?.loc.line_id ?? '';
    // Asked again, `links` names a note the first answer did not: the session was served
    // it, and the decision names it.
    const naming = (route: string, line_id: string, n: number) => {
      const page = again[`crane.md#${line_id}`];
      const [edge] = page?.edges ?? [];
      if (route !== 'links' || n === 0 || line_id !== crane || !page || !edge) return undefined;
      const to = { vault: 'org', note: 'tides.md' };
      const more = [
        { ...edge, kind: 'evidence', to },
        { ...edge, kind: 'relation', name: 'mentions', to },
      ];
      return { ...page, edges: [...(page.edges ?? []), ...more] };
    };
    const tides = { loc: { vault: 'org', note: 'tides.md' }, truncated: false, lines: [] };
    for (const [answer, gap] of [
      [new Error('no answer'), 'failed'],
      [{ ...tides, truncated: true }, 'cut'],
      [tides, undefined],
    ] as const) {
      const found = await inspect('once', {
        answer: (route, { note, line_id }, n) =>
          route === 'read' && note === 'tides.md' ? answer : naming(route, line_id, n),
      });
      expect(found.api.calls.filter((c) => c.tool === 'read').map(readNote)).toEqual([
        'crane.md',
        'berths.md',
        'tides.md',
      ]);
      const { lines } = found.input;
      expect(lines.state === 'read' && lines.gaps).toEqual(gap ? [gap] : []);
      // Nothing is confirmed either way, and a reading that left the note out is not whole.
      expect(found).toMatchObject({ citations: 0, decisions: 0 });
      expect(found.reuse.startsWith('partial')).toBe(gap !== undefined);
    }

    // `links` fails when it is asked again: the first answer stays, in its other version.
    const failing = await inspect('once', {
      answer: (route, _place, n) =>
        route === 'links' && n > 0 ? new Error('no answer') : undefined,
    });
    expect(failing.input.links.state === 'read' && failing.input.links.gaps).toEqual(['failed']);
    expect(failing).toMatchObject({
      reuse: 'partial 0 of 0',
      citations: 0,
      decisions: 0,
      open: ['evidence-unplaced'],
    });
  });

  it('asks again only what the viewer reads, and keeps nothing else of the second answer', async () => {
    const again = CASES.once?.['links again'] ?? {};
    // The second answer also has edges into a vault outside the filter and into one the
    // viewer does not read, and an edge that leaves a line of another vault.
    const answer: Answer = (route, { note, line_id }, nth) => {
      const page = again[`${note}#${line_id}`];
      const [edge] = page?.edges ?? [];
      if (route !== 'links' || nth === 0 || !page || !edge) return undefined;
      const outside = ['person/ada', 'person/bo'].flatMap((vault) => [
        { ...edge, kind: 'evidence', to: { ...edge.to, vault, note: 'secret.md' } },
        {
          ...edge,
          kind: 'relation',
          name: 'mentions',
          to: { ...edge.to, vault, note: 'secret.md' },
        },
        { ...edge, from: { ...edge.from, vault } },
      ]);
      return { ...page, edges: [...(page.edges ?? []), ...outside] };
    };
    const found = await inspect('once', { answer });
    expect(found).toMatchObject({ reuse: 'complete 0 of 1', citations: 0, links: 3, reads: 2 });
    const asked = JSON.stringify(found.api.calls);
    const kept = JSON.stringify([found.input.links, found.input.lines, found.input.writes]);
    for (const text of [asked, kept]) {
      expect(text).not.toContain('person/');
      expect(text).not.toContain('secret.md');
    }
    for (const call of found.api.calls.filter((c) => c.tool === 'links' || c.tool === 'read')) {
      expect(call.args).toMatchObject({ vault: 'org' });
    }

    // A viewer who does not read the vault asks nothing, the first time or again.
    const base = CASES.once?.session;
    if (!base) throw new Error('no session was recorded');
    const blind = await inspect('once', {
      session: { ...base, vaults: { ...base.vaults, read: ['person/ada'] } },
    });
    expect(blind).toMatchObject({ links: 0, reads: 0, citations: 0, decisions: 0 });
    expect(blind.api.calls.map((call) => call.tool)).toEqual(['trace']);
  });
});

// ---- the table ----

type Known = 'yes' | 'no' | 'unknown';

/** One write of the decision line. */
interface Write {
  /** S1 is the session that wrote the rule. */
  session: string;
  /** Hours after the first of them: a tie is the same second. */
  hour: -1 | 0 | 1;
  /**
   * What the records hold of it. `read` returned it, with an evidence edge to the rule note
   * from its line (`served`), with none (`not`), or with one from no line (`unknown`). Or
   * only the log lists it (`unread`), and no edge is its own.
   */
  state: 'served' | 'not' | 'unknown' | 'unread';
  /** Its number in its session. */
  n: number;
}

const SOURCES = ['plain', 'cut', 'unsigned', 'gone'] as const;
const VERSIONS = ['same', 'other', 'none'] as const;

interface Arrangement {
  writes: Write[];
  /** Every writing that was read names the rule line, or the whole rule note, or nothing. */
  names: 'none' | 'line' | 'note';
  /** `links` and `read` saw one version of the plan, or two, or `links` names none. */
  version: (typeof VERSIONS)[number];
  /**
   * The rule note: one line that S1 wrote the day before (`plain`), with a person's
   * shortened line that has no write beside it (`cut`), one agent's line with no write id
   * and nothing else (`unsigned`), or nothing any more of the write the log lists (`gone`).
   */
  source: (typeof SOURCES)[number];
}

function* arrangements(
  source: Arrangement['source'],
  version: Arrangement['version'],
): Generator<Arrangement> {
  const others = [S1, S2, S3].flatMap((session) =>
    ([-1, 0, 1] as const).map((hour) => ({ session, hour })),
  );
  const states = ['served', 'not', 'unknown', 'unread'] as const;
  const shapes = [
    ...others.map((second) => [second]),
    // The second and the third are alike: each pair of them once.
    ...others.flatMap((second, i) => others.slice(i).map((third) => [second, third])),
  ];
  for (const shape of shapes) {
    const plain = [{ session: S2, hour: 0 as const }, ...shape];
    // One session's writes are numbered in the order they were made. S1's first is the rule.
    const numbered = plain.map((write, i) => ({
      ...write,
      n:
        (write.session === S1 ? 2 : 1) +
        plain.filter(
          (o, j) =>
            o.session === write.session &&
            (o.hour < write.hour || (o.hour === write.hour && j < i)),
        ).length,
    }));
    const held = numbered.reduce<Write['state'][][]>(
      (all) => all.flatMap((some) => states.map((one) => [...some, one])),
      [[]],
    );
    for (const each of held) {
      for (const names of ['none', 'line', 'note'] as const) {
        const writes = numbered.map((write, i) => ({ ...write, state: each[i] ?? 'not' }));
        yield { writes, names, version, source };
      }
    }
  }
}

const RULE = { vault: VAULT, note: BERTH.note };
const OLD = `sha256:${'1'.repeat(64)}`;

function without<T extends object>(value: T, key: string): T {
  return Object.fromEntries(Object.entries(value).filter(([k]) => k !== key)) as T;
}

/**
 * The records of one arrangement: the writes on lines 12, 13 and 14 of the plan. `turned`
 * says which of the lines, the links and the log come in the other order.
 */
function recordsOf(
  { writes, names, version, source }: Arrangement,
  turned: { lines?: boolean; links?: boolean; log?: boolean } = {},
): ValueInput {
  const hour = (h: number) => `2026-03-04T${String(9 + h).padStart(2, '0')}:00:00Z`;
  const made = writes.map(({ session, n, hour: h }, i) => {
    const line = written(PLAN, `${session}.${String(n)}`, hour(h), { category: 'decision' });
    const lines: [number, number] = [12 + i, 12 + i];
    return { ...line, obs: { ...line.obs, loc: { ...loc(PLAN), lines } } };
  });
  const read = made.filter((_, i) => writes[i]?.state !== 'unread');
  // An older server may name no version at all, whatever the contract says.
  const seen = { same: { checksum: loc(PLAN).checksum }, other: { checksum: OLD }, none: {} };
  const from = (row: number | undefined) =>
    ({
      ...{ ...PLAN, ...seen[version] },
      ...(row === undefined ? {} : { lines: [row, row] }),
    }) as Link['from'];
  const links = writes.flatMap(({ state }, i): Link[] => {
    if (state === 'unread') return [];
    const naming = names === 'line' ? BERTH : RULE;
    return [
      ...(names === 'none'
        ? []
        : [{ ...link('relation', PLAN, naming, 'mentions'), from: from(12 + i) }]),
      ...(state === 'not'
        ? []
        : [
            {
              ...link('evidence', PLAN, RULE),
              from: from(state === 'served' ? 12 + i : undefined),
            },
          ]),
    ];
  });
  const rule = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
  const shortened = written(at(BERTH.note, '111111111113'), `${S3}.9`, '2026-03-03T07:00:00Z');
  const sources = {
    plain: [rule],
    cut: [rule, { ...without(byPerson(shortened), 'write_id'), cut: true as const }],
    unsigned: [without(rule.obs, 'write_id')],
    gone: [],
  };
  const order = <T>(list: T[], turn = false) => (turn ? [...list].reverse() : list);
  const input = inputOf({
    lines: order([...sources[source], ...read], turned.lines),
    links: order(links, turned.links),
  });
  if (input.writes.state !== 'read') throw new Error('the writes were not read');
  // The log lists every write, also those `read` did not return.
  const log = [
    ...input.writes.records.filter((w) => w.note !== PLAN.note),
    ...(source === 'gone' ? [rule.write] : []),
    ...made.map((m) => m.write),
  ];
  return { ...input, writes: { ...input.writes, records: order(log, turned.log) } };
}

/**
 * The rule, said plainly. The line is its first writer's. A write that was read may be that
 * one unless another that was read is known to precede it. A write that only the log lists
 * may have been undone, each by itself: it may be the first unless one that was read is
 * known to precede it, and it confirms nothing. Each write that may be the first is judged
 * as if it were the only one, by edges known to leave its own line. A number needs all of
 * them to say the same, and anything else is open.
 */
function reference({ writes, names, version, source }: Arrangement) {
  const precedes = (a: Write, b: Write) => (a.session === b.session ? a.n < b.n : a.hour < b.hour);
  const read = writes.filter((w) => w.state !== 'unread');
  const firsts = writes.filter((w) => !read.some((o) => o !== w && precedes(o, w)));
  const and = (...answers: Known[]): Known =>
    answers.includes('no') ? 'no' : answers.includes('unknown') ? 'unknown' : 'yes';
  const wasRead = (w: Write): Known => (w.state === 'unread' ? 'unknown' : 'yes');
  // In one version the lines say which writing an edge leaves. An edge in another version,
  // in none that is named, or from no line may be any writing's, and so may any edge be an
  // unread writing's.
  const placed = version === 'same';
  const evidence = read.filter((w) => w.state !== 'not');
  const loose = evidence.some((w) => !placed || w.state === 'unknown');
  const served = (w: Write): Known =>
    w.state === 'unread'
      ? evidence.length > 0
        ? 'unknown'
        : 'no'
      : placed && w.state === 'served'
        ? 'yes'
        : loose
          ? 'unknown'
          : 'no';
  const named = (w: Write): Known =>
    names === 'none' || read.length === 0
      ? 'no'
      : placed && w.state !== 'unread'
        ? 'yes'
        : 'unknown';
  // Whether what is named was another session's before. An agent's line with no write id
  // is nobody's on record. S1's own rule is no memory of another session to S1. A rule that
  // only the log lists confirms nothing. And a shortened line in the note may be a write of
  // any session, which matters to one that names the whole note.
  const foreign = (w: Write): Known =>
    source === 'unsigned'
      ? 'unknown'
      : w.session === S1
        ? 'no'
        : source === 'gone' || (source === 'cut' && names === 'note')
          ? 'unknown'
          : 'yes';
  // Whether another session had written to the rule note before.
  const before = (w: Write): Known =>
    source === 'unsigned'
      ? 'unknown'
      : w.session !== S1
        ? source === 'gone'
          ? 'unknown'
          : 'yes'
        : source === 'cut'
          ? 'unknown'
          : 'no';
  const alone = (w: Write): 'counted' | 'missed' | 'nothing' | 'open' => {
    const cites = and(served(w), named(w), foreign(w), wasRead(w));
    if (cites !== 'no') return cites === 'yes' ? 'counted' : 'open';
    // It passed the note over when it was served it and the note was another session's.
    const passed = and(served(w), before(w));
    if (passed !== 'no') return passed === 'yes' ? 'missed' : 'open';
    // Naming what no record shows it was served leaves the note open.
    const naming = and(named(w), foreign(w), wasRead(w));
    return served(w) === 'no' && naming !== 'no' ? 'open' : 'nothing';
  };
  const said = new Set(firsts.map(alone));
  const [all] = said.size === 1 ? [...said] : ['open' as const];
  const none = { citations: 0, decisions: 0 };
  return {
    counted: { reuse: 'complete 1 of 1', citations: 1, decisions: 1 },
    missed: { reuse: 'complete 0 of 1', ...none },
    nothing: { reuse: 'complete 0 of 0', ...none },
    open: { reuse: 'partial 0 of 0', ...none },
  }[all ?? 'nothing'];
}

describe('every arrangement of two or three writes of one line', () => {
  // Every kind of rule note with `links` in the same version and in another, and the plain
  // one also with no version named.
  const cases = SOURCES.flatMap((source) =>
    VERSIONS.filter((version) => source === 'plain' || version !== 'none').map(
      (version) => [source, version] as const,
    ),
  );
  // A second or third write by one of three sessions, an hour before the first, in its
  // second or an hour after. Each write served, not served, served by an edge from no line,
  // or not read. All naming the rule line, the rule note or nothing.
  const EACH = (9 * 16 + 45 * 64) * 3;
  const ORDERS = [
    { lines: true, links: true, log: true },
    { lines: true },
    { links: true },
    { log: true },
  ];

  it.each(cases)(
    'agrees with the plain rule, in any input order (rule note: %s, version of `links`: %s)',
    (source, version) => {
      const wrong: unknown[] = [];
      let count = 0;
      let confirmed = 0;
      for (const arrangement of arrangements(source, version)) {
        count++;
        const want = reference(arrangement);
        // In another order: all three lists, or the lines, the links or the log alone.
        const turned = ORDERS[count % ORDERS.length];
        const forward = reusedOf(recordsOf(arrangement));
        const backward = reusedOf(recordsOf(arrangement, turned));
        const { reuse, citations, decisions } = summaryOf(forward);
        const got = { reuse, citations, decisions };
        confirmed += got.citations;
        if (
          JSON.stringify(got) !== JSON.stringify(want) ||
          JSON.stringify(forward) !== JSON.stringify(backward)
        ) {
          wrong.push({ arrangement, want, got });
        }
      }
      expect(wrong.slice(0, 3)).toEqual([]);
      expect(count).toBe(EACH);
      // Something is confirmed only where the rule is on record as another session's and
      // the edges can be placed.
      expect(confirmed > 0).toBe(version === 'same' && (source === 'plain' || source === 'cut'));
    },
    60_000,
  );
});

const cutoff = '2026-03-04T09:00:00.500Z';
const refreshed = '2026-03-04T09:00:01Z';
const later = '2026-03-04T09:01:00Z';
const unresolved = { reuse: 'partial 0 of 0', citations: 0, decisions: 0, open: ['time-unknown'] };

describe('Knowledge reuse takes its cutoff before Activity and the note reads', () => {
  afterEach(() => vi.useRealTimers());

  async function impact(now: string, addedAfterActivity: boolean) {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(now));
    const viewer = { ...ALICE, vaults: { read: [VAULT], write: [] } };
    const rule = written(
      BERTH,
      `${S1}.1`,
      addedAfterActivity ? '2026-03-04T12:00:01Z' : '2026-03-04T08:00:00Z',
    );
    const plan = written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const target = addedAfterActivity ? RULE : BERTH;
    const text = addedAfterActivity ? '[[Berths]]' : `[[Berths#^${BERTH.line_id}]]`;
    const decision = { ...plan.write, lines: plan.write.lines.map((line) => ({ ...line, text })) };
    const api = fakeApi((route, args) => {
      switch (route) {
        case 'activity':
          // The write at .800 is visible now, but Activity gives only its second.
          if (now === cutoff) vi.setSystemTime(new Date('2026-03-04T09:00:00.800Z'));
          return { more: false, writes: addedAfterActivity ? [decision] : [decision, rule.write] };
        case 'trace':
          return { events: [] };
        case 'links':
          return {
            more: false,
            edges: [link('evidence', PLAN, RULE), link('relation', PLAN, target, 'mentions')],
          };
        case 'read': {
          // The note was empty when served. Its first rule arrives after Activity.
          if (addedAfterActivity) vi.setSystemTime(new Date(rule.write.t));
          const { note } = args as { note: string };
          const line = note === RULE.note ? rule : plan;
          return {
            loc: loc({ vault: VAULT, note }),
            text: '',
            lines: [line.obs],
            truncated: false,
          };
        }
        default:
          throw new Error(route);
      }
    });
    api.session = () => Promise.resolve(viewer);
    const { metrics } = await loadImpact(api, viewer, new AbortController().signal);
    return summaryOf(metrics.values.find((v) => v.id === 'reused'));
  }

  it('leaves a write in the cutoff second open until refresh', async () => {
    expect(await impact(cutoff, false)).toMatchObject(unresolved);
    expect(await impact(refreshed, false)).toMatchObject({
      reuse: 'partial 1 of 1',
      citations: 1,
      decisions: 1,
      open: [],
    });
  });

  it('cannot backdate a new rule from the shared cutoff on partial reads', async () => {
    expect(await impact('2026-03-04T12:00:00Z', true)).toMatchObject(unresolved);
  });
});

// Generate timing cases independently of the edge and writer arrangements above.
// The last column says which event proves the order, if any. Both tied writers
// were served the same note, so a negative needs the same proof as a citation.
describe('what the timing of a reading proves', () => {
  const early = '2026-03-04T09:01:00.000100Z';
  const late = '2026-03-04T09:01:00.000900Z';
  const cases = [
    // Log end, line reading, rule listed, lines partial, preloaded, proof.
    [cutoff, later, true, false, false, 'unknown'],
    [cutoff, cutoff, true, true, false, 'unknown'],
    [cutoff, '2026-03-04T09:00:00.500001Z', true, false, false, 'unknown'],
    [refreshed, later, true, false, false, 'second over'],
    [refreshed, refreshed, true, true, false, 'second over'],
    [cutoff, cutoff, true, false, false, 'read by cutoff'],
    [cutoff, '2026-03-04T09:00:00.501Z', true, false, true, 'preloaded'],
    [cutoff, later, true, false, true, 'preloaded'],
    [cutoff, later, true, true, true, 'preloaded'],
    [early, late, false, false, false, 'unknown'],
    [late, early, false, false, false, 'unknown'],
    [late, late, false, true, false, 'unknown'],
    [early, early, false, false, false, 'whole reading'],
    [early, '2026-03-04T10:01:00.0001+01:00', false, false, false, 'whole reading'],
  ] as const;

  it.each(cases)(
    'log %s, lines %s, listed %s, partial %s, preloaded %s, proof %s',
    (until, at, listed, partial, preloaded, proof) => {
      for (const names of ['line', 'note', 'none'] as const) {
        const arrangement: Arrangement = {
          writes: [S2, S3].map((session) => ({ session, hour: 0, state: 'served', n: 1 })),
          source: 'plain',
          version: 'same',
          names,
        };
        const expected = reference(arrangement);
        const want =
          proof === 'unknown'
            ? unresolved
            : {
                ...expected,
                reuse: partial ? expected.reuse.replace('complete', 'partial') : expected.reuse,
                open: [],
              };
        for (const reverse of BOTH_ORDERS) {
          const base = recordsOf(arrangement, { log: reverse, links: reverse, lines: reverse });
          const { writes, lines, links } = base;
          if (writes.state !== 'read' || lines.state !== 'read' || links.state !== 'read')
            throw new Error('missing records');
          const window = { since: '2026-03-04T00:00:00Z', until };
          const gaps = partial ? (['more'] as const) : [];
          const input: ValueInput = {
            ...base,
            window,
            writes: {
              ...writes,
              ...window,
              records: writes.records.flatMap((w) =>
                w.note === RULE.note ? (listed ? [{ ...w, t: '2026-03-04T08:00:00Z' }] : []) : [w],
              ),
            },
            lines: {
              ...lines,
              at,
              gaps,
              records: lines.records.map((line) => ({ ...line, written: '2026-03-04' })),
            },
            links: { ...links, at, gaps },
            ...(preloaded && {
              destinationWrites: arrangement.writes.map((w) => ({
                ...PLAN,
                write_id: `${w.session}.1`,
              })),
            }),
          };
          expect(measured(input)).toMatchObject(want);
        }
      }
    },
  );
});
