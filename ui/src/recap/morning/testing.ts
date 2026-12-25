// An invented memory that agents write to while the person is away, for the tests of the
// recap. It answers the three read routes the recap uses, as the contract shapes them, and
// a test changes it between two readings. Imported by tests only.

import { ApiError, type ApiClient } from '../../api/client';
import type {
  Activity,
  ActivityWrite,
  GetQuery,
  GetResult,
  Graph,
  GraphEdge,
  GraphNote,
  Session,
} from '../../api/generated';
import { SESSION, fakeClient } from '../../test/fixtures';

export const HARBOR = 'team/harbor';
export const PRIVATE = 'person/alice';
export const EVENING = Date.parse('2026-12-24T21:00:00Z');
export const MORNING = Date.parse('2026-12-25T07:30:00Z');

export const ALICE: Session = {
  ...SESSION,
  vaults: { read: [HARBOR, PRIVATE], write: [PRIVATE] },
};

/** The two agents of the story, and whom they act for. */
export const SCOUT = 'agent:scout';
export const LEDGER = 'agent:ledger';

interface Vault {
  /** Titles by path. */
  notes: Record<string, string>;
  sources?: Record<string, string>;
  edges: GraphEdge[];
}

/** A write of `actor` at `at`, adding `texts` to `note`. */
export function written(
  id: string,
  at: string,
  actor: string,
  note: string,
  texts: readonly string[],
  vault = HARBOR,
): ActivityWrite {
  return {
    t: at,
    write_id: id,
    vault,
    note,
    author: {
      id: `author-${actor}`,
      kind: 'ai',
      actor,
      chain: [actor, 'person:alice'],
      owners: {},
      identity_trust: 'local',
      origin: 'record',
    },
    lines: texts.map((text, i) => ({
      line_id: `${id}-${String(i)}`,
      category: 'decision',
      provenance: 'stated',
      text,
    })),
  };
}

export function relation(from: string, to: string, name = 'relates_to', vault = HARBOR): GraphEdge {
  return { kind: 'relation', name, from: { vault, note: from }, to: { vault, note: to } };
}

function noteOf(vault: string, path: string, title: string): GraphNote {
  return {
    vault,
    path,
    title,
    lines: 2,
    valid_lines: 2,
    cites: false,
    anchored: false,
    prov: { stated: 2, inferred: 0, hunch: 0, none: 0 },
    kinds: { human: 1, ai: 1 },
    drifted: 0,
    superseded: 0,
    categories: ['decision'],
  };
}

export interface NightMemory extends ApiClient {
  calls: ReturnType<typeof fakeClient>['calls'];
  session: ApiClient['session'];
  vaults: Record<string, Vault>;
  writes: ActivityWrite[];
  /** What the server says of the viewer now: change `vaults.read` to take one away. */
  viewer: Session;
  /** Answers instead of the memory's own, or an error to throw; undefined falls through. */
  override?: ((route: string, query: Record<string, unknown>) => unknown) | undefined;
}

/** The memory on the evening before: three notes of the harbour and a private one. */
export function eveningMemory(): NightMemory {
  const memory: NightMemory = {
    ...fakeClient(),
    vaults: {
      [HARBOR]: {
        notes: {
          'berths.md': 'Berth plan',
          'cranes/east.md': 'East crane',
          'tides.md': 'Tide table',
        },
        sources: { 'sources/pilot-call.md': 'Pilot call' },
        edges: [relation('berths.md', 'tides.md')],
      },
      [PRIVATE]: { notes: { 'diary.md': 'Private diary' }, edges: [] },
    },
    writes: [],
    viewer: ALICE,
    session: () => Promise.resolve(memory.viewer),
    get: async (route, query, options) => {
      memory.calls.push({ tool: route, args: query });
      // An answer comes a turn later, and an aborted call rejects, as fetch does.
      await Promise.resolve();
      if (options?.signal?.aborted) throw new DOMException('Aborted', 'AbortError');
      const asked = (query ?? {}) as Record<string, unknown>;
      const other = memory.override?.(route, asked);
      if (other instanceof Error) throw other;
      const answer: unknown =
        other ?? (route === 'activity' ? activityOf(memory, asked) : graphOf(memory, asked));
      return answer as GetResult[typeof route];
    },
  };
  return memory;
}

function activityOf(memory: NightMemory, { since, until }: GetQuery['activity']): Activity {
  const from = Date.parse(since ?? '');
  const to = Date.parse(until ?? '');
  return {
    writes: memory.writes
      .filter(({ vault }) => memory.viewer.vaults.read.includes(vault))
      .filter(({ t }) => Date.parse(t) >= from && Date.parse(t) <= to)
      .sort((a, b) => Date.parse(b.t) - Date.parse(a.t)),
    more: false,
  };
}

export function graphOf(memory: NightMemory, { vault: id = '' }: GetQuery['graph']): Graph {
  const vault = memory.vaults[id];
  if (!vault || !memory.viewer.vaults.read.includes(id)) {
    throw new ApiError(404, 'not_found', `no vault ${id} that you can read`);
  }
  const folders = new Map<string, GraphNote[]>();
  for (const [path, title] of Object.entries(vault.notes)) {
    const folder = path.includes('/') ? (path.split('/')[0] ?? '') : '';
    folders.set(folder, [...(folders.get(folder) ?? []), noteOf(id, path, title)]);
  }
  return {
    vaults: [
      {
        id,
        notes: Object.keys(vault.notes).length,
        folders: [...folders].map(([path, notes]) => ({ path, notes })),
        sources: Object.entries(vault.sources ?? {}).map(([path, title]) => ({ path, title })),
      },
    ],
    reefs: [],
    edges: vault.edges,
    ticks: [],
    more: false,
  };
}

/**
 * The night: Scout and Ledger both write to the berth plan, Ledger starts a note on pilots
 * and links it, and Scout cites the pilot call. Three writes, five lines, one new note, two
 * new connections, two contributors.
 */
export function overnight(memory: NightMemory): void {
  memory.writes.push(
    written('w1', '2026-12-25T01:10:00Z', SCOUT, 'berths.md', [
      'The east berth closes on Mondays',
      'Ferries use the west berth meanwhile',
    ]),
    written('w2', '2026-12-25T01:10:40Z', LEDGER, 'berths.md', ['The closure costs 400 euros']),
    written('w3', '2026-12-25T04:00:00Z', LEDGER, 'pilots.md', [
      'Pilots board at the outer buoy',
      'Two pilots share the night watch',
    ]),
  );
  const harbor = memory.vaults[HARBOR];
  if (!harbor) throw new Error('no harbour');
  harbor.notes['pilots.md'] = 'Pilot roster';
  harbor.edges = [
    ...harbor.edges,
    relation('pilots.md', 'tides.md', 'depends_on'),
    {
      kind: 'citation',
      from: { vault: HARBOR, note: 'berths.md' },
      to: { vault: HARBOR, note: 'sources/pilot-call.md' },
    },
  ];
}
