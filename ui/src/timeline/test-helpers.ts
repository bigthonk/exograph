// The Harbor case (harbor.ts) behind a whole app: GET /api/graph answers one vault with
// its decision note and two sources, and `read` answers by the note asked for.

import type { ReadArgs, ReadResult, Session, ToolName } from '../api/generated';
import { ApiError } from '../api/client';
import type { FixtureWorld } from '../atlas/fixture';
import { graphClient, type GraphClient } from '../atlas/test-helpers';
import { SESSION } from '../test/fixtures';
import { HARBOR_CALL, HARBOR_NOTE, HARBOR_READ, HARBOR_SYNC, HARBOR_VAULT } from './harbor';

export const HARBOR_SESSION: Session = {
  ...SESSION,
  vaults: { read: [HARBOR_VAULT], write: [] },
};

const SOURCES = [
  { title: 'Harbor sync 2026-02-02', read: HARBOR_SYNC },
  { title: 'Harbor call 2026-02-13', read: HARBOR_CALL },
];

/** A second note of the same folder, none of whose lines has been replaced. */
export const SHIPPING_NOTE = 'decisions/harbor-shipping.md';
const SHIPPING_READ: ReadResult = {
  loc: { vault: HARBOR_VAULT, note: SHIPPING_NOTE, checksum: `sha256:${'5'.repeat(64)}` },
  text: '# Harbor shipping\n\nParcels leave on weekdays.\n',
  truncated: false,
  lines: [],
};

function pathOf(read: ReadResult): string {
  return 'note' in read.loc ? read.loc.note : '';
}

const WORLD: FixtureWorld = {
  // The days a line of the note starts or stops applying.
  ticks: ['2026-02-02', '2026-02-16'],
  vaults: [
    {
      id: HARBOR_VAULT,
      notes: [
        {
          vault: HARBOR_VAULT,
          path: HARBOR_NOTE,
          title: 'Harbor refunds',
          lines: 4,
          valid_lines: 2,
          prov: { stated: 4, inferred: 0, hunch: 0, none: 0 },
          kinds: { human: 0, ai: 0 },
          categories: ['decision', 'supersedes'],
          superseded: 1,
          drifted: 0,
          anchored: false,
          cites: true,
          born: 0,
        },
        {
          vault: HARBOR_VAULT,
          path: SHIPPING_NOTE,
          title: 'Harbor shipping',
          lines: 0,
          valid_lines: 0,
          prov: { stated: 0, inferred: 0, hunch: 0, none: 0 },
          kinds: { human: 0, ai: 0 },
          categories: [],
          superseded: 0,
          drifted: 0,
          anchored: false,
          cites: false,
          born: 0,
        },
      ],
      sources: SOURCES.map(({ title, read }) => ({ title, path: pathOf(read), born: 0 })),
    },
  ],
  reefs: [],
  edges: [],
};

export interface HarborClient extends GraphClient {
  /** Each `read` asked for, by the note it named. */
  reads: string[];
  /** Each `read` asked for, whole. */
  asked: ReadArgs[];
}

/** A vault the session cannot read, which holds a source at the path of Harbor's call. */
export const QUAY_VAULT = 'team/quay';
const QUAY_CALL: ReadResult = {
  loc: { vault: QUAY_VAULT, note: pathOf(HARBOR_CALL), checksum: `sha256:${'6'.repeat(64)}` },
  text: '# Quay call\n\nm1 Bo: the Quay refund limit stays at 20 euros.\n',
  truncated: false,
};

function missing(vault: string, asked: string) {
  return new ApiError(
    404,
    'not_found',
    `no note in vault ${vault} has the path or the title "${asked}"`,
  );
}

/** The title of the Harbor note, as a pointer names it. */
const HARBOR_TITLE = 'Harbor refunds';

/**
 * A signed-in client over the Harbor vault; `note` answers the decision note's `read`,
 * and `others` the `read` of further names, by path or by title: an answer, or the error
 * the call fails with. A `read` answers for the vault it names, and only Harbor's notes
 * are in Harbor: one that names no vault, or another, gets what the server would give.
 */
export function harborClient(
  note: ReadResult = HARBOR_READ,
  others: Readonly<Record<string, ReadResult | Error>> = {},
): HarborClient {
  const client = graphClient({ world: WORLD, session: HARBOR_SESSION });
  const reads: string[] = [];
  const asked: ReadArgs[] = [];
  return {
    ...client,
    reads,
    asked,
    call: ((tool: ToolName, args: unknown) => {
      if (tool === 'links') return Promise.resolve({ more: false, edges: [] });
      if (tool !== 'read') return Promise.reject(new Error(`no answer for ${tool}`));
      const read = args as ReadArgs;
      const name = read.note ?? '';
      reads.push(name);
      asked.push(read);
      if (read.vault === QUAY_VAULT && name === pathOf(HARBOR_CALL)) {
        return Promise.resolve(QUAY_CALL);
      }
      if (read.vault !== HARBOR_VAULT) return Promise.reject(missing(read.vault ?? '', name));
      const other = others[name];
      if (other) return other instanceof Error ? Promise.reject(other) : Promise.resolve(other);
      // The note answers to its path and to its title, as the server resolves both.
      if (name === HARBOR_NOTE || name === HARBOR_TITLE) return Promise.resolve(note);
      if (name === SHIPPING_NOTE) return Promise.resolve(SHIPPING_READ);
      // A source answers to its path and to its title, as the server resolves both.
      const source = SOURCES.find((s) => s.title === name || pathOf(s.read) === name);
      return source ? Promise.resolve(source.read) : Promise.reject(missing(HARBOR_VAULT, name));
    }) as GraphClient['call'],
  };
}

/** `value` without `keys`: a line with a date missing, as the server leaves it out. */
export function without<T extends object, K extends keyof T>(value: T, ...keys: K[]): Omit<T, K> {
  const drop = new Set<PropertyKey>(keys);
  return Object.fromEntries(Object.entries(value).filter(([key]) => !drop.has(key))) as Omit<T, K>;
}
