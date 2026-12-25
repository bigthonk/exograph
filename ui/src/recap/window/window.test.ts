import { describe, expect, it } from 'vitest';

import { ApiError, type ApiClient } from '../../api/client';
import type {
  Activity,
  ActivityWrite,
  Graph,
  GraphEdge,
  GraphNote,
  GetResult,
  Session,
} from '../../api/generated';
import { SESSION, fakeClient } from '../../test/fixtures';
import { loadWindow } from './index';

const session: Session = { ...SESSION, vaults: { read: ['eng'], write: [] } };
const last = Date.parse('2026-03-08T01:30:00-08:00');
const now = Date.parse('2026-03-08T13:30:00+02:00');
const options = { session, root: 'harbor', now };
const note = 'plans/quay.md';
const edge: GraphEdge = {
  kind: 'relation',
  name: 'supports',
  from: { vault: 'eng', note },
  to: { vault: 'eng', note: 'schedule.md' },
};

function write(id: string, time = now, actor = 'agent:finch'): ActivityWrite {
  return {
    t: new Date(time).toISOString(),
    write_id: id,
    vault: 'eng',
    note,
    author: {
      id: '1234abcd',
      kind: 'ai',
      actor,
      chain: [actor],
      owners: {},
      identity_trust: 'local',
      origin: 'record',
    },
    lines: [
      { line_id: id, category: 'decision', provenance: 'stated', text: 'Use the east berth.' },
    ],
  };
}

function graph(paths = [note], edges: GraphEdge[] = [], vault = 'eng'): Graph {
  const notes = paths.map((path): GraphNote => ({
    path,
    vault,
    title: 'Quay',
    lines: 2,
    valid_lines: 2,
    cites: false,
    anchored: false,
    prov: { stated: 2, inferred: 0, hunch: 0, none: 0 },
    kinds: { human: 0, ai: 2 },
    drifted: 0,
    superseded: 0,
    categories: ['decision'],
  }));
  return {
    vaults: [{ id: vault, notes: notes.length, folders: [{ path: '', notes }] }],
    edges,
    reefs: [],
    ticks: [],
    more: false,
  };
}

function pages(
  activity: (Activity | Error)[],
  graphs: (Graph | Error)[] = [graph()],
  viewer = session,
) {
  const client = fakeClient({}, viewer);
  client.get = (route, query) => {
    client.calls.push({ tool: route, args: query });
    const page = (route === 'activity' ? activity : graphs).shift();
    if (!page || page instanceof Error) return Promise.reject(page ?? new Error('Unexpected page'));
    return Promise.resolve(page as GetResult[typeof route]);
  };
  return client;
}

const empty = { writes: [], more: false };
async function visit(api: ApiClient = pages([empty]), viewer = session) {
  const result = await loadWindow(api, { ...options, session: viewer, now: last });
  if (!result.candidate) throw new Error('Expected a complete reading');
  return result.candidate;
}

describe('recap since the last acknowledgment', () => {
  it('orders tied writes across cursors, deduplicates and counts observations only once', async () => {
    const acknowledged = await visit();
    const a = write('a', now, 'agent:tern');
    const b = write('b');
    b.lines.push(...write('another').lines);
    const api = pages(
      [
        { writes: [b], more: true, cursor: 'opaque' },
        { writes: [b, a, { ...write('c', last + 1000), note: 'schedule.md' }], more: false },
      ],
      [graph([note, 'schedule.md'])],
    );
    const result = await loadWindow(api, { ...options, acknowledged });
    const query = {
      since: '2026-03-07T09:30:00.000Z',
      until: '2026-03-08T11:30:00.000Z',
      limit: 100,
    };
    expect(api.calls.slice(0, 2)).toEqual([
      { tool: 'activity', args: query },
      { tool: 'activity', args: { ...query, cursor: 'opaque' } },
    ]);
    expect(result.since).toBe(last);
    expect(result.changes.map((c) => c.kind)).toEqual(['write', 'write', 'write', 'note']);
    expect(result.changes[2]).toMatchObject({
      vault: 'eng',
      note,
      writeId: 'b',
      chain: ['agent:finch'],
      lineIds: ['b', 'another'],
      on: 'existing',
    });
    expect(result.contributors).toEqual(['agent:finch', 'agent:tern']);
    expect(result.counts).toMatchObject({
      writes: 3,
      newNotes: 1,
      newLinks: 0,
      observations: 4,
      appended: 3,
      contributors: 2,
    });
  });

  it('briefing-3: keeps interrupted coverage explicit, retries from the same cutoff', async () => {
    const acknowledged = await visit();
    const before = JSON.stringify(acknowledged);
    const first = { writes: [write('a')], more: true, cursor: 'next' };
    const api = pages(
      [first, new Error('offline'), first, { writes: [write('b')], more: false }],
      [graph(), graph()],
    );
    const request = { ...options, acknowledged };
    const partial = await loadWindow(api, request);
    expect(partial.changes).toHaveLength(1);
    expect(partial.counts).toMatchObject({ writes: null, appended: null, contributors: null });
    expect(partial.coverage.activity).toBe('unavailable');
    expect(partial.candidate).toBeNull();
    const retry = await loadWindow(api, request);
    expect(retry.counts.writes).toBe(2);
    expect(retry.candidate?.at).toBe(now);
    expect(JSON.stringify(acknowledged)).toBe(before);
  });

  it('withholds evidence if the connection is still down at the session check', async () => {
    const offline = new ApiError(0, 'network', 'offline');
    const api = pages([{ writes: [write('w')], more: true, cursor: 'next' }, offline], [offline]);
    api.session = () => Promise.reject(offline);
    await expect(loadWindow(api, options)).rejects.toBe(offline);
  });

  it('uses elapsed time across offsets, keeping late arrivals outside (last, now]', async () => {
    const known = write('known', last);
    const acknowledged = await visit(pages([{ writes: [known], more: false }]));
    const rows = [
      write('future', now + 1000),
      write('inside'),
      known,
      write('tied', last),
      write('delayed', last - 1000),
      write('too-old', last - 86_401_000),
    ];
    const result = await loadWindow(pages([{ writes: rows, more: false }]), {
      ...options,
      acknowledged,
    });
    expect(result.changes).toMatchObject([{ writeId: 'inside' }]);
    expect(result.late.map((w) => w.writeId)).toEqual(['delayed', 'tied']);
    expect(result.counts.writes).toBe(1);
    const next = await loadWindow(pages([{ writes: rows, more: false }]), {
      ...options,
      now: now + 1000,
      acknowledged: result.candidate,
    });
    expect(next.late).toEqual([]);
    expect(next.changes).toMatchObject([{ writeId: 'future' }]);
  });

  it('finds a relation-only change across graph pages and then a genuinely empty night', async () => {
    const acknowledged = await visit(pages([empty], [graph([note, 'schedule.md'])]));
    const first = graph([note], [edge, edge]);
    const second = graph(['schedule.md']);
    for (const page of [first, second]) for (const vault of page.vaults) vault.notes = 2;
    const api = pages([empty], [{ ...first, more: true, cursor: 'next' }, second]);
    const result = await loadWindow(api, { ...options, acknowledged });
    expect(api.calls.at(-1)).toEqual({ tool: 'graph', args: { vault: 'eng', cursor: 'next' } });
    expect(result.changes).toMatchObject([{ kind: 'link', at: now, vault: 'eng', note, edge }]);
    expect(result.counts).toMatchObject({ writes: 0, newNotes: 0, newLinks: 1 });
    const quiet = await loadWindow(pages([empty], [graph([note, 'schedule.md'], [edge])]), {
      ...options,
      now: now + 86_400_000,
      acknowledged: result.candidate,
    });
    expect(quiet.changes).toEqual([]);
    expect(quiet.counts).toEqual({
      writes: 0,
      contributors: 0,
      observations: 0,
      appended: 0,
      newNotes: 0,
      newLinks: 0,
    });
  });

  it('keeps note citations and repository anchors as distinct evidence', async () => {
    const citation: GraphEdge = { kind: 'citation', from: edge.from, to: edge.to };
    const anchor: GraphEdge = { kind: 'anchor', from: edge.from, to: { repo: 'harbor' } };
    const paths = [note, 'schedule.md'];
    const acknowledged = await visit(pages([empty], [graph(paths)]));
    const api = pages([empty], [graph(paths, [citation, anchor])]);
    const result = await loadWindow(api, { ...options, acknowledged });
    expect(result.counts.newLinks).toBe(2);
    expect(result.changes).toMatchObject([
      { kind: 'link', edge: anchor },
      { kind: 'link', edge: citation },
    ]);
    expect(result.candidate).not.toBeNull();
  });

  it('starts with a rolling day and never treats a newly read folder as growth', async () => {
    const first = await loadWindow(
      pages([{ writes: [write('recent'), write('boundary', now - 86_400_000)], more: false }]),
      options,
    );
    expect(first.since).toBe(now - 86_400_000);
    expect(first.coverage.baseline).toBe('first-visit');
    expect(first.counts).toMatchObject({
      writes: 1,
      appended: null,
      newNotes: null,
      newLinks: null,
    });
    expect(first.changes).toMatchObject([{ on: 'unknown' }]);
    const incomplete = graph();
    for (const vault of incomplete.vaults) vault.notes = 2;
    const part = await loadWindow(pages([empty], [incomplete]), {
      ...options,
      acknowledged: await visit(),
    });
    expect(part.candidate).toBeNull();
    expect(part.coverage.graph).toBe('incomplete');
    const whole = await loadWindow(pages([empty], [graph([note, 'other/old.md'])]), {
      ...options,
      acknowledged: part.candidate,
    });
    expect(whole.counts.newNotes).toBeNull();
    expect(whole.changes).toEqual([]);
  });

  it('separates identical write IDs by vault, then drops a denied vault including its references', async () => {
    const shared = { ...write('w'), vault: 'shared', note: 'private.md' };
    const log = { writes: [write('w'), shared], more: false };
    const both = { ...options, session: SESSION };
    const full = await loadWindow(
      pages([log], [graph(), graph(['private.md'], [], 'shared')], SESSION),
      both,
    );
    expect(full.counts.writes).toBe(2);
    expect(full.counts.contributors).toBe(1);
    const denied = new ApiError(404, 'not_found', 'private.md');
    const result = await loadWindow(pages([log], [graph(), denied], SESSION), both);
    expect(result.changes).toHaveLength(1);
    expect(result.counts.writes).toBeNull();
    expect(result.coverage.graph).toBe('denied');
    expect(result.coverage.activity).toBe('denied');
    expect(result.candidate).toBeNull();
    expect(JSON.stringify(result)).not.toContain('private.md');
    const fewer = await loadWindow(pages([log]), { ...options, acknowledged: full.candidate });
    expect(fewer.coverage.baseline).toBe('scope-changed');
    expect(JSON.stringify(fewer)).not.toContain('private.md');
  });

  it('keeps the cutoff across grants and revocations but drops the structural comparison', async () => {
    const acknowledged = await visit();
    const then = last + 3 * 86_400_000;
    const older = write('tuesday', last + 86_400_000);
    const newlyVisible = { ...write('before-grant', last), vault: 'shared' };
    const shared = { ...write('shared-write', then), vault: 'shared' };
    const api = pages(
      [{ writes: [shared, older, newlyVisible], more: false }],
      [graph(), graph(['old.md'], [], 'shared')],
      SESSION,
    );
    const grant = await loadWindow(api, { ...options, session: SESSION, now: then, acknowledged });
    expect(grant.since).toBe(last);
    expect(grant.changes).toMatchObject([{ writeId: 'tuesday' }, { writeId: 'shared-write' }]);
    expect(grant.counts.newNotes).toBeNull();
    expect(grant.late).toEqual([]);
    const revoke = await loadWindow(pages([empty]), {
      ...options,
      now: then + 1000,
      acknowledged: grant.candidate,
    });
    expect(revoke.since).toBe(then);
    expect(revoke.coverage.baseline).toBe('scope-changed');
    expect(JSON.stringify(revoke)).not.toContain('shared');
  });

  it('can finish a larger scan on explicit retry without skipping any pages', async () => {
    const request = { ...options, acknowledged: await visit(), session: SESSION };
    const data = () =>
      pages(
        [
          { writes: [write('one')], more: true, cursor: 'next' },
          { writes: [write('two')], more: false },
        ],
        [graph(), graph([], [], 'shared')],
        SESSION,
      );
    const partial = await loadWindow(data(), { ...request, activityPages: 1, graphPages: 1 });
    expect(partial.coverage).toMatchObject({ activity: 'budget', graph: 'budget' });
    expect(partial.candidate).toBeNull();
    const complete = await loadWindow(data(), { ...request, activityPages: 2, graphPages: 2 });
    expect(complete.counts.writes).toBe(2);
    expect(complete.candidate?.at).toBe(now);
    await expect(loadWindow(data(), { ...request, graphPages: Infinity })).rejects.toThrow(
      RangeError,
    );
  });

  it('distinguishes cursor expiry from access loss and keeps a denial across later errors', async () => {
    const expired = new ApiError(410, 'cursor_expired', 'stale');
    const stale = await loadWindow(pages([empty], [expired]), options);
    expect(stale.coverage.graph).toBe('cursor');
    const denied = new ApiError(404, 'not_found', 'not found');
    const mixed = await loadWindow(pages([empty], [denied, expired], SESSION), {
      ...options,
      session: SESSION,
    });
    expect(mixed.coverage.graph).toBe('denied');
  });

  it('isolates viewers and roots and refuses a changed session or canceled read', async () => {
    const acknowledged = await visit();
    const other = { ...session, caller: { ...session.caller, actor: 'person:bea' } };
    for (const request of [
      { ...options, session: other },
      { ...options, root: 'other' },
    ]) {
      const result = await loadWindow(pages([empty], [graph([])], request.session), {
        ...request,
        acknowledged,
      });
      expect(result.coverage.baseline).toBe('first-visit');
      expect(result.since).toBe(now - 86_400_000);
      expect(result.counts.newNotes).toBeNull();
    }
    await expect(loadWindow(pages([empty], [graph()], other), options)).rejects.toThrow(
      /viewer changed/,
    );
    await expect(
      loadWindow(pages([empty]), { ...options, signal: AbortSignal.abort() }),
    ).rejects.toThrow();
  });

  it('stops at missing, repeated and endless cursors, and marks shortened pages', async () => {
    const more = { ...empty, more: true, cursor: 'same' };
    const endless = Array.from({ length: 25 }, (_, i) => ({ ...more, cursor: String(i) }));
    for (const [log, status] of [
      [[{ ...empty, more: true }], 'cursor'],
      [[more, more], 'cursor'],
      [endless, 'budget'],
      [[{ ...empty, cut: true }], 'cut'],
    ] as [Activity[], string][]) {
      const result = await loadWindow(pages(log), options);
      expect(result.coverage.activity).toBe(status);
      expect(result.counts.observations).toBeNull();
      expect(result.candidate).toBeNull();
    }
    expect(endless).toHaveLength(5);
  });

  it('keeps older Activity on a persistent graph cut, which a fresh start cannot fix', async () => {
    const day = 86_400_000;
    const end = last + 3 * day;
    const data = () =>
      pages(
        [{ writes: [write('early', last + day)], more: false }],
        [{ ...graph(), cut: true, more: true, cursor: 'more' }, new Error('offline')],
      );
    const acknowledged = await visit();
    const saved = await loadWindow(data(), { ...options, now: end, acknowledged });
    const fresh = await loadWindow(data(), { ...options, now: end, acknowledged: null });
    expect(saved.changes).toMatchObject([{ writeId: 'early' }]);
    expect(fresh.changes).toEqual([]);
    for (const result of [saved, fresh]) {
      expect(result.coverage).toMatchObject({ activity: 'complete', graph: 'cut' });
      expect(result.counts.newNotes).toBeNull();
      expect(result.candidate).toBeNull();
    }
  });

  it('rejects revoked credentials during paging and a clock behind the acknowledgment', async () => {
    const refused = new ApiError(401, 'refused', 'unauthorized');
    const api = pages([{ writes: [write('w')], more: true, cursor: 'more' }, refused]);
    await expect(loadWindow(api, options)).rejects.toBe(refused);
    await expect(
      loadWindow(pages([empty]), { ...options, acknowledged: await visit(), now: last - 1 }),
    ).rejects.toThrow(RangeError);
  });

  it('marks missing evidence even if only a nested object was shortened', async () => {
    const w = write('w');
    const shortened: ActivityWrite[] = [
      { ...w, cut: true },
      { ...w, author: { ...w.author, cut: true } },
      { ...w, lines: w.lines.map((line) => ({ ...line, cut: true })) },
    ];
    for (const row of shortened) {
      const result = await loadWindow(pages([{ writes: [row], more: false }]), options);
      expect(result.coverage.activity).toBe('incomplete');
      expect(result.counts.observations).toBeNull();
      expect(result.candidate).toBeNull();
    }
  });

  it('does not infer growth from a cut or interrupted listing or zeros from missing lines', async () => {
    const acknowledged = await visit();
    for (const responses of [
      [{ ...graph(['else.md']), cut: true as const }],
      [{ ...graph(['else.md']), more: true, cursor: 'next' }, new Error('offline')],
      [graph([note], [{ ...edge, to: { vault: 'hidden', note: 'secret.md' } }])],
    ]) {
      const result = await loadWindow(
        pages([{ writes: [{ ...write('w'), lines: [] }], more: false }], responses),
        { ...options, acknowledged },
      );
      expect(result.counts).toMatchObject({
        writes: 1,
        observations: null,
        appended: null,
        newLinks: null,
        newNotes: null,
      });
      expect(result.changes).toHaveLength(1);
      expect(result.candidate).toBeNull();
      expect(JSON.stringify(result)).not.toContain('secret.md');
    }
  });
});
