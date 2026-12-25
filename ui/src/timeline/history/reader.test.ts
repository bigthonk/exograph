// The reader's budget, its cancelled loads, what it keeps, and the ways a vault can be
// only partly known.

import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import { noteKey } from '../../atlas/layout';
import { compareFrames } from './compare';
import { sampleDays, skippedBefore } from './days';
import { HistoryReader } from './reader';
import { daysFrom, linksOf, notesOf, on, readerFor, textOf, YEAR } from './testing';
import { SyntheticServer, type SyntheticLink, type SyntheticNote } from './synthetic';
import type { HistoryRequest } from './types';

afterEach(() => {
  vi.useRealTimers();
});

const dated = (path: string, day: string): SyntheticNote => ({
  path,
  lines: [{ id: path, written: day, date: day }],
});
/** A note written every third day of the year. */
const BUSY = daysFrom('2026-01-02', 120, 3).map((day) => dated(`log/${day}.md`, day));
const ENG = { scope: { vaults: ['eng'] }, ...YEAR };
const TIMES = ['effective', 'knowledge'] as const;
const held = () => {
  let release = () => {};
  const until = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { until, release };
};

/** Runs `act` once, before the first answer after `calls` requests were made. */
function once(server: SyntheticServer, calls: number, act: () => void) {
  let done = false;
  server.onCall = () => {
    if (done || server.calls.length < calls) return;
    done = true;
    act();
  };
}

describe('the days sampled', () => {
  it('are the days of change, or every so many of them', () => {
    const days = daysFrom('2026-01-02', 100);
    expect(sampleDays('2026-01-01', '2026-12-31', days.slice(0, 2), 5)).toEqual([
      '2026-01-01',
      '2026-01-02',
      '2026-01-03',
      '2026-12-31',
    ]);
    const some = sampleDays('2026-01-01', '2026-12-31', days, 11);
    expect(some).toHaveLength(11);
    expect(new Set(some).size).toBe(11);
    const skipped = skippedBefore(some, days);
    expect(skipped.reduce((a, b) => a + b, 0)).toBe(100 - 9);
    expect(Math.max(...skipped) - Math.min(...skipped.slice(1))).toBeLessThanOrEqual(1);
    expect(sampleDays('2026-01-01', '2026-12-31', days, 1)).toEqual(['2026-12-31']);
    expect(sampleDays('2026-01-01', '2026-01-01', days, 9)).toEqual(['2026-01-01']);
  });
});

describe('a year with a fixed request ceiling', () => {
  it('samples fewer days by effect, each of them whole', async () => {
    const server = new SyntheticServer({ eng: BUSY });
    const history = await readerFor(server, ['eng']).load({
      ...ENG,
      time: 'effective',
      maxFrames: 50,
      maxRequests: 12,
    });
    expect(server.calls.length).toBeLessThanOrEqual(12);
    expect(history.requests).toEqual({ sent: server.calls.length, max: 12 });
    expect(server.peak).toBeLessThanOrEqual(4);
    // One request lists the vault; the first of January is before its first date.
    expect(history.frames).toHaveLength(11);
    expect(history.frames.every((f) => f.state === 'whole')).toBe(true);
    expect(history.changes).toEqual({ days: 120, known: true });
    expect(history.frames.reduce((n, f) => n + f.skipped, 0)).toBe(120 - 9);
    // Each frame holds what its own day holds, not what the days around it do.
    for (const { day, nodes } of history.frames) {
      expect(nodes).toHaveLength(BUSY.filter((n) => n.path <= `log/${day}.md`).length);
    }
  });

  it('reads as many notes as it may by stamp, and says that the rest are not known', async () => {
    const server = new SyntheticServer({ eng: BUSY });
    const history = await readerFor(server, ['eng']).load({
      ...ENG,
      time: 'knowledge',
      maxRequests: 41,
    });
    expect(server.calls.length).toBeLessThanOrEqual(41);
    const last = on(history.frames, '2026-12-31');
    expect(last.state).toBe('part');
    expect(last.nodes).toHaveLength(39);
    expect(last.coverage[0]).toMatchObject({ gaps: ['budget'], total: 120, answered: 39 });
    expect(last.absent.get(noteKey('eng', BUSY[100]?.path ?? ''))).toBe('budget');
    expect(history.changes.known).toBe(false);
  });

  const long = (count: number, links: number) =>
    ['a.md', 'b.md'].map((path) => ({
      path,
      lines: Array.from({ length: count }, (_, i) => ({
        id: `${path}${String(i)}`,
        written: '2026-02-02',
        date: '2026-02-02',
        links: Array.from({ length: links }, (_, n) => ({ repo: `r${String(n)}` })),
      })),
    }));
  it.each([
    ['many notes', { eng: BUSY }, 70, 122],
    ['long notes', { eng: long(401, 0) }, 4, 6],
    ['many links', { eng: long(1, 201) }, 5, 8],
    ['two vaults', { eng: long(1, 0), ops: long(1, 0) }, 5, 8],
  ] as const)(
    'says each time what a ceiling left unread by stamp, and a higher one reads it all: %s',
    async (_, vaults, short, enough) => {
      const reader = readerFor(new SyntheticServer(vaults), Object.keys(vaults));
      const last = async (maxRequests: number) => {
        const scope = { vaults: Object.keys(vaults) };
        const request: HistoryRequest = { ...ENG, scope, time: 'knowledge', maxRequests };
        const history = await reader.load(request);
        expect(history.requests.sent).toBeLessThanOrEqual(maxRequests);
        return { known: history.changes.known, frame: on(history.frames, '2026-12-31') };
      };
      for (let i = 0; i < 3; i += 1) {
        const { frame } = await last(short);
        expect(frame.state).not.toBe('whole');
        expect(new Set(frame.coverage.flatMap((c) => c.gaps))).toEqual(new Set(['budget']));
        const unread = [...frame.absent.values(), ...frame.linksUnread.values()];
        expect(new Set(unread)).toEqual(new Set(['budget']));
      }
      const { frame, known } = await last(enough);
      expect(known).toBe(true);
      expect(frame).toMatchObject({ state: 'whole', absent: new Map(), linksUnread: new Map() });
    },
  );

  it('takes any number of frames for as many as there are days of change', async () => {
    const server = new SyntheticServer({ eng: BUSY });
    const most = { ...ENG, time: 'effective' as const, maxFrames: Number.MAX_SAFE_INTEGER };
    const none = await readerFor(server, ['eng']).load({ ...most, maxRequests: 1 });
    expect(none.frames).toHaveLength(1);
    const all = await readerFor(server, ['eng']).load({ ...most, maxRequests: 1000 });
    expect(all.frames).toHaveLength(BUSY.length + 2);
  });

  it('has no frame it could not ask for', async () => {
    const server = new SyntheticServer({ eng: BUSY });
    const { frames } = await readerFor(server, ['eng']).load({
      ...ENG,
      time: 'effective',
      maxRequests: 1,
    });
    expect(server.calls).toHaveLength(1);
    expect(frames).toMatchObject([
      { day: '2026-12-31', state: 'missing', nodes: [], edges: [], sourceDates: [] },
    ]);
    expect(frames[0]?.coverage[0]?.gaps).toEqual(['budget']);
  });
});

describe('a load that is superseded', () => {
  it('is cancelled, and its late answers are kept nowhere', async () => {
    const server = new SyntheticServer({ eng: BUSY, ops: [dated('b.md', '2026-02-02')] });
    const reader = readerFor(server, ['eng', 'ops']);
    const gate = held();
    server.onCall = (call) => (call.route === 'graph' && call.query.as_of ? gate.until : null);
    const first = reader.load({ ...ENG, time: 'effective' });
    const ended = expect(first).rejects.toMatchObject({ name: 'AbortError' });
    await vi.waitFor(() => {
      expect(server.calls).toHaveLength(5);
    });
    server.onCall = () => null;
    const second = await reader.load({ ...ENG, scope: { vaults: ['ops'] }, time: 'effective' });
    await ended;
    gate.release();
    expect(server.cancelled).toBe(4);
    // Nothing more was asked for the first load.
    expect(server.calls.filter((c) => c.route === 'graph' && c.query.vault === 'eng')).toHaveLength(
      5,
    );
    expect(notesOf(on(second.frames, '2026-02-02'))).toEqual(['b.md 1/1']);
  });

  it('ends when its own signal stops', async () => {
    const reader = readerFor(new SyntheticServer({ eng: BUSY }), ['eng']);
    const controller = new AbortController();
    const load = reader.load({ ...ENG, time: 'knowledge' }, { signal: controller.signal });
    controller.abort();
    await expect(load).rejects.toMatchObject({ name: 'AbortError' });
    await expect(
      reader.load({ ...ENG, time: 'knowledge' }, { signal: controller.signal }),
    ).rejects.toMatchObject({ name: 'AbortError' });
  });
});

describe('what a reader keeps', () => {
  const request: HistoryRequest = { ...ENG, time: 'effective' };
  const world = { eng: [dated('a/a.md', '2026-02-02'), dated('b/b.md', '2026-03-03')] };

  it.each(TIMES)('is asked for again only by its first listing, by %s', async (time) => {
    const server = new SyntheticServer(world);
    const reader = readerFor(server, ['eng']);
    const first = await reader.load({ ...request, time });
    const sent = server.calls.length;
    const again = await reader.load({ ...request, time });
    expect(server.calls).toHaveLength(sent + 1);
    expect(again.frames).toEqual(first.frames);
  });

  it('is of its own viewer', async () => {
    const server = new SyntheticServer(world);
    await readerFor(server, ['eng']).load(request);
    const sent = server.calls.length;
    const other = await readerFor(server, ['ops']).load(request);
    // Not even asked for: the session of this viewer does not list the vault.
    expect(server.calls).toHaveLength(sent);
    expect(other.places.size).toBe(0);
    expect(other.frames.every((f) => f.state === 'missing')).toBe(true);
    expect(other.frames[0]?.coverage[0]?.gaps).toEqual(['access']);
  });

  it('is of its own scope', async () => {
    const server = new SyntheticServer(world);
    const reader = readerFor(server, ['eng']);
    await reader.load(request);
    const { frames, changes } = await reader.load({
      ...request,
      scope: { vaults: ['eng'], folder: 'b' },
    });
    expect(notesOf(on(frames, '2026-12-31'))).toEqual(['b/b.md 1/1']);
    expect(changes.days).toBe(1);
    expect(server.calls.at(-1)).toMatchObject({ query: { folder: 'b' } });
  });

  it('goes when the vault changed, after a minute, and when it is told to', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    const server = new SyntheticServer(world);
    const reader = readerFor(server, ['eng']);
    const cost = async () => {
      const before = server.calls.length;
      await reader.load(request);
      return server.calls.length - before;
    };
    const whole = await cost();
    expect(await cost()).toBe(1);
    server.edit({ eng: [...world.eng, dated('c.md', '2026-04-04')] });
    expect(await cost()).toBe(whole + 1);
    expect(await cost()).toBe(1);
    vi.setSystemTime(Date.now() + 60_000);
    expect(await cost()).toBe(whole + 1);
    reader.forget();
    expect(await cost()).toBe(whole + 1);
  });

  it('is never mixed with days asked for now', async () => {
    const eng = (start: string): SyntheticNote[] => [
      { path: 'a.md', lines: [{ id: 'a', date: start }] },
      {
        path: 'b.md',
        lines: [
          { id: 'b1', date: '2026-02-01' },
          { id: 'b2', date: '2026-03-01' },
        ],
      },
    ];
    const server = new SyntheticServer({ eng: eng('2026-03-01') });
    const reader = readerFor(server, ['eng']);
    const load = (from: string, to: string) => reader.load({ ...request, from, to });
    await load('2026-02-15', '2026-02-15');
    // The listing is the same after this: same counts, same days.
    server.edit({ eng: eng('2026-02-01') });
    const { frames } = await load('2026-02-14', '2026-02-15');
    expect(frames.map(notesOf)).toEqual([
      ['a.md 1/1', 'b.md 1/1'],
      ['a.md 1/1', 'b.md 1/1'],
    ]);
  });

  // What was written on 1 January and on 1 March changes places, and the listing stays as it
  // was: it has dates of effect and counts, and no stamps.
  const swapped = [
    ['notes', ['eng', 'eng'], 3, undefined],
    ['vaults', ['eng', 'ops'], 5, undefined],
    ['notes, one with its links unread', ['eng', 'eng'], 4, [{ repo: 'r' }]],
  ] as const;
  it.each(swapped)(
    'is never one part of a scope, to be put together with another: two %s',
    async (_, [first, second], short, links) => {
      const vaults = (a: string, b: string) => {
        const note = (path: string, written: string, linked = false): SyntheticNote => ({
          path,
          lines: [{ id: path, written, date: '2026-01-01', ...(linked && links ? { links } : {}) }],
        });
        const [one, two] = [note('a.md', a), note('b.md', b, true)];
        return first === second ? { [first]: [one, two] } : { [first]: [one], [second]: [two] };
      };
      const names = [...new Set([first, second])];
      const server = new SyntheticServer(vaults('2026-01-01', '2026-03-01'));
      const reader = readerFor(server, names);
      const wanted: HistoryRequest = {
        ...request,
        scope: { vaults: names },
        time: 'knowledge',
        from: '2026-01-01',
        to: '2026-02-15',
      };
      const before = await reader.load({ ...wanted, maxRequests: short });
      expect(notesOf(on(before.frames, '2026-02-15'))).toEqual(['a.md 1/1']);
      expect(on(before.frames, '2026-02-15').state).toBe('part');
      server.edit(vaults('2026-03-01', '2026-01-01'));
      // Again with too few: the first note is of March now, and is not shown as it was.
      const retry = await reader.load({ ...wanted, maxRequests: short });
      expect(on(retry.frames, '2026-02-15').nodes.map((n) => n.path)).not.toContain('a.md');
      const after = await reader.load({ ...wanted, maxRequests: 120 });
      const fresh = await readerFor(server, names).load({ ...wanted, maxRequests: 120 });
      expect(after).toEqual(fresh);
      expect(notesOf(on(after.frames, '2026-02-15'))).toEqual(['b.md 1/1']);
    },
  );

  it('is not used by stamp when some notes were not listed', async () => {
    // Every note that was listed is read: only the first has a line. The last is past the page.
    const eng = Array.from({ length: 201 }, (_, i): SyntheticNote => {
      const path = `n${String(i).padStart(3, '0')}.md`;
      return i === 0 ? dated(path, '2026-02-02') : { path, lines: [] };
    });
    const reader = readerFor(new SyntheticServer({ eng }), ['eng']);
    const wanted: HistoryRequest = { ...request, time: 'knowledge', maxRequests: 4 };
    const first = await reader.load(wanted);
    expect(on(first.frames, '2026-12-31').coverage[0]).toMatchObject({
      gaps: ['pages'],
      listed: 200,
      total: 201,
      answered: 200,
    });
    expect(first.requests.sent).toBe(2);
    expect((await reader.load(wanted)).requests.sent).toBe(2);
  });

  it('is of the last load of each reading of time', async () => {
    const server = new SyntheticServer(world);
    const reader = readerFor(server, ['eng']);
    const cost = async (day: string, time: HistoryRequest['time'] = 'effective') => {
      const { requests } = await reader.load({ ...request, from: day, to: day, time });
      return requests.sent;
    };
    const first = await cost('2026-02-10');
    expect(await cost('2026-02-10')).toBe(1);
    await cost('2026-03-10');
    expect(await cost('2026-02-10')).toBe(first);
    await cost('2026-02-10', 'knowledge');
    expect(await cost('2026-02-10')).toBe(1);
    expect(await cost('2026-02-10', 'knowledge')).toBe(1);
  });

  it('is dropped by a load that saw the vault change', async () => {
    const server = new SyntheticServer(world);
    const reader = readerFor(server, ['eng']);
    once(server, 2, () => {
      server.edit({ eng: world.eng.slice(1) });
    });
    const away = await reader.load(request);
    expect(on(away.frames, '2026-12-31').absent.get(noteKey('eng', 'a/a.md'))).toBe('removed');
    expect(away.changes.known).toBe(false);
    // The note is back as it was, and so is the listing.
    server.onCall = () => undefined;
    server.edit(world);
    const back = await reader.load(request);
    expect(notesOf(on(back.frames, '2026-12-31'))).toEqual(['a/a.md 1/1', 'b/b.md 1/1']);
  });

  it('is not put back by a load that was under way when it was dropped', async () => {
    const server = new SyntheticServer(world);
    const reader = readerFor(server, ['eng']);
    once(server, 3, () => {
      reader.forget();
    });
    await reader.load(request);
    const sent = server.calls.length;
    await reader.load(request);
    expect(server.calls.length - sent).toBeGreaterThan(1);
  });

  it.each(TIMES)(
    'holds no link into a vault that closed since, when the listing lacks links, by %s',
    async (time) => {
      const links = [{ note: 'sources/private.md', vault: 'ops' }];
      const line = { id: 'a', written: '2026-02-02', date: '2026-02-02', links };
      const server = new SyntheticServer({ eng: [{ path: 'a.md', lines: [line] }], ops: [] });
      // The listing at the start does not fit; that of a day does.
      server.rewrite = (graph, query) => (query.as_of ? graph : { ...graph, edges: [], cut: true });
      const reader = readerFor(server, ['eng', 'ops']);
      const before = await reader.load({ ...request, time });
      expect(textOf(before)).toContain('private');
      server.closed.add('ops');
      expect(textOf(await reader.load({ ...request, time }))).not.toContain('private');
    },
  );

  it.each(TIMES)('holds no link that was written since its listing, by %s', async (time) => {
    const line = { id: 'a', written: '2026-02-02', date: '2026-02-02' };
    const known = { note: 'sources/s.md' };
    const eng = (...links: SyntheticLink[]) => [{ path: 'a.md', lines: [{ ...line, links }] }];
    const server = new SyntheticServer({ eng: eng(known), ops: [] });
    once(server, 2, () => {
      server.edit({ eng: eng(known, { note: 'sources/private.md', vault: 'ops' }), ops: [] });
    });
    const reader = readerFor(server, ['eng', 'ops']);
    const during = await reader.load({ ...request, time });
    expect(on(during.frames, '2026-12-31').coverage[0]?.gaps).toEqual(['changed']);
    expect(during.changes.known).toBe(false);
    // The server hides the new link now, so its listing is the first one again.
    server.closed.add('ops');
    const after = await reader.load({ ...request, time });
    expect(textOf(after)).not.toContain('private');
    expect(linksOf(on(after.frames, '2026-12-31').edges)).toEqual(['a citation s']);
  });

  it('goes with the access to the vault', async () => {
    const server = new SyntheticServer(world);
    const reader = readerFor(server, ['eng']);
    const open = await reader.load(request);
    server.closed.add('eng');
    const shut = await reader.load(request);
    expect(shut.places.size).toBe(0);
    expect(textOf(shut)).not.toContain('a.md');
    expect(shut.frames.map((f) => f.state)).toEqual(['missing', 'missing']);
    server.closed.clear();
    const sent = server.calls.length;
    await reader.load(request);
    expect(server.calls.length - sent).toBeGreaterThan(1);
    // Lost to view, not removed.
    const [before, after] = [on(open.frames, '2026-12-31'), on(shut.frames, '2026-12-31')];
    expect(compareFrames(before, after).nodes).toMatchObject({
      ended: [],
      removed: [],
      unknown: [{ why: 'access' }, { why: 'access' }],
    });
  });
});

describe('a vault that is only partly known', () => {
  const request: HistoryRequest = { ...ENG, time: 'effective' };

  it.each(TIMES)(
    'closes for the whole history when access ends on the way, by %s',
    async (time) => {
      const server = new SyntheticServer({
        eng: BUSY.slice(0, 9),
        ops: [dated('o.md', '2026-02-02')],
      });
      once(server, 10, () => {
        server.closed.add('eng');
      });
      const { frames, places } = await readerFor(server, ['eng', 'ops']).load({
        ...request,
        time,
        scope: { vaults: ['eng', 'ops'] },
      });
      expect(frames.flatMap((f) => f.nodes).filter((n) => n.vault === 'eng')).toEqual([]);
      expect([...places.keys()]).toEqual([noteKey('ops', 'o.md')]);
      for (const { state, coverage } of frames) {
        expect(state).toBe('part');
        expect(coverage).toMatchObject([{ state: 'none', gaps: ['access'] }, { state: 'whole' }]);
      }
    },
  );

  it.each(TIMES)(
    'tells a note removed on the way from one it did not read, by %s',
    async (time) => {
      const notes = [dated('a.md', '2026-02-02'), dated('b.md', '2026-02-02')];
      const server = new SyntheticServer({ eng: notes });
      once(server, 2, () => {
        server.edit({ eng: notes.slice(0, 1) });
      });
      const { frames } = await readerFor(server, ['eng']).load({ ...request, time });
      const last = on(frames, '2026-12-31');
      expect(notesOf(last)).toEqual(['a.md 1/1']);
      expect(last.absent.get(noteKey('eng', 'b.md'))).toBe('removed');
      expect(last.coverage[0]?.gaps).toEqual(['changed']);
    },
  );

  it('does not give away when a vault changed that closed on the way', async () => {
    const eng = [dated('a.md', '2026-05-17')];
    const server = new SyntheticServer({ eng, ops: [dated('o.md', '2026-02-02')] });
    server.onCall = (call) => {
      if (call.route === 'graph' && call.query.as_of) server.closed.add('eng');
    };
    const { frames, changes } = await readerFor(server, ['eng', 'ops']).load({
      ...request,
      scope: { vaults: ['eng', 'ops'] },
    });
    expect(frames.map((f) => f.day)).toEqual(['2026-01-01', '2026-12-31']);
    expect(changes).toEqual({ days: 1, known: false });
  });

  it.each(TIMES)('drops links into a vault that closed on the way, by %s', async (time) => {
    const links = ['sources/private.md', 'plan.md'].map((note) => ({ note, vault: 'ops' }));
    const line = { id: 'a', written: '2026-02-02', date: '2026-02-02', links };
    const citing = {
      path: 'a.md',
      lines: [line],
      relations: [{ name: 'see', note: 'plan.md', vault: 'ops' }],
    };
    const scope = { vaults: ['eng', 'ops'] };
    const server = new SyntheticServer({ eng: [citing], ops: [dated('plan.md', '2026-02-02')] });
    // The other vault's answers come once everything of this one is in.
    server.onCall = async (call) => {
      const vault = call.route === 'graph' ? call.query.vault : call.args.vault;
      const first = call.route === 'graph' && !call.query.as_of;
      if (vault !== 'ops' || (first && !server.closed.has('ops') && server.calls.length < 3))
        return;
      await new Promise((resolve) => setTimeout(resolve, 20));
      server.closed.add('ops');
    };
    const history = await readerFor(server, ['eng', 'ops']).load({
      ...request,
      time,
      scope: { vaults: ['eng', 'ops'] },
    });
    const last = on(history.frames, '2026-12-31');
    expect(notesOf(last)).toEqual(['a.md 1/1']);
    expect(last.coverage[1]).toMatchObject({ state: 'none', gaps: ['access'] });
    expect(textOf(history)).not.toMatch(/private|plan/);
    // The link did not end: that vault can no longer say.
    const open = new SyntheticServer({ eng: [citing], ops: [dated('plan.md', '2026-02-02')] });
    const whole = await readerFor(open, ['eng', 'ops']).load({ ...request, time, scope });
    const { edges } = compareFrames(on(whole.frames, '2026-12-31'), last);
    expect(edges.ended).toEqual([]);
    expect(edges.unknown.length).toBeGreaterThan(0);
    expect(edges.unknown.every((u) => u.side === 'after' && u.why === 'access')).toBe(true);
  });

  it.each([8, 9, 120])(
    'shows the same days whenever a vault changed that closed on the way: %i requests',
    async (maxRequests) => {
      const eng = [dated('a.md', '2026-02-01'), dated('b.md', '2026-02-03')];
      const daysWith = async (secret: string) => {
        const server = new SyntheticServer({ eng, ops: [dated('o.md', secret)] });
        server.onCall = (call) => {
          if (call.route === 'graph' && call.query.as_of) server.closed.add('ops');
        };
        const reader = readerFor(server, ['eng', 'ops']);
        const load = () =>
          reader.load({
            ...request,
            maxFrames: 3,
            maxRequests,
            scope: { vaults: ['eng', 'ops'] },
          });
        const { frames, changes } = await load();
        expect(changes.days).toBe(2);
        expect(frames.map((f) => f.coverage[0]?.state)).toEqual(['whole', 'whole']);
        // The other vault's days are there again once this one is closed from the start.
        expect((await load()).frames).toHaveLength(3);
        return frames.map((f) => [f.day, f.skipped]);
      };
      const days = await daysWith('2026-02-02');
      expect(days).toEqual([
        ['2026-01-01', 0],
        ['2026-12-31', 2],
      ]);
      expect(await daysWith('2026-02-04')).toEqual(days);
    },
  );

  it('shows no link into a vault it could not ask about again, by stamp', async () => {
    const links = [{ note: 'sources/private.md', vault: 'ops' }];
    const line = { id: 'a', written: '2026-02-02', date: '2026-02-02', links };
    const server = new SyntheticServer({
      eng: [{ path: 'a.md', lines: [line] }],
      ops: [dated('plan.md', '2026-02-02')],
    });
    server.onCall = async (call) => {
      if (call.route === 'graph' && server.calls.length > 2)
        throw new ApiError(503, 'refused', 'busy');
      if (call.route !== 'read' || call.args.vault !== 'ops') return;
      await new Promise((resolve) => setTimeout(resolve, 20));
      server.closed.add('ops');
    };
    const history = await readerFor(server, ['eng', 'ops']).load({
      ...request,
      time: 'knowledge',
      scope: { vaults: ['eng', 'ops'] },
    });
    const last = on(history.frames, '2026-12-31');
    expect(notesOf(last)).toEqual(['a.md 1/1']);
    expect(last.coverage[1]).toMatchObject({ state: 'none', gaps: ['busy'] });
    expect(textOf(history)).not.toMatch(/private|plan/);
  });

  it('knows that days of change may be missing when a line was added on the way', async () => {
    const [before, after] = [dated('a.md', '2026-02-02'), dated('a.md', '2026-02-02')];
    const more = { ...after, lines: [...after.lines, { id: 'new', date: '2026-03-10' }] };
    const server = new SyntheticServer({ eng: [before] });
    once(server, 2, () => {
      server.edit({ eng: [more] });
    });
    const { frames, changes } = await readerFor(server, ['eng']).load(request);
    expect(changes).toEqual({ days: 1, known: false });
    const last = on(frames, '2026-12-31');
    expect(last.absent.get(noteKey('eng', 'a.md'))).toBe('changed');
    // Its one note is not known, so the frame is missing, and empty.
    expect(last).toMatchObject({ state: 'missing', nodes: [], edges: [], undatedEdges: [] });
    expect(last.sourceDates).toEqual([]);
    // Beside a note that is known, the date of the new line is not among the sources.
    const two = new SyntheticServer({ eng: [before, dated('b.md', '2026-02-03')] });
    once(two, 2, () => {
      two.edit({ eng: [more, dated('b.md', '2026-02-03')] });
    });
    const beside = on((await readerFor(two, ['eng']).load(request)).frames, '2026-12-31');
    expect(notesOf(beside)).toEqual(['b.md 1/1']);
    expect(beside.sourceDates).toEqual(['2026-02-02', '2026-02-03']);
  });

  it('knows that a date was moved on the way, by effect', async () => {
    const server = new SyntheticServer({ eng: [dated('a.md', '2026-02-01')] });
    once(server, 2, () => {
      server.edit({ eng: [dated('a.md', '2026-03-01')] });
    });
    const { frames, changes } = await readerFor(server, ['eng']).load(request);
    expect(changes.known).toBe(false);
    for (const { coverage } of frames) {
      expect(coverage).toMatchObject([{ state: 'part', gaps: ['changed'] }]);
    }
  });

  it('does not know when a relation to a note outside the scope came and went, by effect', async () => {
    const [from, to] = ['2026-02-01', '2026-03-01'];
    const reviews = { path: 'reviews/b.md', lines: [{ id: 'b', effective: { from, to } }] };
    const plans = {
      path: 'plans/a.md',
      lines: [{ id: 'a', date: '2026-01-01' }],
      relations: [{ name: 'depends_on', note: 'reviews/b.md' }],
    };
    const reader = readerFor(new SyntheticServer({ eng: [plans, reviews] }), ['eng']);
    const inPlans = { vaults: ['eng'], folder: 'plans' };
    const { frames, changes } = await reader.load({ ...request, scope: inPlans });
    expect(frames.flatMap((f) => f.undatedEdges)).toEqual([]);
    expect(changes).toEqual({ days: 1, known: false });
    const whole = await reader.load(request);
    expect(whole.changes).toEqual({ days: 3, known: true });
    expect(on(whole.frames, '2026-02-01').undatedEdges).toHaveLength(1);
  });

  it.each(TIMES)('shows no link into a vault the session does not list, by %s', async (time) => {
    const links = [{ note: 'sources/private.md', vault: 'ops' }, { note: 'sources/s.md' }];
    const line = { id: 'a', written: '2026-02-02', date: '2026-02-02', links };
    const server = new SyntheticServer({ eng: [{ path: 'a.md', lines: [line] }], ops: [] });
    const reader = readerFor(server, ['eng']);
    // A server that does not hold back what it should.
    server.readable = null;
    const history = await reader.load({ ...request, time });
    expect(linksOf(on(history.frames, '2026-12-31').edges)).toEqual(['a citation s']);
    expect(textOf(history)).not.toContain('private');
  });

  it('says nothing of a vault of which it read no note', async () => {
    const server = new SyntheticServer({ eng: [dated('a.md', '2026-02-02')] });
    const once: HistoryRequest = { ...request, time: 'knowledge', maxRequests: 1 };
    const { frames } = await readerFor(server, ['eng']).load(once);
    expect(frames.map((f) => f.state)).toEqual(['missing', 'missing']);
    expect(frames[0]?.coverage).toMatchObject([{ state: 'none', gaps: ['budget'], answered: 0 }]);
  });

  it('asks for the day itself before the one that dates its links', async () => {
    const server = new SyntheticServer({ eng: [dated('a.md', '2026-02-01')] });
    const day = { from: '2026-02-20', to: '2026-02-20', maxRequests: 2 };
    const { frames } = await readerFor(server, ['eng']).load({ ...request, ...day });
    expect(notesOf(on(frames, '2026-02-20'))).toEqual(['a.md 1/1']);
    expect(frames[0]?.coverage).toMatchObject([{ state: 'part', gaps: ['budget'] }]);
  });

  it('reads every page of a note’s links, and says when it could not', async () => {
    const links = Array.from({ length: 201 }, (_, i) => ({ repo: `r${String(i)}` }));
    const line = { id: 'a', written: '2026-02-02', date: '2026-02-02', links };
    const vaults = { eng: [{ path: 'a.md', lines: [line] }] };
    const load = async (maxRequests: number, editAt = Infinity) => {
      const server = new SyntheticServer(vaults);
      once(server, editAt, () => {
        server.edit(vaults);
      });
      const loaded = readerFor(server, ['eng']).load({
        ...request,
        time: 'knowledge',
        maxRequests,
      });
      return on((await loaded).frames, '2026-12-31');
    };
    expect((await load(120)).edges).toHaveLength(201);
    const short = await load(4);
    expect(short.edges).toEqual([]);
    expect(short.linksUnread.get(noteKey('eng', 'a.md'))).toBe('budget');
    expect((await load(120, 4)).absent.get(noteKey('eng', 'a.md'))).toBe('changed');
  });

  it('does not call a note removed that is there again', async () => {
    const notes = [dated('a.md', '2026-02-02'), dated('b.md', '2026-02-02')];
    const server = new SyntheticServer({ eng: notes });
    server.onCall = (call) => {
      if (call.route === 'read') server.edit({ eng: notes.slice(1) });
      else server.edit({ eng: notes });
    };
    const { frames } = await readerFor(server, ['eng']).load({ ...request, time: 'knowledge' });
    expect(on(frames, '2026-12-31').absent.get(noteKey('eng', 'a.md'))).toBe('changed');
  });

  it('makes no claim by stamp about a note that is not as it was listed', async () => {
    const eng = [dated('a.md', '2026-02-02')];
    const server = new SyntheticServer({ eng });
    const reader = readerFor(server, ['eng']);
    const before = await reader.load({ ...request, time: 'knowledge' });
    reader.forget();
    server.onCall = (call) => {
      if (call.route === 'read') server.edit({ eng: [{ path: 'a.md', lines: [] }] });
    };
    const after = await reader.load({ ...request, time: 'knowledge' });
    expect(after.changes.known).toBe(false);
    const [a, b] = [on(before.frames, '2026-12-31'), on(after.frames, '2026-12-31')];
    expect(compareFrames(a, b).nodes).toMatchObject({
      ended: [],
      removed: [],
      unknown: [{ why: 'changed' }],
    });
  });

  it('leaves out a note that arrived on the way', async () => {
    const notes = [dated('a.md', '2026-02-02')];
    const server = new SyntheticServer({ eng: notes });
    once(server, 2, () => {
      server.edit({ eng: [...notes, dated('b.md', '2026-02-02')] });
    });
    const { frames } = await readerFor(server, ['eng']).load(request);
    const last = on(frames, '2026-12-31');
    expect(notesOf(last)).toEqual(['a.md 1/1']);
    expect(last.absent.get(noteKey('eng', 'b.md'))).toBe('changed');
  });

  it('lists again from the start when a cursor expires, once', async () => {
    const server = new SyntheticServer({ eng: BUSY.slice(0, 5) });
    server.pageNotes = 2;
    once(server, 2, () => {
      server.edit({ eng: BUSY.slice(0, 5) });
    });
    const { frames } = await readerFor(server, ['eng']).load(request);
    expect(on(frames, '2026-12-31')).toMatchObject({ state: 'whole' });
    expect(on(frames, '2026-12-31').nodes).toHaveLength(5);
    server.onCall = (call) => {
      if (call.route === 'graph' && call.query.cursor) server.edit({ eng: BUSY.slice(0, 5) });
    };
    const never = await readerFor(server, ['eng']).load(request);
    expect(never.frames[0]?.coverage[0]).toMatchObject({ state: 'none', gaps: ['changed'] });
  });

  it('says that pages are missing, and takes no note past them for removed', async () => {
    const many = Array.from({ length: 450 }, (_, i) =>
      dated(`n${String(i).padStart(3, '0')}.md`, '2026-02-02'),
    );
    const server = new SyntheticServer({ eng: many });
    // Pages can be smaller than the most the reader wants.
    server.pageNotes = 150;
    const reader = readerFor(server, ['eng']);
    const part = await reader.load({ ...request, maxRequests: 11 });
    const last = on(part.frames, '2026-12-31');
    expect(last.coverage[0]).toMatchObject({ gaps: ['pages'], total: 450, listed: 400 });
    const whole = on((await reader.load(request)).frames, '2026-12-31');
    expect(whole.nodes).toHaveLength(450);
    const { nodes } = compareFrames(whole, last);
    expect(nodes.removed).toEqual([]);
    expect(nodes.unknown).toHaveLength(50);
    expect(nodes.unknown[0]).toMatchObject({ side: 'after', why: 'pages' });
  });

  it('leaves a day out when its call fails, or answers for another day', async () => {
    const server = new SyntheticServer({ eng: BUSY.slice(0, 3) });
    const [first = '', second = ''] = daysFrom('2026-01-02', 3, 3);
    server.onCall = (call) => {
      if (call.route === 'graph' && call.query.as_of === first) {
        throw new ApiError(500, 'internal', 'a disk failed');
      }
    };
    server.rewrite = (graph, query) =>
      query.as_of === second
        ? { ...graph, resolved: { input: second, date: '2026-12-31' } }
        : graph;
    const { frames } = await readerFor(server, ['eng']).load(request);
    for (const day of [first, second]) {
      expect(on(frames, day)).toMatchObject({ state: 'missing', nodes: [], sourceDates: [] });
      expect(on(frames, day).coverage[0]?.gaps).toEqual(['failed']);
    }
    expect(on(frames, '2026-12-31').nodes).toHaveLength(3);
  });

  it('marks a frame whose answer the server shortened', async () => {
    const server = new SyntheticServer({ eng: BUSY.slice(0, 2) });
    server.rewrite = (graph) => ({ ...graph, edges: [], cut: true });
    const { frames, changes } = await readerFor(server, ['eng']).load(request);
    const last = on(frames, '2026-12-31');
    expect(last).toMatchObject({ state: 'part', coverage: [{ gaps: ['cut'], answered: 2 }] });
    expect(last.linksUnread.size).toBe(2);
    expect(changes.known).toBe(false);
  });

  it('stops asking when the server asks for time, until that has passed', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    const server = new SyntheticServer({ eng: BUSY });
    const reader = readerFor(server, ['eng']);
    once(server, 3, () => {
      throw new ApiError(429, 'refused', 'busy', undefined, undefined, 30);
    });
    const busy = await reader.load({ ...request, maxFrames: 100 });
    expect(busy.retryAfter).toBe(30);
    expect(server.calls.length).toBeLessThanOrEqual(6);
    expect(busy.frames.some((f) => f.coverage[0]?.gaps.includes('busy'))).toBe(true);
    const sent = server.calls.length;
    const early = await reader.load(request);
    expect(server.calls).toHaveLength(sent);
    expect(early).toMatchObject({ retryAfter: 30, requests: { sent: 0 } });
    vi.setSystemTime(Date.now() + 30_000);
    expect((await reader.load(request)).frames.every((f) => f.state === 'whole')).toBe(true);
  });

  it('waits as long when the load that was refused is superseded', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    const server = new SyntheticServer({ eng: BUSY });
    const reader = readerFor(server, ['eng']);
    const gate = held();
    server.onCall = () => {
      if (server.calls.length === 1) return null;
      if (server.calls.length === 5) server.onCall = () => gate.until;
      if (refused) return gate.until;
      refused = true;
      throw new ApiError(429, 'refused', 'busy', undefined, undefined, 30);
    };
    let refused = false;
    const first = expect(reader.load(request)).rejects.toMatchObject({ name: 'AbortError' });
    await vi.waitFor(() => {
      expect(refused).toBe(true);
    });
    await Promise.resolve();
    const sent = server.calls.length;
    const second = await reader.load(request);
    await first;
    expect(server.calls).toHaveLength(sent);
    expect(second.retryAfter).toBe(30);
  });

  it('stops asking when the server is busy and does not say for how long', async () => {
    const server = new SyntheticServer({ eng: BUSY });
    server.onCall = () => {
      if (server.calls.length > 1) throw new ApiError(503, 'refused', 'busy');
    };
    const { frames } = await readerFor(server, ['eng']).load(request);
    // The listing, and the four that were out when the first was refused.
    expect(server.calls.length).toBeLessThanOrEqual(5);
    expect(frames.every((f) => f.coverage[0]?.gaps[0] === 'busy')).toBe(true);
  });

  it('ends the load before it, also when the new one makes no sense', async () => {
    const server = new SyntheticServer({ eng: BUSY });
    const reader = readerFor(server, ['eng']);
    const gate = held();
    server.onCall = () => (server.calls.length > 1 ? gate.until : null);
    const first = expect(reader.load(request)).rejects.toMatchObject({ name: 'AbortError' });
    await vi.waitFor(() => {
      expect(server.calls.length).toBeGreaterThan(1);
    });
    const wrong = { ...request, from: '2026-04-01', to: '2026-03-01' };
    await expect(reader.load(wrong)).rejects.toBeInstanceOf(RangeError);
    gate.release();
    await first;
  });

  it('waits when a load before it is told to only now', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    const server = new SyntheticServer({ eng: BUSY });
    // The first load does not stop for a signal: its refusal comes after it was superseded.
    const [late, listing] = [held(), held()];
    const reader = new HistoryReader(
      {
        call: server.call,
        get: async (route, query, options) => {
          if (server.calls.length === 0) {
            void server.get(route, query);
            await late.until;
            throw new ApiError(429, 'refused', 'busy', undefined, undefined, 30);
          }
          await listing.until;
          return server.get(route, query, options);
        },
      },
      { vaults: { read: ['eng'], write: [] } },
      { today: () => '2026-12-31' },
    );
    const first = expect(reader.load(request)).rejects.toMatchObject({ name: 'AbortError' });
    const second = reader.load(request);
    late.release();
    await first;
    listing.release();
    const { frames, retryAfter } = await second;
    // Its listing was already asked for. No day is.
    expect(server.calls).toHaveLength(2);
    expect(retryAfter).toBe(30);
    expect(frames.every((f) => f.state === 'missing')).toBe(true);
  });

  it('rejects when the viewer is signed out', async () => {
    const server = new SyntheticServer({ eng: BUSY });
    server.onCall = () => {
      if (server.calls.length > 1) throw new ApiError(401, 'refused', 'sign in');
    };
    await expect(readerFor(server, ['eng']).load(request)).rejects.toMatchObject({ status: 401 });
  });
});

describe('places', () => {
  it('are the same in every frame, and whichever days are asked for', async () => {
    const reader = readerFor(new SyntheticServer({ eng: BUSY }), ['eng']);
    const year = await reader.load({ ...ENG, time: 'effective' });
    const spring = await reader.load({ ...ENG, to: '2026-04-01', time: 'effective' });
    expect(year.places.size).toBe(BUSY.length);
    expect(spring.places).toEqual(year.places);
    for (const node of year.frames.flatMap((f) => f.nodes)) {
      expect(year.places.has(node.id)).toBe(true);
    }
    const at = [...year.places.values()].map(({ x, y }) => `${String(x)},${String(y)}`);
    expect(new Set(at).size).toBe(BUSY.length);
  });
});

describe('a request that makes no sense', () => {
  it.each([
    { from: '2026-02-30' },
    { to: 'yesterday' },
    { from: '2027-01-01' },
    { maxFrames: 0 },
    { maxFrames: 2 ** 54 },
    { maxRequests: 1.5 },
    { scope: { vaults: [] } },
    { scope: { vaults: ['eng', 'ops'], folder: 'log' } },
    { scope: { vaults: ['eng'], folder: '/' } },
  ])('is refused before anything is asked: %o', async (wrong) => {
    const server = new SyntheticServer({ eng: BUSY });
    const load = readerFor(server, ['eng']).load({ ...ENG, time: 'effective', ...wrong });
    await expect(load).rejects.toBeInstanceOf(RangeError);
    expect(server.calls).toEqual([]);
  });
});
