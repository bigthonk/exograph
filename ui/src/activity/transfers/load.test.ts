import { describe, expect, it } from 'vitest';

import { classifyTransfers, loadTransferInput } from '.';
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
    expect(input.missing).toEqual(['served-not-asked']);
    expect(transfers).toEqual(classifyTransfers(HANDOFF).transfers);
    // The write that names nothing is known from the read before it in its session.
    expect(gaps.map((gap) => gap.reason)).toEqual(['served-not-asked', 'write-names-nothing']);
    // The three lines with a pointer are asked for, and each note is read once.
    expect(asked.map(({ what }) => what)).toEqual([
      'session',
      'activity',
      'trace',
      'links',
      'links',
      'links',
      'read',
      'session',
    ]);
    expect(asked[3]?.args).toMatchObject({ vault: VAULT, direction: 'out' });
    expect(asked.at(-2)?.args).toMatchObject({ note: LAUNCH, verbosity: 'detailed' });
  });

  it('stops at its limit of calls and keeps what it has', async () => {
    const { api, asked } = server();
    const input = await loadTransferInput(api, { limits: { calls: 7 } });
    expect(asked).toHaveLength(7);
    expect(input.missing).toEqual(['served-not-asked', 'call-limit']);
    expect(classifyTransfers(input).gaps.map((gap) => gap.reason)).toContain('call-limit');
    // Without the read, the authors come from the writes: the citations stand.
    expect(classifyTransfers(input).transfers.map((t) => t.kind)).toEqual(['citation', 'action']);
  });

  it('follows pages up to their limits, and says when more exist', async () => {
    const { api, asked, count } = server({
      activity: () => ({ writes: [], more: true, cursor: 'next' }),
      trace: () => ({ events: [], older: 'e-1' }),
    });
    const input = await loadTransferInput(api, { limits: { writePages: 2, tracePages: 3 } });
    expect([count('activity'), count('trace')]).toEqual([2, 3]);
    expect(asked[2]?.args).toEqual({ limit: 200, cursor: 'next' });
    expect(asked[4]?.args).toEqual({ limit: 1000, before: 'e-1' });
    expect(input.missing).toEqual(['writes-partial', 'trace-partial']);
  });

  it('says so when the trace began anew between two pages', async () => {
    const { api } = server({ trace: () => ({ events: [], reset: true }) });
    expect((await loadTransferInput(api)).missing).toContain('trace-partial');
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
    expect(input.missing).toEqual(['served-not-asked', 'links-partial', 'answer-missing']);
    expect(classifyTransfers(input).transfers).toEqual([]);
  });

  it('fails when the server cannot be asked at all, or refuses the caller', async () => {
    for (const refuse of [fails(0, 'network'), fails(401, 'refused'), fails(500, 'internal')]) {
      await expect(loadTransferInput(server({ links: refuse }).api)).rejects.toThrow(ApiError);
    }
  });

  it('drops what the viewer lost access to while it was loaded', async () => {
    let asked = 0;
    const { api } = server({
      session: () => {
        asked += 1;
        const read = asked === 1 ? HANDOFF.readable : ['org'];
        return { ...SESSION, vaults: { read, write: [] } };
      },
      read: fails(404, 'not_found'), // the vault closed before the note was read
    });
    const input = await loadTransferInput(api);
    expect(input.writes).not.toEqual([]);
    const { transfers, gaps } = classifyTransfers(input);
    expect(transfers).toEqual([]);
    expect(gaps.every((gap) => gap.count === 0)).toBe(true);
  });

  it('gives nothing when the tab was signed in as somebody else meanwhile', async () => {
    let asked = 0;
    const { api } = server({
      session: () => {
        asked += 1;
        const chain = [asked === 1 ? 'person:alice' : 'person:bob'];
        return { ...SESSION, caller: { ...SESSION.caller, chain } };
      },
    });
    await expect(loadTransferInput(api)).rejects.toThrow('signed-in caller changed');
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
    expect(gaps.map((gap) => gap.reason)).toEqual(['served-not-asked', 'names-note-only']);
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
    expect(long.asked.at(-2)?.args).toMatchObject({ lines: [3, 4] });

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
