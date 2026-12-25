// A made-up memory behind the tools the focused search calls (`search`, `links`,
// `read`), so its tests ask what the server is asked: every answer is worked out from the
// same few notes, and each call is recorded.

import { ApiError } from '../../api/client';
import type {
  Link,
  LinksArgs,
  NoteLoc,
  ObsLine,
  ReadArgs,
  SearchArgs,
  StatusResult,
  SymbolArgs,
  SymbolInfo,
  ToolName,
} from '../../api/generated';
import { holdsOn } from '../../provenance';
import { noteKey } from '../layout';
import { STATUS } from '../../test/fixtures';

export interface FakeLine {
  text: string;
  /** The server names no line for what this one carries. */
  unnamed?: boolean;
  /** Titles of the notes it cites, and its code anchors. */
  cites?: string[];
  anchors?: string[];
  from?: string;
  to?: string;
  /** Replacement line indices, reported on the search hit. */
  replacedBy?: Array<{ title?: string; index: number; cut?: true }>;
  /** The server shortened the hit. */
  cut?: true;
  provenance?: 'stated' | 'inferred' | 'hunch';
}

export interface FakeNote {
  vault?: string;
  path: string;
  title: string;
  lines: FakeLine[];
  /** `[type, title]` of each relation. */
  relations?: Array<[string, string]>;
}

const SUM = `sha256:${'0'.repeat(64)}`;

const SHOP = 'example.test/shop';

export function anchorOf(symbol: string, repo = SHOP): string {
  return `code://${repo}/src/${symbol}.rs#${symbol}@${'ab12'.repeat(10)}`;
}

export class FakeMemory {
  readonly calls: Array<{ tool: ToolName; args: Record<string, unknown> }> = [];
  peak = 0;
  private running = 0;
  /** Asked before each answer: a rejection is the call's failure, a promise its delay. */
  before: (tool: ToolName, args: Record<string, unknown>) => Promise<void> | void = () => undefined;
  /** Answers even a call that was called off, as a transport may. */
  deaf = false;
  /** Vaults the caller may no longer read. */
  readonly closed = new Set<string>();
  /** Titles the search has no index of yet, though they can be read. */
  readonly unindexed = new Set<string>();
  /** The most lines a read holds. */
  longest = Infinity;
  /** The definitions the code index holds, by name; a search of code finds them too. */
  readonly code: SymbolInfo[] = [];
  /** Added to every search answer. */
  extra: Record<string, unknown> = {};

  status: StatusResult = STATUS;

  /** The repository its anchors are to. */
  repo = SHOP;

  constructor(private readonly all: FakeNote[]) {}

  get notes(): FakeNote[] {
    return this.all.filter((n) => !this.closed.has(n.vault ?? 'org'));
  }

  add(note: FakeNote) {
    this.all.push(note);
  }

  remove(title: string) {
    this.all.splice(this.all.indexOf(this.byTitle(title)), 1);
  }

  key(title: string): string {
    const note = this.byTitle(title);
    return noteKey(note.vault ?? 'org', note.path);
  }

  private byTitle(title: string): FakeNote {
    const note = this.notes.find((n) => n.title === title);
    if (!note) throw new Error(`no note ${title}`);
    return note;
  }

  private loc(note: FakeNote, line?: number): NoteLoc {
    return {
      vault: note.vault ?? 'org',
      note: note.path,
      checksum: SUM,
      ...(line === undefined
        ? {}
        : { line_id: `${note.path}:${line}`, lines: [line + 3, line + 3] }),
    };
  }

  private line(note: FakeNote, i: number): ObsLine {
    const line = note.lines[i];
    if (!line) throw new Error('no line');
    return {
      loc: this.loc(note, i),
      category: 'rule',
      provenance: line.provenance ?? 'stated',
      author: {
        id: '0badcafe',
        kind: 'human',
        actor: 'person:mira',
        chain: ['person:mira'],
        owners: {},
        identity_trust: 'local',
        origin: 'record',
      },
      ...(line.from
        ? { date: line.from, valid: { from: line.from, ...(line.to ? { to: line.to } : {}) } }
        : {}),
      sources: (line.cites ?? []).map((target) => ({ target, resolved: true })),
      pointers: [],
      anchors: (line.anchors ?? []).map((anchor) => ({
        anchor,
        line: i + 3,
        drift: 'none',
        basis: 'symbol',
      })),
    };
  }

  private links(): Link[] {
    return this.notes.flatMap((note) => [
      ...note.lines.flatMap((line, i): Link[] => [
        ...(line.cites ?? [])
          .filter((title) => this.notes.some((n) => n.title === title))
          .map((title): Link => ({
            kind: 'relation',
            name: 'src',
            depth: 1,
            from: this.loc(note, line.unnamed ? undefined : i),
            to: this.loc(this.byTitle(title)),
          })),
        ...(line.anchors ?? []).map((anchor): Link => {
          const symbol = /#(\w+)@/.exec(anchor)?.[1] ?? '';
          return {
            kind: 'anchor',
            depth: 1,
            from: this.loc(note, line.unnamed ? undefined : i),
            to: {
              repo: this.repo,
              path: `src/${symbol}.rs`,
              commit: 'ab12'.repeat(10),
              symbol,
            },
            drift: { anchor, line: i, drift: 'none', basis: 'symbol' },
          };
        }),
      ]),
      ...(note.relations ?? []).map(([name, title]): Link => ({
        kind: 'relation',
        name,
        depth: 1,
        from: this.loc(note),
        to: this.loc(this.byTitle(title)),
      })),
    ]);
  }

  private searchCode(args: SearchArgs) {
    const found = args.group_by ? [] : this.code.filter((s) => s.name === args.query);
    const hits = found.map(({ loc }) => ({ loc, scope: 'code', score: 1 }));
    return { hits, groups: [], more: false };
  }

  private search(args: SearchArgs) {
    if (args.scope?.join() === 'code') return this.searchCode(args);
    const words = args.query.toLowerCase().split(/\s+/);
    const hits = this.notes.flatMap((note) =>
      note.lines.flatMap((line, i) => {
        if (this.unindexed.has(note.title)) return [];
        if (!words.every((w) => line.text.toLowerCase().includes(w))) return [];
        const parsed = this.line(note, i);
        if (args.as_of && !(parsed.valid && holdsOn(parsed, args.as_of))) return [];
        if (args.vault && ![args.vault].flat().includes(parsed.loc.vault)) return [];
        return [
          {
            loc: parsed.loc,
            scope: 'notes',
            score: 1,
            line: parsed,
            ...(line.cut ? { cut: true } : {}),
            ...(line.replacedBy === undefined
              ? {}
              : {
                  superseded_by: line.replacedBy.map(({ title, index, cut }) => ({
                    ...this.loc(title ? this.byTitle(title) : note, index),
                    ...(cut ? { cut } : {}),
                  })),
                }),
            text: [`- [rule] ${line.text} #stated`],
          },
        ];
      }),
    );
    const at = Number(args.cursor ?? 0);
    const end = at + (args.limit ?? 20);
    const more = end < hits.length;
    return {
      hits: hits.slice(at, end),
      more,
      ...(more ? { cursor: String(end) } : {}),
      vaults: ['org'],
      ...this.extra,
    };
  }

  private read(args: ReadArgs) {
    const note = this.notes.find(
      (n) => n.path === args.note && (n.vault ?? 'org') === (args.vault ?? 'org'),
    );
    if (!note) throw new ApiError(404, 'not_found', 'no such note');
    return {
      loc: this.loc(note),
      text: `# ${note.title}\n`,
      truncated: note.lines.length > this.longest,
      lines: note.lines.slice(0, this.longest).map((_, i) => this.line(note, i)),
    };
  }

  answer(tool: ToolName, args: unknown): unknown {
    if (tool === 'search') return this.search(args as SearchArgs);
    if (tool === 'read') return this.read(args as ReadArgs);
    if (tool === 'links') {
      const { vault, note, limit = 20, cursor } = args as LinksArgs;
      const at = (end: Link['from']) => 'note' in end && end.note === note && end.vault === vault;
      const edges = this.links().filter((l) => at(l.from) || at(l.to));
      const start = Number(cursor ?? 0);
      const more = edges.length > start + limit;
      return {
        edges: edges.slice(start, start + limit),
        more,
        ...(more ? { cursor: String(start + limit) } : {}),
      };
    }
    if (tool === 'symbol') {
      const { name } = args as SymbolArgs;
      const symbols = this.code.filter((s) => s.name === name);
      if (symbols.length === 0) throw new ApiError(404, 'not_found', `no symbol named "${name}"`);
      return { symbols, more: false, exhaustive: true };
    }
    // The code view, of which these tests ask only that it opens.
    if (tool === 'map') throw new ApiError(404, 'not_found', 'no such place');
    // The page lists the repositories beside the map.
    if (tool === 'status') return this.status;
    throw new Error(`no answer for ${tool}`);
  }

  readonly call = async (
    tool: ToolName,
    args: unknown,
    options?: { signal?: AbortSignal },
  ): Promise<never> => {
    this.calls.push({ tool, args: args as Record<string, unknown> });
    this.running += 1;
    this.peak = Math.max(this.peak, this.running);
    try {
      await this.before(tool, args as Record<string, unknown>);
      await Promise.resolve();
      if (options?.signal?.aborted && !this.deaf) throw new DOMException('Aborted', 'AbortError');
      return this.answer(tool, args) as never;
    } finally {
      this.running -= 1;
    }
  };

  count(tool: ToolName): number {
    return this.calls.filter((c) => c.tool === tool).length;
  }
}

/**
 * The case of issue 564: three notes on the retry budget, of which two cite one source,
 * one points to code and one stands alone, beside a glossary many other notes relate to.
 */
export function threeHits(): FakeNote[] {
  return [
    {
      path: 'services/client-retries.md',
      title: 'Client retries',
      lines: [
        {
          text: 'The client spends its retry budget first',
          cites: ['Outage review'],
          anchors: [anchorOf('spend_budget')],
          from: '2026-10-20',
        },
      ],
    },
    {
      path: 'decisions/gateway-limits.md',
      title: 'Gateway limits',
      lines: [
        {
          text: 'The gateway holds a retry budget of ten percent',
          cites: ['Outage review'],
          from: '2026-10-21',
        },
      ],
    },
    {
      path: 'runbooks/batch-import.md',
      title: 'Batch import rules',
      lines: [{ text: 'Batch import has no retry budget', from: '2026-11-03' }],
    },
    {
      path: 'sources/outage-review.md',
      title: 'Outage review',
      lines: [],
    },
    { path: 'glossary/harbor.md', title: 'Harbor glossary', lines: [{ text: 'Words we use' }] },
    ...Array.from({ length: 30 }, (_, i): FakeNote => ({
      path: `incidents/${i}.md`,
      title: `Incident ${i}`,
      lines: [{ text: `Berth ${i} was closed` }],
      relations: [['relates_to', 'Harbor glossary']],
    })),
  ];
}
