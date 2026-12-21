// A write's evidence trails (design spec 8.6): `links` `kind: ["evidence"]` for each new
// line, called as the viewer, and trails from the written note to each evidence node.
// A replay redraws kept answers and calls no tool.

import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError, type ApiClient } from '../../api/client';
import type { Link, LinksResult } from '../../api/generated';
import { finishedCall } from '../../live/fixture';
import {
  EVIDENCE_LINES,
  INDEX_WAITS_MS,
  MAX_IN_FLIGHT,
  MAX_WAITING,
  evidenceFor,
  evidenceTrail,
  forgetEvidence,
  isEvidenceLookup,
} from './evidence';

const CHECKSUM = `sha256:${'0'.repeat(64)}`;
const note = (vault: string, path: string, line_id?: string) => ({
  vault,
  note: path,
  checksum: CHECKSUM,
  ...(line_id ? { line_id, lines: [3, 3] as [number, number] } : {}),
});
const evidence = (to: Link['to'], line = 'l1'): Link => ({
  kind: 'evidence',
  from: note('org', 'handbook.md', line),
  to,
  depth: 1,
});

const WRITE = finishedCall({
  seq: 1,
  tool: 'note_append',
  write: { vault: 'org', note: 'handbook.md', line_ids: ['l1'] },
});

afterEach(() => {
  forgetEvidence();
});

/** An API whose `links` answers each line from `byLine`, recording every call. */
function linksApi(byLine: Record<string, Link[]>, fail = false) {
  const calls: Array<{ args: unknown; signal: AbortSignal | undefined }> = [];
  const api: Pick<ApiClient, 'call'> = {
    call: vi.fn((tool: string, args: { line_id?: string }, options?: { signal?: AbortSignal }) => {
      calls.push({ args, signal: options?.signal });
      if (tool !== 'links') return Promise.reject(new Error(`unexpected ${tool}`));
      if (fail) return Promise.reject(new Error('refused'));
      const result: LinksResult = { more: false, edges: byLine[args.line_id ?? ''] ?? [] };
      return Promise.resolve(result);
    }) as unknown as ApiClient['call'],
  };
  return { api, calls };
}

describe('evidence trails', () => {
  it('run from the written note to each evidence note and repository, once each', () => {
    const links: Link[] = [
      evidence(note('team/platform', 'runbook.md')),
      evidence(note('team/platform', 'runbook.md', 'x9')),
      evidence({ repo: 'acme/api', path: 'src/refund.rs', commit: 'abc1234' }),
      evidence({ repo: 'acme/api', commit: 'abc1234' }),
      // The note's own lines are not a trail, nor is any other kind of link.
      evidence(note('org', 'handbook.md', 'l0')),
      { ...evidence(note('org', 'oncall.md')), kind: 'relation' as const },
    ];
    expect(evidenceTrail(WRITE, links)).toEqual({
      kind: 'evidence',
      from: { vault: 'org', note: 'handbook.md' },
      places: [{ vault: 'team/platform', note: 'runbook.md' }, { repo: 'acme/api' }],
    });
    expect(evidenceTrail(WRITE, [])).toBeNull();
    expect(evidenceTrail(finishedCall({ seq: 2, tool: 'read' }), links)).toBeNull();
  });

  it('asks links for each new line, as the viewer, up to a few lines', async () => {
    const lines = ['l1', 'l2', 'l3', 'l4', 'l5'];
    const write = finishedCall({
      seq: 3,
      tool: 'note_append',
      write: { vault: 'org', note: 'handbook.md', line_ids: lines },
    });
    const { api, calls } = linksApi({
      l1: [evidence(note('team/platform', 'runbook.md'))],
      l3: [evidence({ repo: 'acme/api', path: 'src/refund.rs', commit: 'abc1234' }, 'l3')],
      l5: [evidence(note('org', 'oncall.md'), 'l5')],
    });
    const signal = new AbortController().signal;
    const trail = await evidenceFor(write, api, { replayed: false, signal, viewer: 'alice' });
    expect(calls.map((c) => c.args)).toEqual(
      lines.slice(0, EVIDENCE_LINES).map((line_id) => ({
        vault: 'org',
        note: 'handbook.md',
        line_id,
        kind: ['evidence'],
        direction: 'out',
        limit: 50,
      })),
    );
    expect(calls.every((c) => c.signal === signal)).toBe(true);
    // l5 is past the lines traced: its evidence is not asked for.
    expect(trail?.places).toEqual([
      { vault: 'team/platform', note: 'runbook.md' },
      { repo: 'acme/api' },
    ]);
  });

  it('redraws a replayed write from the answer kept, and calls no tool', async () => {
    const { api, calls } = linksApi({ l1: [evidence(note('team/platform', 'runbook.md'))] });
    const signal = new AbortController().signal;
    const live = await evidenceFor(WRITE, api, { replayed: false, signal, viewer: 'alice' });
    expect(calls).toHaveLength(1);
    const replayed = await evidenceFor(WRITE, api, { replayed: true, signal, viewer: 'alice' });
    expect(calls).toHaveLength(1);
    expect(replayed).toEqual(live);
    // A replayed write never asked about live paints only its own pulse.
    const other = finishedCall({
      seq: 9,
      tool: 'note_append',
      write: { vault: 'org', note: 'oncall.md', line_ids: ['z1'] },
    });
    expect(await evidenceFor(other, api, { replayed: true, signal, viewer: 'alice' })).toBeNull();
    expect(calls).toHaveLength(1);
  });

  it('adds no trail for a failed call, a refused write, or a write with no new line', async () => {
    const signal = new AbortController().signal;
    const failing = linksApi({}, true);
    expect(
      await evidenceFor(WRITE, failing.api, { replayed: false, signal, viewer: 'alice' }),
    ).toBeNull();
    const { api, calls } = linksApi({ l1: [evidence(note('team/platform', 'runbook.md'))] });
    const refused = { ...WRITE, ok: false, error: { code: 'refused' } };
    expect(
      await evidenceFor(refused, api, { replayed: false, signal, viewer: 'alice' }),
    ).toBeNull();
    const empty = { ...WRITE, write: { vault: 'org', note: 'handbook.md', line_ids: [] } };
    expect(await evidenceFor(empty, api, { replayed: false, signal, viewer: 'alice' })).toBeNull();
    expect(calls).toHaveLength(0);
  });

  describe('while the new line is being indexed', () => {
    const notIndexed = () => new ApiError(409, 'not_indexed', 'note is not in the index yet');
    const lineNotYet = () => new ApiError(404, 'not_found', 'note has no observation line with id');

    /** links answers not_indexed (or `miss`) `misses` times, then the evidence. */
    function indexingApi(misses: number, miss: () => ApiError = notIndexed) {
      let calls = 0;
      const api: Pick<ApiClient, 'call'> = {
        call: vi.fn(() => {
          calls += 1;
          if (calls <= misses) return Promise.reject(miss());
          return Promise.resolve({
            more: false,
            edges: [evidence(note('team/platform', 'runbook.md'))],
          });
        }) as unknown as ApiClient['call'],
      };
      return { api, calls: () => calls };
    }

    afterEach(() => {
      vi.useRealTimers();
    });

    it('asks again until the line is indexed, then runs the trails', async () => {
      vi.useFakeTimers();
      const { api, calls } = indexingApi(2);
      const pending = evidenceFor(WRITE, api, {
        replayed: false,
        signal: new AbortController().signal,
        viewer: 'alice',
      });
      await vi.advanceTimersByTimeAsync(INDEX_WAITS_MS[0] + INDEX_WAITS_MS[1]);
      expect(calls()).toBe(3);
      expect((await pending)?.places).toEqual([{ vault: 'team/platform', note: 'runbook.md' }]);
    });

    it('asks again for an append to a note already indexed, until its new line is', async () => {
      vi.useFakeTimers();
      const { api, calls } = indexingApi(2, lineNotYet);
      const pending = evidenceFor(WRITE, api, {
        replayed: false,
        signal: new AbortController().signal,
        viewer: 'alice',
      });
      await vi.advanceTimersByTimeAsync(INDEX_WAITS_MS[0] + INDEX_WAITS_MS[1]);
      expect(calls()).toBe(3);
      expect((await pending)?.places).toEqual([{ vault: 'team/platform', note: 'runbook.md' }]);
    });

    it('gives up after its waits, and stops waiting when aborted', async () => {
      vi.useFakeTimers();
      const never = indexingApi(Number.POSITIVE_INFINITY);
      const pending = evidenceFor(WRITE, never.api, {
        replayed: false,
        signal: new AbortController().signal,
        viewer: 'alice',
      });
      await vi.advanceTimersByTimeAsync(INDEX_WAITS_MS.reduce((a, b) => a + b, 0));
      expect(await pending).toBeNull();
      expect(never.calls()).toBe(INDEX_WAITS_MS.length + 1);

      const aborted = indexingApi(Number.POSITIVE_INFINITY);
      const controller = new AbortController();
      const stopped = evidenceFor(WRITE, aborted.api, {
        replayed: false,
        signal: controller.signal,
        viewer: 'alice',
      });
      await vi.advanceTimersByTimeAsync(0);
      controller.abort();
      expect(await stopped).toBeNull();
      await vi.advanceTimersByTimeAsync(10_000);
      expect(aborted.calls()).toBe(1);
    });

    it('does not ask again for any other error', async () => {
      const { api, calls } = linksApi({}, true);
      expect(
        await evidenceFor(WRITE, api, {
          replayed: false,
          signal: new AbortController().signal,
          viewer: 'alice',
        }),
      ).toBeNull();
      expect(calls).toHaveLength(1);
      let refused = 0;
      const refusing: Pick<ApiClient, 'call'> = {
        call: vi.fn(() => {
          refused += 1;
          return Promise.reject(new ApiError(400, 'invalid_argument', 'bad line id'));
        }),
      };
      expect(
        await evidenceFor(WRITE, refusing, {
          replayed: false,
          signal: new AbortController().signal,
          viewer: 'alice',
        }),
      ).toBeNull();
      expect(refused).toBe(1);
    });
  });

  describe('under load', () => {
    /** links calls that answer only when `release` is called, each with no evidence. */
    function heldApi() {
      const held: Array<() => void> = [];
      let calls = 0;
      const api: Pick<ApiClient, 'call'> = {
        call: vi.fn(() => {
          calls += 1;
          return new Promise<LinksResult>((resolve) => {
            held.push(() => {
              resolve({ more: false, edges: [] });
            });
          });
        }) as unknown as ApiClient['call'],
      };
      const release = async () => {
        const next = held.shift();
        next?.();
        await new Promise((r) => setTimeout(r, 0));
      };
      return { api, calls: () => calls, release, held: () => held.length };
    }
    const writeOf = (seq: number, lines: string[]) =>
      finishedCall({
        seq,
        tool: 'note_append',
        write: { vault: 'org', note: `n${String(seq)}.md`, line_ids: lines },
      });
    const tick = () => new Promise((r) => setTimeout(r, 0));

    it('keeps a few lookups in flight, a few waiting, and drops the rest', async () => {
      const { api, calls, release } = heldApi();
      const signal = new AbortController().signal;
      const writes = [1, 2, 3].map((seq) => writeOf(seq, ['a', 'b', 'c']));
      const done = writes.map((w) =>
        evidenceFor(w, api, { replayed: false, signal, viewer: 'alice' }),
      );
      await tick();
      expect(calls()).toBe(MAX_IN_FLIGHT);
      for (let i = 0; i < 9; i += 1) await release();
      await Promise.all(done);
      // Nine lines: two in flight, six waiting, one dropped.
      expect(calls()).toBe(MAX_IN_FLIGHT + MAX_WAITING);
    });

    it('asks about a line once while the same lookup runs', async () => {
      const { api, calls, release } = heldApi();
      const signal = new AbortController().signal;
      const write = writeOf(7, ['a']);
      const first = evidenceFor(write, api, { replayed: false, signal, viewer: 'alice' });
      const second = evidenceFor(write, api, { replayed: false, signal, viewer: 'alice' });
      await tick();
      await release();
      await Promise.all([first, second]);
      expect(calls()).toBe(1);
    });

    it('keeps the most recently used answers, for this viewer only', async () => {
      const { api, calls } = linksApi({ l1: [evidence(note('team/platform', 'runbook.md'))] });
      const signal = new AbortController().signal;
      const writes = Array.from({ length: 201 }, (_, i) => ({
        ...WRITE,
        write: { vault: 'org', note: `n${String(i)}.md`, line_ids: ['l1'] },
      }));
      const [oldest, second] = writes;
      if (!oldest || !second) throw new Error('no writes');
      for (const w of writes.slice(0, 200))
        await evidenceFor(w, api, { replayed: false, signal, viewer: 'alice' });
      // A replay of the oldest makes it the most recently used; the 201st pushes out the second.
      expect(
        await evidenceFor(oldest, api, { replayed: true, signal, viewer: 'alice' }),
      ).not.toBeNull();
      await evidenceFor(writes[200] ?? WRITE, api, { replayed: false, signal, viewer: 'alice' });
      expect(
        await evidenceFor(oldest, api, { replayed: true, signal, viewer: 'alice' }),
      ).not.toBeNull();
      expect(
        await evidenceFor(second, api, { replayed: true, signal, viewer: 'alice' }),
      ).toBeNull();
      expect(calls).toHaveLength(201);
      // Another viewer, on another client or on this one after a new sign-in, has none.
      const other = linksApi({});
      expect(
        await evidenceFor(oldest, other.api, { replayed: true, signal, viewer: 'alice' }),
      ).toBeNull();
      expect(await evidenceFor(oldest, api, { replayed: true, signal, viewer: 'bob' })).toBeNull();
    });
  });

  describe('the inspector’s own lookups', () => {
    it('are known by their shape, even with nothing asked in this tab', () => {
      const lookup = finishedCall({
        seq: 20,
        tool: 'links',
        via: 'ui',
        subject: { kind: 'note', vault: 'org', note: 'handbook.md', line_id: 'l1' },
      });
      expect(isEvidenceLookup(lookup)).toBe(true);
      // With the viewer known, the call must carry their chain: an agent's links call
      // through the API, on a line, is the agent's, not the inspector's.
      expect(isEvidenceLookup({ ...lookup, chain: ['person:alice'] }, ['person:alice'])).toBe(true);
      expect(isEvidenceLookup(lookup, ['person:alice'])).toBe(false);
      // An agent's links call on a line, the viewer's on a whole note, or a read: not.
      const agentCall = finishedCall({
        seq: 21,
        tool: 'links',
        subject: { kind: 'note', vault: 'org', note: 'handbook.md', line_id: 'l1' },
      });
      expect(isEvidenceLookup(agentCall)).toBe(false);
      expect(
        isEvidenceLookup({
          ...lookup,
          subject: { kind: 'note', vault: 'org', note: 'handbook.md' },
        }),
      ).toBe(false);
      expect(isEvidenceLookup({ ...lookup, tool: 'read' })).toBe(false);
    });
  });
});
