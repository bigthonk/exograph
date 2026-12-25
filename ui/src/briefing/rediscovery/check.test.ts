import { describe, expect, it } from 'vitest';

import { ApiError } from '../../api/client';
import type { ReadArgs, ReadResult } from '../../api/generated';
import { loadProject } from '../load';
import { candidatesOf } from './candidates';
import { checkCandidate } from './check';
import { rulesOf, type Exclusions } from './exclusions';
import { START } from './state';
import {
  ALICE,
  EVENINGS,
  LANTERN,
  LENDING,
  LINE,
  PROJECT,
  TODAY,
  VAULT,
  lanternClient,
  type Call,
} from './testing';

/** Checks the loan period while the server answers as `override` says. */
async function check(
  override?: (call: Call) => unknown,
  { line = LINE.loans, exclusions = {} }: { line?: string; exclusions?: Exclusions } = {},
) {
  const loaded = await loadProject(lanternClient(), PROJECT);
  const candidate = candidatesOf(loaded, {
    viewer: ALICE,
    day: TODAY,
    state: START,
    rules: rulesOf(),
  }).find(({ at }) => at.id === line);
  if (!candidate) throw new Error('no candidate');
  const api = lanternClient(override ? { override } : {});
  const verdict = await checkCandidate(api, loaded, candidate, {
    day: TODAY,
    onThisDay: true,
    rules: rulesOf(exclusions),
  });
  return { verdict, calls: api.calls };
}

const isRead = (note: string) => (call: Call) =>
  call.route === 'read' && (call.args as ReadArgs).note === note;
const loans = (): ReadResult =>
  structuredClone(LANTERN.lines[`${LENDING}\n${LINE.loans}`] as ReadResult);

describe('the last look before a line is shown', () => {
  it('gives the line as it is now, with where its source is', async () => {
    const { verdict, calls } = await check();
    if (!verdict.ok) throw new Error(verdict.why);
    expect(verdict.pick).toMatchObject({
      vault: VAULT,
      note: LENDING,
      line: LINE.loans,
      title: 'Lantern lending',
      words: 'Loans run for 21 days, with one renewal',
      original: { date: '2025-12-10', kind: 'observed' },
      sources: [
        {
          kind: 'note',
          note: 'sources/meetings/lantern-meeting-2025-12-10.md',
          title: 'Lantern meeting 2025-12-10',
          at: 'm1',
        },
      ],
    });
    expect(verdict.pick.reasons.map((r) => r.kind)).toEqual(['on-this-day', 'linked', 'in-force']);
    // The line, the line of last week that leads to it, and the citation: nothing else.
    // The arguments are those fixture/capture.py asked the real server with.
    const line = (note: string, number: number) => ({
      route: 'read',
      args: { vault: VAULT, note, lines: [number, number], verbosity: 'detailed' },
    });
    expect(calls).toEqual([
      line(LENDING, 13),
      line(EVENINGS, 13),
      {
        route: 'links',
        args: {
          vault: VAULT,
          note: LENDING,
          line_id: LINE.loans,
          kind: ['relation'],
          direction: 'out',
          limit: 50,
          verbosity: 'concise',
        },
      },
    ]);
  });

  it('refuses what this person may not read any more, and what is gone', async () => {
    for (const status of [401, 403, 404]) {
      const refusal = new ApiError(status, 'not_found', 'no');
      const { verdict } = await check((call) =>
        isRead(LENDING)(call) ? Promise.reject(refusal) : undefined,
      );
      expect(verdict).toEqual({ ok: false, why: 'refused' });
    }
  });

  it('does not take a server that did not answer for a refusal', async () => {
    for (const error of [
      new ApiError(0, 'network', 'offline'),
      new ApiError(503, 'internal', 'busy'),
      new Error('?'),
    ]) {
      const { verdict } = await check((call) =>
        call.route === 'links' ? Promise.reject(error) : undefined,
      );
      expect(verdict).toEqual({ ok: false, why: 'unknown' });
    }
  });

  it('refuses a line that was edited, replaced, unsourced or cut since it was read', async () => {
    const now = (change: (read: ReadResult) => void) => {
      const read = loans();
      change(read);
      return check((call) => (isRead(LENDING)(call) ? read : undefined));
    };
    const line = (read: ReadResult) => {
      const [first] = read.lines ?? [];
      if (!first) throw new Error('no line');
      return first;
    };
    expect((await now(() => undefined)).verdict.ok).toBe(true);
    const cases: Array<(read: ReadResult) => void> = [
      (read) => (line(read).loc.line_id = 'ffffffffffff'),
      (read) => (read.lines = []),
      (read) => (line(read).superseded_by = [{ ...line(read).loc, line_id: 'ffffffffffff' }]),
      (read) => line(read).sources.forEach((s) => (s.resolved = false)),
      (read) => (line(read).cut = true),
      (read) => (read.cut = true),
      (read) => (line(read).provenance = 'inferred'),
      (read) => (read.loc = { ...line(read).loc, vault: 'org' }),
      // Written down again yesterday.
      (read) => (line(read).written = '2026-12-09'),
    ];
    for (const change of cases) {
      expect((await now(change)).verdict, String(change)).toEqual({ ok: false, why: 'refused' });
    }
  });

  it('gives no reason that rests on a line this person cannot read', async () => {
    const { verdict } = await check((call) =>
      isRead(EVENINGS)(call) ? Promise.reject(new ApiError(404, 'not_found', 'no')) : undefined,
    );
    if (!verdict.ok) throw new Error(verdict.why);
    expect(verdict.pick.reasons.map((r) => r.kind)).toEqual(['on-this-day', 'in-force']);
    expect(JSON.stringify(verdict.pick)).not.toContain('Winter evenings');
  });

  it('refuses a line whose source is in an excluded folder, whatever the citation says', async () => {
    // The citation gives a title; only the server says which folder it is in.
    const people = { line: LINE.stipend, exclusions: { folders: ['sources/people'] } };
    expect((await check(undefined, people)).verdict).toEqual({ ok: false, why: 'refused' });
    const meetings = { ...people, exclusions: { folders: ['sources/meetings'] } };
    expect((await check(undefined, meetings)).verdict.ok).toBe(true);
    // An answer that was shortened may have lost that very source.
    for (const short of [{ more: true }, { cut: true }]) {
      const { verdict } = await check((call) =>
        call.route === 'links'
          ? { ...LANTERN.links[`${LENDING}\n${LINE.loans}`], ...short }
          : undefined,
      );
      expect(verdict).toEqual({ ok: false, why: 'refused' });
    }
  });
});
