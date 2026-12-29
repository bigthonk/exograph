// A decision written twice to one note, while the note changes under the page. The answers
// are a real server's (capture.py, `repeated`): the two writings share a `line_id` and stand
// on lines 12 and 13, `links` was asked before an unrelated line was added to the note and
// `read` after it, and `links again` is the same question asked once more. The table below
// them holds the rule to a plain one over every arrangement of such writes.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Link, LinksResult, ReadResult, Session } from '../../api/generated';
import { fakeApi } from '../../compose/testing';
import type { Activity } from '../data';
import { BERTH, PLAN, S1, S2, S3, VAULT, inputOf, link, loc, written } from './fixture';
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

function measured(input: ValueInput) {
  const value = measureValue(input).values.find((v) => v.id === 'reused');
  if (!value || (value.state !== 'complete' && value.state !== 'partial') || !value.breakdown) {
    throw new Error(`no reuse was measured: ${String(value?.state)}`);
  }
  const { breakdown } = value;
  return {
    reuse: `${value.state} ${String(value.count)} of ${String(value.of)}`,
    citations: breakdown.citations,
    decisions: breakdown.decisions.length,
    /** Why something is in neither number. */
    open: [
      ...new Set([
        ...value.undecided.map((item) => item.miss),
        ...breakdown.unresolved.flatMap((group) => group.unresolvedReasons ?? []),
      ]),
    ].sort(),
  };
}

type Answer = (route: string, place: { note: string; line_id: string }, nth: number) => unknown;

/** The page's snapshot over one recorded case. `answer` may say something else instead. */
async function inspect(
  name: string,
  { reversed = false, answer, session }: { reversed?: boolean; answer?: Answer; session?: Session },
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
    { agent: 'relay', vault: 'org', since: day, until: day },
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
    const at = (line_id: string, i: number) => ({
      ...{ vault: 'org', note: 'd.md', line_id, lines: [12 + i, 12 + i] },
      checksum: next(),
    });
    const api = fakeApi((route, args) => {
      const { note, line_id } = args as { note?: string; line_id?: string };
      if (route === 'activity') return { more: false, writes: [] };
      if (route === 'links') {
        const from = at(line_id ?? '', ids.indexOf(line_id ?? ''));
        const to = { vault: 'org', note: 'a.md', checksum: next() };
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
    await snapshot(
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
  session: string;
  /** Hours after the first of them: a tie is the same second. */
  hour: -1 | 0 | 1;
  /** Whether it was served the rule note: an edge from its line, none, or one from no line. */
  served: Known;
  /** Its number in its session. */
  n: number;
}

interface Arrangement {
  writes: Write[];
  /** Every write names the rule, or none does. */
  names: boolean;
  /** `links` and `read` saw one version of the plan, or two, or `links` names none. */
  version: 'same' | 'other' | 'none';
}

function* arrangements(): Generator<Arrangement> {
  const others = [S2, S3].flatMap((session) =>
    ([-1, 0, 1] as const).map((hour) => ({ session, hour })),
  );
  const served: Known[] = ['yes', 'no', 'unknown'];
  const shapes = [
    ...others.map((second) => [second]),
    ...others.flatMap((second) => others.map((third) => [second, third])),
  ];
  for (const shape of shapes) {
    const plain = [{ session: S2, hour: 0 as const }, ...shape];
    // One session's writes are numbered in the order they were made.
    const numbered = plain.map((write, i) => ({
      ...write,
      n:
        1 +
        plain.filter(
          (o, j) =>
            o.session === write.session &&
            (o.hour < write.hour || (o.hour === write.hour && j < i)),
        ).length,
    }));
    const evidence = numbered.reduce<Known[][]>(
      (all) => all.flatMap((some) => served.map((one) => [...some, one])),
      [[]],
    );
    for (const each of evidence) {
      for (const names of [true, false]) {
        for (const version of ['same', 'other', 'none'] as const) {
          yield {
            writes: numbered.map((write, i) => ({ ...write, served: each[i] ?? 'no' })),
            names,
            version,
          };
        }
      }
    }
  }
}

const RULE = { vault: VAULT, note: BERTH.note };
const OLD = `sha256:${'1'.repeat(64)}`;

/** The records of one arrangement: the writes on lines 12, 13 and 14 of the plan. */
function recordsOf({ writes, names, version }: Arrangement, reversed: boolean): ValueInput {
  const hour = (h: number) => `2026-03-04T${String(9 + h).padStart(2, '0')}:00:00Z`;
  const lines = writes.map(({ session, n, hour: h }, i) => {
    const line = written(PLAN, `${session}.${String(n)}`, hour(h), { category: 'decision' });
    const lines: [number, number] = [12 + i, 12 + i];
    return { ...line, obs: { ...line.obs, loc: { ...loc(PLAN), lines } } };
  });
  // An older server may name no version at all, whatever the contract says.
  const seen = { same: { checksum: loc(PLAN).checksum }, other: { checksum: OLD }, none: {} };
  const from = (row: number | undefined) =>
    ({
      ...{ ...PLAN, ...seen[version] },
      ...(row === undefined ? {} : { lines: [row, row] }),
    }) as Link['from'];
  const links = writes.flatMap(({ served }, i): Link[] => [
    ...(names ? [{ ...link('relation', PLAN, BERTH, 'mentions'), from: from(12 + i) }] : []),
    ...(served === 'no'
      ? []
      : [{ ...link('evidence', PLAN, RULE), from: from(served === 'yes' ? 12 + i : undefined) }]),
  ]);
  const source = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
  const order = <T>(list: T[]) => (reversed ? [...list].reverse() : list);
  return inputOf({ lines: order([source, ...lines]), links: order(links) });
}

/**
 * The rule, said plainly. The line is its first writer's: each write that no other is known
 * to precede may be that one. Such a write cites the rule note when it was served the note
 * and names it, by edges that are known to leave its own line. The count needs every such
 * write to say yes, a definite no needs every one to say no.
 */
function reference({ writes, names, version }: Arrangement) {
  const sameVersion = version === 'same';
  const precedes = (a: Write, b: Write) => (a.session === b.session ? a.n < b.n : a.hour < b.hour);
  const firsts = writes.filter((w) => !writes.some((o) => o !== w && precedes(o, w)));
  const and = (...answers: Known[]): Known =>
    answers.includes('no') ? 'no' : answers.includes('unknown') ? 'unknown' : 'yes';
  const all = (answers: Known[]): Known =>
    answers.every((a) => a === 'yes') ? 'yes' : answers.every((a) => a === 'no') ? 'no' : 'unknown';
  // An edge in another version, in none that is named, or from no line, may be any writing's.
  const loose = writes.some((w) => (sameVersion ? w.served === 'unknown' : w.served !== 'no'));
  const served = (w: Write): Known =>
    sameVersion && w.served === 'yes' ? 'yes' : loose ? 'unknown' : 'no';
  const named: Known = !names ? 'no' : sameVersion ? 'yes' : 'unknown';
  const cited = all(firsts.map((w) => and(served(w), named)));
  if (cited === 'yes') return { reuse: 'complete 1 of 1', citations: 1, decisions: 1 };
  const none = { citations: 0, decisions: 0 };
  if (cited === 'unknown') return { reuse: 'partial 0 of 0', ...none };
  // Not cited. Served to every such write: a miss. Served to none: nothing, unless a
  // write names what no record shows it was served.
  const shown = all(firsts.map(served));
  if (shown === 'yes') return { reuse: 'complete 0 of 1', ...none };
  return {
    reuse: shown === 'no' && named === 'no' ? 'complete 0 of 0' : 'partial 0 of 0',
    ...none,
  };
}

describe('every arrangement of two or three writes of one line', () => {
  it('agrees with the plain rule, in both input orders, and never confirms more', () => {
    const wrong: unknown[] = [];
    let cases = 0;
    let confirmed = 0;
    for (const arrangement of arrangements()) {
      cases++;
      const want = reference(arrangement);
      const [forward, backward] = BOTH_ORDERS.map((reversed) =>
        measureValue(recordsOf(arrangement, reversed)).values.find((v) => v.id === 'reused'),
      );
      const { reuse, citations, decisions } = measured(recordsOf(arrangement, false));
      const got = { reuse, citations, decisions };
      confirmed += got.citations;
      if (
        JSON.stringify(got) !== JSON.stringify(want) ||
        JSON.stringify(forward) !== JSON.stringify(backward) ||
        got.citations > want.citations ||
        got.decisions > want.decisions
      ) {
        wrong.push({ arrangement, want, got });
      }
    }
    expect(wrong.slice(0, 3)).toEqual([]);
    // 6 shapes of two writes and 36 of three, each served or not or unknown, named or
    // not, in one version or two or none.
    expect(cases).toBe(6 * 9 * 6 + 36 * 27 * 6);
    expect(confirmed).toBeGreaterThan(100);
  });
});
