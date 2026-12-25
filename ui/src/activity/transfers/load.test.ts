import { describe, expect, it } from 'vitest';

import { AccessChanged, classifyTransfers, loadTransferInput } from '.';
import { ApiError, type ApiClient } from '../../api/client';
import type { LinksArgs, ReadArgs } from '../../api/generated';
import { SESSION } from '../../test/fixtures';
import { FIRST_AGENT, HANDOFF, IDS, LAUNCH, LOG, SECOND_AGENT, story, VAULT } from './fixture';

interface Asked {
  what: string;
  args: unknown;
}

type Answer = (args: never) => unknown;

/** A client over the example's records, or over other answers for a tool or a route. */
function server(over: Partial<Record<string, Answer>> = {}) {
  const asked: Asked[] = [];
  const answers: Record<string, Answer> = {
    session: () => ({ ...SESSION, vaults: { read: HANDOFF.readable, write: [] } }),
    activity: () => ({ writes: HANDOFF.writes, more: false }),
    trace: () => ({ events: HANDOFF.calls }),
    links: ({ line_id }: LinksArgs) => ({
      more: false,
      edges: HANDOFF.links?.filter((link) => 'note' in link.from && link.from.line_id === line_id),
    }),
    read: ({ note }: ReadArgs) =>
      HANDOFF.reads?.find((read) => 'note' in read.loc && read.loc.note === note),
    ...over,
  };
  const ask = (what: string, args: unknown) => {
    asked.push({ what, args });
    try {
      return Promise.resolve(answers[what]?.(args as never) as never);
    } catch (error) {
      return Promise.reject(error as Error);
    }
  };
  const api: Pick<ApiClient, 'session' | 'get' | 'call'> = {
    session: () => ask('session', undefined),
    get: (route, query) => ask(route, query),
    call: (tool, args) => ask(tool, args),
  };
  return { api, asked, count: (what: string) => asked.filter((a) => a.what === what).length };
}

const fails = (status: number, code: ApiError['code']) => () => {
  throw new ApiError(status, code, 'no');
};

describe('loadTransferInput', () => {
  it('finds the handoff through the public routes', async () => {
    const { api, asked } = server();
    const input = await loadTransferInput(api);
    const { transfers, gaps } = classifyTransfers(input);
    expect(input.missing).toEqual([]);
    expect(input.notAsked?.map((at) => at.line_id)).toEqual(
      expect.arrayContaining([IDS.thursday, IDS.unrelated]),
    );
    expect(transfers).toEqual(classifyTransfers(HANDOFF).transfers);
    // The write that names nothing is known from the read before it in its session.
    expect(gaps.map((gap) => gap.reason)).toEqual(['write-names-nothing', 'served-not-asked']);
    // The three lines with a pointer are asked for, and each note is read once.
    expect(asked.map(({ what }) => what)).toEqual([
      'session',
      'activity',
      'trace',
      'links',
      'links',
      'links',
      'read',
      'trace',
      'session',
    ]);
    expect(asked[3]?.args).toMatchObject({ vault: VAULT, direction: 'out' });
    expect(asked.at(-3)?.args).toMatchObject({ note: LAUNCH, verbosity: 'detailed' });
  });

  it('stops at its limit of calls and keeps what it has', async () => {
    const { api, asked } = server();
    const input = await loadTransferInput(api, { limits: { calls: 8 } });
    expect(asked).toHaveLength(8);
    expect(input.missing).toEqual(['call-limit']);
    expect(classifyTransfers(input).gaps.map((gap) => gap.reason)).toContain('call-limit');
    // Without the read, the authors come from the writes: the citations stand.
    expect(classifyTransfers(input).transfers.map((t) => t.kind)).toEqual(['citation', 'action']);
  });

  it('follows pages up to their limits, and says when more exist', async () => {
    const { api, asked, count } = server({
      activity: () => ({ writes: [], more: true, cursor: 'next' }),
      trace: () => ({ events: [], older: 'e-1' }),
    });
    const input = await loadTransferInput(api, { limits: { writePages: 2 } });
    expect([count('activity'), count('trace')]).toEqual([2, 2]);
    expect(asked[2]?.args).toEqual({ limit: 200, cursor: 'next' });
    expect(asked[3]?.args).toEqual({ limit: 1000 });
    expect(input.missing).toEqual(['writes-partial', 'trace-partial']);
  });

  it('does without a trace that the server does not have', async () => {
    const { api } = server({ trace: fails(404, 'refused') });
    const input = await loadTransferInput(api);
    expect(input.calls).toBeUndefined();
    const result = classifyTransfers(input);
    expect(result.transfers.map((t) => t.kind)).toEqual(['citation', 'action']);
    expect(result.gaps.map((gap) => gap.reason)).toContain('trace-missing');
  });

  it('goes on when a note is gone, and says that an answer is missing', async () => {
    const { api } = server({ read: fails(404, 'not_found'), links: fails(404, 'not_found') });
    const input = await loadTransferInput(api);
    expect(input.missing).toEqual(['links-partial', 'answer-missing']);
    expect(classifyTransfers(input).transfers).toEqual([]);
  });

  it('fails when the server cannot be asked at all, or refuses the caller', async () => {
    for (const refuse of [fails(0, 'network'), fails(401, 'refused'), fails(500, 'internal')]) {
      await expect(loadTransferInput(server({ links: refuse }).api)).rejects.toThrow(ApiError);
    }
  });

  it('keeps nothing when what the viewer may read changed meanwhile', async () => {
    const vaults = { read: ['org'], write: [] };
    const bob = { ...SESSION.caller, chain: ['person:bob'] };
    for (const change of [{ vaults }, { caller: bob }]) {
      let asked = 0;
      const { api } = server({
        session: () => {
          asked += 1;
          const before = { ...SESSION, vaults: { read: HANDOFF.readable, write: [] } };
          return asked === 1 ? before : { ...before, ...change };
        },
      });
      await expect(loadTransferInput(api)).rejects.toThrow(AccessChanged);
    }
  });

  it('keeps only the calls that the trace still gives at the end, and that the notes follow', async () => {
    let asked = 0;
    const [read] = HANDOFF.calls ?? [];
    const later = { ...read, seq: 99, t: '2026-12-03T11:00:00.000Z' };
    const trace = (end: unknown[]) => () => {
      asked += 1;
      return { events: asked % 2 === 1 ? HANDOFF.calls : end };
    };
    // The agent whose call it was has another owner now.
    expect((await loadTransferInput(server({ trace: trace([]) }).api)).calls).toEqual([]);
    const { calls } = await loadTransferInput(server({ trace: trace([later, read]) }).api);
    expect(calls).toEqual([read]);
  });

  it('asks for nothing as somebody else who signs in meanwhile, and keeps nothing', async () => {
    let token = 'alice';
    let sent = 0;
    const { api, count } = server({
      activity: () => {
        token = 'bob'; // signs in while the first page is on its way
        return { writes: HANDOFF.writes, more: false };
      },
      trace: () => {
        sent += 1;
        return { events: HANDOFF.calls };
      },
    });
    await expect(loadTransferInput(api, { getToken: () => token })).rejects.toThrow(AccessChanged);
    expect([count('activity'), sent, count('session')]).toEqual([1, 0, 1]);

    // Also when it happens during the very last answer.
    token = 'alice';
    let asked = 0;
    const last = server({
      session: () => {
        asked += 1;
        if (asked === 2) token = 'bob';
        return { ...SESSION, vaults: { read: HANDOFF.readable, write: [] } };
      },
    });
    await expect(loadTransferInput(last.api, { getToken: () => token })).rejects.toThrow(
      AccessChanged,
    );
    expect(asked).toBe(2);
  });

  it('keeps nothing when a call was taken from between others', async () => {
    const [read] = HANDOFF.calls ?? [];
    const call = (seq: number, note: string) => ({
      ...read,
      seq,
      subject: { kind: 'note', vault: VAULT, note },
    });
    const [hidden, open, old] = [call(9, 'plans.md'), call(8, LAUNCH), call(7, 'old.md')];
    const load = (end: unknown[]) => {
      let asked = 0;
      const { api } = server({
        activity: () => ({ writes: [], more: false }),
        trace: () => {
          asked += 1;
          return { events: asked === 1 ? [hidden, open, old] : end };
        },
      });
      return loadTransferInput(api, { limits: { calls: 6 } });
    };
    // One call is left for a note, and the newest gets it.
    await expect(load([open, old])).rejects.toThrow(AccessChanged);
    // The oldest was only forgotten. Its note comes last, so it takes nothing from the others.
    const forgot = await load([hidden, open]);
    expect(forgot.calls).toEqual([hidden, open]);
    expect(forgot.missing).toEqual(['call-limit']);
  });

  it('drops a note it read only for a call that is gone, and what the note lacked', async () => {
    const [call] = HANDOFF.calls ?? [];
    const hidden = { ...call, subject: { kind: 'note', vault: VAULT, note: 'plans.md' } };
    const load = (first: unknown[], plans: Answer) => {
      let asked = 0;
      return loadTransferInput(
        server({
          activity: () => ({ writes: [], more: false }),
          trace: () => {
            asked += 1;
            return { events: asked === 1 ? first : [] };
          },
          read: plans,
        }).api,
      );
    };
    const without = await load([], fails(404, 'not_found'));
    const [note] = HANDOFF.reads ?? [];
    expect(await load([hidden], () => note)).toEqual(without);
    expect(await load([hidden], () => ({ ...note, truncated: true }))).toEqual(without);
    expect(await load([hidden], fails(404, 'not_found'))).toEqual(without);
    expect(without).toMatchObject({ reads: [], missing: [] });
  });

  it('does not take a citation it could not look up for a write that names nothing', async () => {
    for (const over of [{ limits: { calls: 5 } }, {}]) {
      const { api } = server({ links: fails(404, 'not_found') });
      const result = classifyTransfers(await loadTransferInput(api, over));
      const places = (reason: string) =>
        result.gaps.find((gap) => gap.reason === reason)?.examples.map((at) => at.line_id);
      expect(places('pointer-unresolved')).toEqual([IDS.friday, IDS.rehearsed, IDS.endorsed]);
      expect(places('write-names-nothing') ?? []).not.toContain(IDS.rehearsed);
    }
  });

  it('makes only the two calls for the session when its limit allows no more', async () => {
    for (const calls of [Number.NaN, 0, 2]) {
      const { api, asked } = server();
      expect((await loadTransferInput(api, { limits: { calls } })).missing).toEqual(['call-limit']);
      expect(asked).toHaveLength(2);
    }
  });

  it('finds a line that names a note and no line of it', async () => {
    const named = story([
      { id: 'a'.repeat(12), by: FIRST_AGENT, text: 'Use tabs', t: '2026-12-01T09:00:00Z' },
      {
        id: 'b'.repeat(12),
        by: SECOND_AGENT,
        note: LOG,
        text: 'See [[Launch]]',
        t: '2026-12-01T10:00:00Z',
        points: [{ name: 'mentions', to: { note: LAUNCH } }],
      },
    ]);
    const { api } = server({
      activity: () => ({ writes: named.writes, more: false }),
      trace: () => ({ events: [] }),
      links: () => ({ more: false, edges: named.links }),
      read: () => named.reads?.[0],
    });
    const { gaps } = classifyTransfers(await loadTransferInput(api));
    expect(gaps.map((gap) => gap.reason)).toEqual(['names-note-only', 'served-not-asked']);
  });

  it('makes no call once it is aborted', async () => {
    const controller = new AbortController();
    const { api, asked } = server({
      activity: () => {
        controller.abort();
        return { writes: HANDOFF.writes, more: false };
      },
    });
    await expect(loadTransferInput(api, { signal: controller.signal })).rejects.toThrow();
    expect(asked.map(({ what }) => what)).toEqual(['session', 'activity']);
  });

  it('reads a long note in spans and does not follow a span that stands still', async () => {
    const loc = { vault: VAULT, note: LAUNCH, checksum: 'sha256:0' };
    const span = (from: number, next?: [number, number]) => ({
      loc: { ...loc, lines: [from, from + 1] },
      text: 'x\ny\n',
      truncated: next !== undefined,
      ...(next ? { next } : {}),
      lines: [],
    });
    const long = server({
      read: ({ lines }: ReadArgs) => (lines ? span(3) : span(1, [3, 4])),
    });
    expect((await loadTransferInput(long.api)).reads).toHaveLength(2);
    expect(long.asked.at(-3)?.args).toMatchObject({ lines: [3, 4] });

    const stuck = server({ read: () => span(1, [3, 4]) });
    const input = await loadTransferInput(stuck.api);
    expect(stuck.count('read')).toBe(2);
    expect(input.missing).toContain('answer-missing');
    const endless = server({ read: () => ({ ...span(1), truncated: true }) });
    expect((await loadTransferInput(endless.api)).missing).toContain('answer-missing');
  });

  it('asks for the links of a line whose text was cut', async () => {
    const cut = HANDOFF.writes?.map((write) => ({
      ...write,
      lines: write.lines.map((line) => ({ ...line, text: '- [fact] …', cut: true as const })),
    }));
    const { api, count } = server({ activity: () => ({ writes: cut, more: false }) });
    const { transfers } = classifyTransfers(await loadTransferInput(api));
    expect(count('links')).toBe(6);
    expect(transfers.map((t) => t.destination?.note)).toContain(LOG);
    expect(transfers.map((t) => t.destination?.line_id)).toContain(IDS.rehearsed);
  });
});
