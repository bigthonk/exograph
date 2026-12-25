import { describe, expect, it } from 'vitest';

import { ApiError } from '../../api/client';
import type { Graph, LinksResult, NoteLoc, ReadArgs, ReadResult } from '../../api/generated';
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
    // The line, the line of last week that leads to it, and what each cites: nothing else.
    // The arguments are those fixture/capture.py asked the real server with.
    const line = (note: string, number: number) => ({
      route: 'read',
      args: { vault: VAULT, note, lines: [number, number], verbosity: 'detailed' },
    });
    const links = (note: string, line_id: string) => ({
      route: 'links',
      args: {
        vault: VAULT,
        note,
        line_id,
        kind: ['relation'],
        direction: 'out',
        limit: 50,
        verbosity: 'concise',
      },
    });
    expect(calls).toEqual([
      line(LENDING, 13),
      line(EVENINGS, 13),
      links(EVENINGS, LINE.evening),
      links(LENDING, LINE.loans),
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

  it('gives no reason that rests on a line with an excluded source', async () => {
    // The citation gives a title that differs from the file's name.
    const { verdict } = await check(undefined, {
      exclusions: { notes: ['sources/meetings/lantern-meeting-2026-12-04.md'] },
    });
    if (!verdict.ok) throw new Error(verdict.why);
    expect(verdict.pick.reasons.map((r) => r.kind)).toEqual(['on-this-day', 'in-force']);
  });

  it('gives the title a changed note has now, and never the one it had', async () => {
    const changed = (titled: (graph: Graph) => void) => (call: Call) => {
      if (isRead(LENDING)(call)) {
        const read = loans();
        (read.loc as NoteLoc).checksum = `sha256:${'1'.repeat(64)}`;
        return read;
      }
      if (call.route !== 'graph') return undefined;
      const graph = structuredClone(LANTERN.graph[0] as Graph);
      titled(graph);
      return graph;
    };
    const renamed = await check(
      changed((graph) => {
        for (const note of graph.vaults[0]?.folders?.flatMap((f) => f.notes) ?? []) {
          if (note.path === LENDING) note.title = 'Loans';
        }
      }),
    );
    if (!renamed.verdict.ok) throw new Error(renamed.verdict.why);
    expect(renamed.verdict.pick.title).toBe('Loans');
    expect(renamed.calls).toContainEqual({
      route: 'graph',
      args: { vault: VAULT, folder: 'decisions' },
    });
    // Not in the list: the card then gives the file's name.
    const lost = await check(changed((graph) => (graph.vaults = [])));
    if (!lost.verdict.ok) throw new Error(lost.verdict.why);
    expect(lost.verdict.pick.title).toBe('');
  });

  it('gives each source its own title and place, and none where that is not certain', async () => {
    const sourcesFor = async (
      cited: Array<{ target: string; at?: string }>,
      paths: readonly string[],
    ) => {
      const { verdict } = await check((call) => {
        if ((call.args as ReadArgs).note !== LENDING) return undefined;
        if (call.route === 'read') {
          const read = loans();
          for (const line of read.lines ?? []) {
            line.sources = cited.map((source) => ({ ...source, resolved: true }));
          }
          return read;
        }
        const links = structuredClone(LANTERN.links[`${LENDING}\n${LINE.loans}`] as LinksResult);
        const edge = links.edges?.find(({ name }) => name === 'src');
        if (!edge) throw new Error('no citation');
        return { ...links, edges: paths.map((note) => ({ ...edge, to: { ...edge.to, note } })) };
      });
      if (!verdict.ok) throw new Error(verdict.why);
      return verdict.pick.sources.map((s) => (s.kind === 'note' ? [s.note, s.title, s.at] : s));
    };
    const [a, b] = ['sources/a/report.md', 'sources/b/report.md'];
    expect(
      await sourcesFor(
        [
          { target: 'Report', at: 'm1' },
          { target: b, at: 'm2' },
        ],
        [a, b],
      ),
    ).toEqual([
      [a, 'Report', 'm1'],
      [b, 'report', 'm2'],
    ]);
    // Two titles that fit both files, and one source cited at two places.
    expect(
      await sourcesFor(
        [
          { target: 'Report', at: 'm1' },
          { target: 'report', at: 'm2' },
        ],
        [a, b],
      ),
    ).toEqual([
      [a, 'report', undefined],
      [b, 'report', undefined],
    ]);
    const board = 'sources/board.md';
    expect(
      await sourcesFor(
        [
          { target: 'Report', at: 'm1' },
          { target: 'report', at: 'm2' },
        ],
        [a, board],
      ),
    ).toEqual([
      [a, 'report', undefined],
      [board, 'board', undefined],
    ]);
    expect(
      await sourcesFor(
        [
          { target: 'Board', at: 'm1' },
          { target: 'Board', at: 'm2' },
        ],
        [a],
      ),
    ).toEqual([[a, 'Board', undefined]]);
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
