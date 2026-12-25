// An invented memory and a server for it, for the tests, the demo and its browser check.
// Every name in it is a planted one: all hold "canary", or a word of `PLANTED`, and none
// may ever turn up in a public file. Not exported from index.ts.

import { ApiError, type ApiClient } from '../../api/client';
import type {
  Graph,
  GraphNote,
  GraphQuery,
  NoteLoc,
  ReadArgs,
  ReadResult,
  Session,
} from '../../api/generated';
import { HARBOR, NOW, TOPICS } from '../../activity/milestones/fixture';
import type { ReviewInput } from '../periods';
import type { SourceLine } from './exclusions';

export const TODAY = '2026-12-25';
export const VAULT = 'team/harbor';
export const SMALL = 'person/alice';
export const HIDDEN = 'team/leviathan';
export const SCOPES = [VAULT, SMALL, 'org'].map((vault) => ({ vault, folder: null }));

/** What no public file, file name, description or request may hold. */
export const PLANTED =
  /canary|harbor|alice|leviathan|scout|juno|courier|refund|swift|onload|https?:|\.md|20\d\d-\d\d|#\^|sha256/i;

export const SESSION: Session = {
  api: 1,
  server: { name: 'exograph', version: '0.0.0-canary' },
  mode: 'hosted',
  caller: { actor: 'person:alice', chain: ['person:alice'], identity_trust: 'credential' },
  vaults: { read: [VAULT, SMALL, 'org'], write: [VAULT] },
  tools: [],
};

const HOSTILE = [
  '<svg onload="document.title=`canary`">',
  '"/><script src="https://canary.invalid/x.js"></script>',
  '\u202Ecanary\u2066 right to left',
  'canary '.repeat(40),
];

interface Note {
  vault: string;
  path: string;
  /** The day its line takes effect. */
  since: string;
  /** Else a neutral one. */
  text?: string;
  title?: string;
  /** The path of what its line cites, and of what it only links to. */
  cites?: string;
  links?: string;
}

/** A source of the harbor vault, whose title says what its path does not. */
export const SOURCE = { path: 'sources/canary-call.md', title: 'Canary salary call' };

function notes(vault: string, count: number, since: string, folder: string): Note[] {
  return Array.from({ length: count }, (_, i) => ({
    vault,
    path: `canary-${folder}/canary-file-${i}.md`,
    since,
  }));
}

/** A server that can change between two calls, as a real one does. */
export class World {
  session: Session = SESSION;
  notes: Note[] = [
    ...notes(VAULT, 15, '2024-05-02', 'old'),
    ...notes(VAULT, 55, '2026-12-22', 'week'),
    ...notes(SMALL, 4, '2024-05-02', 'diary'),
    ...notes('org', 22, '2024-05-02', 'rules'),
    ...notes(HIDDEN, 300, '2024-05-02', 'secret'),
  ];
  /** Every call, by route and vault. */
  calls: string[] = [];
  /** Small, so that a listing takes several pages. */
  pageSize = 25;
  /** What the next calls do instead of answering. */
  broken: Error | null = null;
  /** Set to change an answer on its way out. */
  change: (graph: Graph) => Graph = (graph) => graph;
  changeText: (read: ReadResult) => ReadResult = (read) => read;

  revoke(vault: string) {
    const { read, write } = this.session.vaults;
    const without = (all: readonly string[]) => all.filter((v) => v !== vault);
    this.session = { ...this.session, vaults: { read: without(read), write: without(write) } };
  }

  write(vault = VAULT) {
    const path = `canary-late/canary-${this.notes.length}.md`;
    this.notes = [...this.notes, { vault, path, since: '2026-12-24' }];
  }

  readonly api: Pick<ApiClient, 'get' | 'session' | 'call'> = {
    session: async (options) => {
      await this.turn('session', options?.signal);
      return this.session;
    },
    get: (async (route: string, query: GraphQuery, options?: { signal?: AbortSignal }) => {
      await this.turn(`${route} ${query.vault ?? ''} ${query.as_of ?? ''}`, options?.signal);
      return this.change(this.graph(query));
    }) as ApiClient['get'],
    call: (async (tool: string, args: ReadArgs, options?: { signal?: AbortSignal }) => {
      await this.turn(`${tool} ${args.vault ?? ''} ${args.note ?? ''}`, options?.signal);
      return this.changeText(this.read(args));
    }) as ApiClient['call'],
  };

  private async turn(call: string, signal?: AbortSignal) {
    this.calls.push(call);
    await Promise.resolve();
    signal?.throwIfAborted();
    if (this.broken) throw this.broken;
  }

  private read({ vault = '', note: path = '' }: ReadArgs): ReadResult {
    const note = this.notes.find((n) => n.vault === vault && n.path === path);
    if (!note || !this.session.vaults.read.includes(vault)) {
      throw new ApiError(404, 'not_found', `No note ${path} for you, canary.`);
    }
    return {
      loc: { vault, note: path, checksum: 'canary' },
      text: note.text ?? '- [fact] A neutral line',
      truncated: false,
    };
  }

  private graph({ vault = '', folder, as_of: day = TODAY, cursor }: GraphQuery): Graph {
    if (!this.session.vaults.read.includes(vault)) {
      throw new ApiError(404, 'not_found', `No vault ${vault} for you, canary.`);
    }
    const all = this.notes.filter(
      (n) => n.vault === vault && (folder === undefined || n.path.startsWith(`${folder}/`)),
    );
    const from = Number(cursor ?? 0);
    const page = all.slice(from, from + this.pageSize);
    const more = from + page.length < all.length;
    return {
      vaults: [
        {
          id: vault,
          notes: all.length,
          folders: [{ path: '', notes: page.map((note, i) => summary(note, from + i, day)) }],
          ...(vault === VAULT && from === 0 ? { sources: [SOURCE] } : {}),
        },
      ],
      reefs: [],
      edges: [
        {
          kind: 'relation',
          name: 'canary-relation',
          from: { vault, note: page[0]?.path ?? 'canary.md' },
          to: { vault, note: page.at(-1)?.path ?? 'canary.md' },
        },
        ...page.flatMap(({ path, cites, links }): Graph['edges'] => {
          const from = { vault, note: path };
          return [
            ...(cites ? [{ kind: 'citation' as const, from, to: { vault, note: cites } }] : []),
            ...(links ? [{ kind: 'relation' as const, from, to: { vault, note: links } }] : []),
          ];
        }),
      ],
      ticks: ['2026-12-22'],
      resolved: { input: day, date: day },
      more,
      ...(more ? { cursor: String(from + page.length) } : {}),
    };
  }
}

function summary({ vault, path, since, title }: Note, i: number, day: string): GraphNote {
  const shown = since <= day ? 1 : 0;
  return {
    vault,
    path,
    title: title ?? HOSTILE[i % HOSTILE.length] ?? 'canary',
    lines: 1,
    valid_lines: shown,
    cites: true,
    anchored: false,
    prov: { stated: shown, inferred: 0, hunch: 0, none: 0 },
    kinds: { human: shown, ai: 0 },
    categories: shown ? [i % 5 === 0 ? 'canary-salary' : 'fact'] : [],
    drifted: 0,
    superseded: 0,
  };
}

// ---- the private recap over the same memory ----

const TEXT: Record<string, string> = {
  r2: 'Refunds go through the courier within a day.',
  c3: 'Courier is Swift again after the winter trial.',
  t1: 'High tide closes the ramp twice a week.',
};

const locOf = (id: string): NoteLoc => {
  for (const note of HARBOR.notes.records)
    for (const { loc } of note.lines) if (loc.line_id === id) return loc;
  throw new Error(`no line ${id}`);
};

/** The private half of the props of `RecapReview`. */
export const RECAP = {
  today: TODAY,
  timeZone: 'Europe/Amsterdam',
  coverage: { from: '2026-01-01', through: TODAY, complete: true },
  evidence: [
    {
      theme: 'decision',
      origin: 'new',
      at: '2026-12-23',
      summary: 'Harbor kept Swift as its courier.',
      sources: [locOf('c3')],
    },
    {
      theme: 'connection',
      origin: 'new',
      at: '2026-06-01',
      summary: 'Refunds now follow the courier decision.',
      sources: [locOf('r2'), locOf('c3')],
    },
  ],
  readSource: (loc: NoteLoc): SourceLine => ({
    excerpt: TEXT[loc.line_id ?? ''] ?? `line ${loc.line_id ?? ''}`,
    provenance: 'stated',
    title: 'Harbor courier',
    category: 'decision',
    cites: [],
  }),
  milestones: { history: HARBOR, topics: TOPICS, now: NOW },
} satisfies Pick<ReviewInput, 'evidence' | 'coverage' | 'timeZone'> & {
  today: string;
  readSource: (loc: NoteLoc) => SourceLine;
  milestones: unknown;
};
