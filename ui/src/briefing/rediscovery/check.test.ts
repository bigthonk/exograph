import { describe, expect, it } from 'vitest';

import { ApiError } from '../../api/client';
import type {
  Graph,
  LinksArgs,
  LinksResult,
  NoteLoc,
  ObsLine,
  ReadArgs,
  ReadResult,
} from '../../api/generated';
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
    // The line, the line of last week that leads to it, what each cites, and the titles.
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
      links(LENDING, LINE.loans),
      line(EVENINGS, 13),
      links(EVENINGS, LINE.evening),
      { route: 'graph', args: { vault: VAULT } },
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
      (read) => (read.truncated = true),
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

  it('gives no reason that rests on a line that was shortened or replaced', async () => {
    const cuts: Array<(line: ObsLine) => void> = [
      (line) => {
        line.cut = true;
        line.sources = [];
      },
      (line) => line.sources.forEach((source) => (source.cut = true)),
      (line) => (line.superseded_by = [{ ...line.loc, line_id: 'ffffffffffff' }]),
    ];
    for (const cut of cuts) {
      const read = structuredClone(LANTERN.lines[`${EVENINGS}\n${LINE.evening}`] as ReadResult);
      read.lines?.forEach(cut);
      const { verdict } = await check((call) => (isRead(EVENINGS)(call) ? read : undefined));
      if (!verdict.ok) throw new Error(verdict.why);
      expect(verdict.pick.reasons.map((r) => r.kind)).toEqual(['on-this-day', 'in-force']);
    }
  });

  it('gives a link as a reason only when it leads to this very note', async () => {
    // Not even when this note has the other one's path for its title.
    const elsewhere = 'sources/another-lantern-lending.md';
    const links = structuredClone(LANTERN.links[`${EVENINGS}\n${LINE.evening}`] as LinksResult);
    for (const { name, to } of links.edges ?? []) {
      if (name === 'mentions') (to as NoteLoc).note = elsewhere;
    }
    const { verdict } = await check((call) =>
      call.route === 'links' && (call.args as LinksArgs).note === EVENINGS
        ? links
        : titled({ [LENDING]: elsewhere })(call),
    );
    if (!verdict.ok) throw new Error(verdict.why);
    expect(verdict.pick.reasons.map((r) => r.kind)).toEqual(['on-this-day', 'in-force']);
  });

  /** The vault's list with other titles, by path; null takes the note off it. */
  const titled =
    (titles: Record<string, string | null>) =>
    ({ route }: Call) => {
      if (route !== 'graph') return undefined;
      const graph = structuredClone(LANTERN.graph[0] as Graph);
      const [vault] = graph.vaults;
      const change = <T extends { path: string; title: string }>(list: T[]) =>
        list.flatMap((one) => {
          const title = titles[one.path];
          return title === null ? [] : [title === undefined ? one : { ...one, title }];
        });
      for (const folder of vault?.folders ?? []) folder.notes = change(folder.notes);
      if (vault?.sources) vault.sources = change(vault.sources);
      return graph;
    };
  const MEETING = 'sources/meetings/lantern-meeting-2025-12-10.md';
  const LAST_WEEK = 'sources/meetings/lantern-meeting-2026-12-04.md';

  it('gives the titles notes have now, and excludes by them', async () => {
    const renamed = { [LENDING]: 'Loans', [EVENINGS]: 'Plans', [MEETING]: 'Board talk' };
    const { verdict } = await check(titled(renamed));
    if (!verdict.ok) throw new Error(verdict.why);
    expect(verdict.pick.title).toBe('Loans');
    expect(verdict.pick.reasons[1]).toMatchObject({ kind: 'linked', by: { title: 'Plans' } });
    expect(verdict.pick.sources).toEqual([{ kind: 'note', note: MEETING, title: 'Board talk' }]);
    for (const word of ['loans now', 'board talk']) {
      const now = { ...renamed, [LENDING]: 'Loans now' };
      const out = await check(titled(now), { exclusions: { words: [word] } });
      expect(out.verdict).toEqual({ ok: false, why: 'refused' });
    }
    for (const [note, word] of [
      [EVENINGS, 'payroll'],
      [LAST_WEEK, 'payroll'],
    ] as const) {
      const quiet = await check(titled({ [note]: 'Private payroll' }), {
        exclusions: { words: [word] },
      });
      if (!quiet.verdict.ok) throw new Error(quiet.verdict.why);
      expect(quiet.verdict.pick.reasons.map((r) => r.kind)).toEqual(['on-this-day', 'in-force']);
    }
  });

  it('looks for a note that the first page does not list in its folder', async () => {
    const { verdict, calls } = await check((call) =>
      'folder' in (call.args as object) ? undefined : titled({ [LENDING]: null })(call),
    );
    if (!verdict.ok) throw new Error(verdict.why);
    expect(verdict.pick.title).toBe('Lantern lending');
    expect(calls.at(-1)).toEqual({ route: 'graph', args: { vault: VAULT, folder: 'decisions' } });
  });

  it('reads on in a long folder until it has the title, and no further', async () => {
    const pages = [{ cursor: 'two' }, { cursor: 'three' }, {}];
    let asked = 0;
    const answer = (last: string | null) => (call: Call) => {
      if (call.route !== 'graph') return undefined;
      const { folder, cursor } = call.args as { folder?: string; cursor?: string };
      if (folder === undefined) return titled({ [LENDING]: null })(call);
      expect(cursor).toBe([undefined, 'two', 'three'][asked]);
      const page = pages[asked];
      asked += 1;
      const graph = titled({ [LENDING]: asked === 2 ? last : null })(call) as Graph;
      return { ...graph, ...page, more: asked < 3 };
    };
    const found = await check(answer('Lending, second page'));
    if (!found.verdict.ok) throw new Error(found.verdict.why);
    expect(found.verdict.pick.title).toBe('Lending, second page');
    expect(asked).toBe(2);
    asked = 0;
    const lost = await check(answer(null));
    if (!lost.verdict.ok) throw new Error(lost.verdict.why);
    expect(lost.verdict.pick.title).toBe('');
    expect(asked).toBe(3);
  });

  it('does not take the card’s own words for those of a note', async () => {
    for (const word of ['applied', 'message', 'team/lantern']) {
      expect((await check(undefined, { exclusions: { words: [word] } })).verdict.ok, word).toBe(
        true,
      );
    }
  });

  it('takes a title nobody can tell for one that may hold an excluded word', async () => {
    for (const note of [LENDING, MEETING]) {
      const { verdict } = await check(titled({ [note]: null }));
      expect(verdict.ok).toBe(true);
      const unsure = await check(titled({ [note]: null }), { exclusions: { words: ['payroll'] } });
      expect(unsure.verdict).toEqual({ ok: false, why: 'refused' });
    }
  });

  it('gives each source its own title, and its place where that is certain', async () => {
    const sourcesFor = async (
      cited: Array<{ target: string; at?: string }>,
      titles: Record<string, string>,
    ) => {
      const { verdict } = await check((call) => {
        if (call.route === 'graph') {
          const graph = structuredClone(LANTERN.graph[0] as Graph);
          for (const vault of graph.vaults) {
            vault.sources = Object.entries(titles).map(([path, title]) => ({ path, title }));
          }
          return graph;
        }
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
        const edges = Object.keys(titles).map((note) => ({ ...edge, to: { ...edge.to, note } }));
        return { ...links, edges };
      });
      if (!verdict.ok) throw new Error(verdict.why);
      return verdict.pick.sources.map((s) => (s.kind === 'note' ? [s.note, s.title, s.at] : s));
    };
    const [a, b] = ['sources/board-vote.md', 'sources/renewal-plan.md'];
    // Two files, each with a title like the other's name.
    expect(
      await sourcesFor(
        [
          { target: 'Renewal plan', at: 'm1' },
          { target: 'Board vote', at: 'm2' },
        ],
        { [a]: 'Renewal plan', [b]: 'Board vote' },
      ),
    ).toEqual([
      [a, 'Renewal plan', 'm1'],
      [b, 'Board vote', 'm2'],
    ]);
    // By path, with and without its ending; and one title that both have.
    expect(
      await sourcesFor(
        [
          { target: a, at: 'm1' },
          { target: 'sources/renewal-plan', at: 'm2' },
        ],
        { [a]: 'Report', [b]: 'Report' },
      ),
    ).toEqual([
      [a, 'Report', 'm1'],
      [b, 'Report', 'm2'],
    ]);
    expect(
      await sourcesFor([{ target: 'Report', at: 'm1' }], { [a]: 'Report', [b]: 'Report' }),
    ).toEqual([
      [a, 'Report', undefined],
      [b, 'Report', undefined],
    ]);
    // One source cited at two places.
    expect(
      await sourcesFor(
        [
          { target: 'Report', at: 'm1' },
          { target: 'Report', at: 'm2' },
        ],
        { [a]: 'Report' },
      ),
    ).toEqual([[a, 'Report', undefined]]);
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
