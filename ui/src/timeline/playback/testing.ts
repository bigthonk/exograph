// Shared by the timelapse's tests: the invented vaults of ../history behind a whole app.

import type { Graph, GraphQuery, LinksArgs, LinksResult, Session } from '../../api/generated';
import { graphClient, type GraphClient } from '../../atlas/test-helpers';
import { SESSION } from '../../test/fixtures';
import type { SyntheticNote, SyntheticServer, SyntheticVaults } from '../history/synthetic';
import { HARBOR, daysFrom } from '../history/testing';

/** The atlas's own first question, of every vault: their names and sizes. */
function overview(vaults: SyntheticVaults, open: (vault: string) => boolean): Graph {
  return {
    vaults: Object.entries(vaults).flatMap(([id, notes]) =>
      open(id) ? [{ id, notes: notes.length, folders: [] }] : [],
    ),
    reefs: [],
    edges: [],
    ticks: ['2026-01-05'],
    more: false,
  };
}

/** The app's client over `server`, for a viewer who can read `read`. */
export function clientOf(
  server: SyntheticServer,
  vaults: SyntheticVaults,
  read: readonly string[],
): GraphClient {
  server.readable = new Set(read);
  const session: Session = { ...SESSION, vaults: { read: [...read], write: [] } };
  const open = (vault: string) => read.includes(vault) && !server.closed.has(vault);
  const client = graphClient({ session });
  return {
    ...client,
    session: () => Promise.resolve({ ...session, vaults: { read: read.filter(open), write: [] } }),
    get: async (route, query, options) => {
      if (route !== 'graph') return client.get(route, query, options);
      const asked: GraphQuery = (query as GraphQuery | undefined) ?? {};
      if (asked.vault !== undefined) return server.get('graph', asked, options) as never;
      await server.onCall({ route: 'graph', query: asked });
      return overview(vaults, open) as never;
    },
    call: (async (tool: 'read', args: never, options: never) => {
      client.calls.push({ tool, args });
      const answer = await server.call(tool, args, options);
      const { note, direction } = args as LinksArgs;
      if ((tool as string) !== 'links' || direction !== 'both') return answer;
      // The synthetic server gives the links of a note's own lines. The real one, asked for
      // both ways, gives those that lead to it too.
      const inward = (vaults[HARBOR] ?? []).flatMap((other) =>
        [...(other.relations ?? []), ...other.lines.flatMap((line) => line.links ?? [])].flatMap(
          (link) =>
            link.note === note && link.vault === undefined
              ? [{ from: { vault: HARBOR, note: other.path }, to: { vault: HARBOR, note } }]
              : [],
        ),
      );
      return { ...answer, edges: [...((answer as unknown as LinksResult).edges ?? []), ...inward] };
    }) as unknown as GraphClient['call'],
  };
}

/** `count` notes, of which each came on one of 40 days and links to the one before it. */
export function fleet(count: number): SyntheticNote[] {
  const days = daysFrom('2026-01-05', 40, 3);
  return Array.from({ length: count }, (_, i) => {
    const day = days[i % days.length] ?? '';
    const before = `yard/${String(i - 1).padStart(5, '0')}.md`;
    return {
      path: `yard/${String(i).padStart(5, '0')}.md`,
      title: `Fleet ${String(i)}`,
      lines: [{ id: `l${String(i)}`, written: day, date: day }],
      relations: i === 0 ? [] : [{ name: 'relates_to', note: before }],
    };
  });
}
