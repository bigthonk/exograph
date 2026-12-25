// Invented data for the tests and the example. The session and the answers are those the
// portable server gave for a new root of one invented person (`exograph init --name alice
// --no-clients`), before and after an agent's first `note_append`. README.md has the steps.

import { ApiError } from '../../api/client';
import type { Session } from '../../api/generated';
import { publishLiveEvent } from '../../live/bus';
import { publishMemoryChange } from '../../live/changes';
import type { LiveEvent } from '../../live/types';
import type { GraphSource } from '../data';
import type { Graph } from '../types';

const VAULTS = [
  'agent/claude-code',
  'agent/claude-desktop',
  'agent/codex',
  'agent/cursor',
  'org',
  'person/alice',
];

export const SESSION: Session = {
  api: 1,
  server: { name: 'exograph', version: '0.1.0' },
  mode: 'local',
  caller: { actor: 'person:alice', chain: ['person:alice'], identity_trust: 'local' },
  vaults: { read: VAULTS, write: ['person/alice', 'org'] },
  tools: ['search', 'read', 'symbol', 'map', 'history', 'links', 'note_append', 'status'],
};

const DAY = '2026-12-25';
export const NOTE = 'projects/fernhill-picnic.md';

export const EMPTY: Graph = {
  edges: [],
  more: false,
  reefs: [],
  ticks: [],
  vaults: VAULTS.map((id) => ({ id, notes: 0 })),
};

export const POPULATED: Graph = {
  ...EMPTY,
  ticks: [DAY],
  vaults: VAULTS.map((id) => ({ id, notes: id === 'person/alice' ? 1 : 0 })),
};

const LISTING: Graph = {
  ...EMPTY,
  ticks: [DAY],
  vaults: [
    {
      id: 'person/alice',
      notes: 1,
      folder_index: [{ path: 'projects', notes: 1 }],
      folders: [
        {
          path: 'projects',
          notes: [
            {
              vault: 'person/alice',
              path: NOTE,
              title: 'Fernhill picnic',
              lines: 1,
              valid_lines: 1,
              prov: { stated: 1, inferred: 0, hunch: 0, none: 0 },
              kinds: { human: 0, ai: 1 },
              categories: ['decision'],
              superseded: 0,
              drifted: 0,
              anchored: false,
              cites: false,
            },
          ],
        },
      ],
      sources: [],
    },
  ],
};

/** The call that wrote the note, as the live stream gives it. */
export const WRITTEN: LiveEvent = {
  seq: 1,
  t: `${DAY}T09:00:00Z`,
  session: 'example',
  tool: 'note_append',
  ok: true,
  ms: 12,
  transport: 'stdio',
  chain: ['person:alice', 'agent:claude-code'],
  subject: { kind: 'note', vault: 'person/alice', note: NOTE },
  write: { vault: 'person/alice', note: NOTE, line_ids: ['58944434dae2'] },
};

/** Failures as the client gives them, with invented wording. */
export const FAILURES = {
  offline: new ApiError(0, 'network', 'The Exograph server could not be reached.'),
  denied: new ApiError(403, 'refused', 'this credential may not read here'),
  busy: new ApiError(503, 'internal', 'the server is busy', undefined, undefined, 5),
  starting: new ApiError(409, 'not_indexed', 'the vaults are not indexed yet'),
};

/**
 * A memory in this page alone, in place of the server. `save` is the assistant's write: the
 * live event comes at once, and the answers have the note after `indexing` ms.
 */
export class LocalMemory implements GraphSource {
  failure: ApiError | null = null;
  asked = 0;
  /** When the note is in the answers (`Date.now()`). */
  indexed = Infinity;

  graph: GraphSource['graph'] = async ({ vault, as_of }) => {
    this.asked += 1;
    // An answer arrives a turn later, as fetch's does.
    await new Promise((resolve) => setTimeout(resolve, 0));
    if (this.failure) throw this.failure;
    const past = as_of !== undefined && as_of < DAY;
    if (past || Date.now() < this.indexed) return EMPTY;
    return vault === undefined ? POPULATED : LISTING;
  };

  save(indexing = 0) {
    this.failure = null;
    this.indexed = Date.now() + indexing;
    publishLiveEvent(WRITTEN);
    publishMemoryChange('write');
  }
}
