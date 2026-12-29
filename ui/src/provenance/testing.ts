// Made-up lines and notes for tests, shaped as the contract says. Imported by tests
// only (here and in other views), so none of it reaches the bundle.

import { createElement, type ReactNode } from 'react';
import { MemoryRouter } from 'react-router';

import { ApiError, type ApiClient, type CallOptions } from '../api/client';
import type {
  Author,
  Link,
  LinksArgs,
  LinksResult,
  NoteLoc,
  ObsLine,
  ReadArgs,
  ReadResult,
  Session,
  ToolName,
} from '../api/generated';
import { SessionContext } from '../app/session-context';
import { SESSION } from '../test/fixtures';
import { noteTitle, rawLine, textByLine } from './note';

export const VAULT = 'team/platform';
export const NOTE = 'decisions/refund-window.md';
export const CHECKSUM = `sha256:ab12cd34${'0'.repeat(56)}`;
export const COMMIT = '3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d';
export const ANCHOR = `code://example.test/acme/payments/src/refund.rs#RefundService.check_window@${COMMIT}`;

export const ADA: Author = {
  id: '1a2b3c4d',
  kind: 'human',
  actor: 'person:ada',
  chain: ['person:ada'],
  owners: {},
  identity_trust: 'local',
  origin: 'record',
};

export const CURSOR: Author = {
  id: '5e6f7a8b',
  kind: 'ai',
  actor: 'agent:cursor-ada',
  chain: ['person:ada', 'agent:cursor-ada'],
  owners: { 'agent:cursor-ada': 'person:ada' },
  identity_trust: 'credential',
  model: 'example/model-1',
  model_trust: 'client-reported',
  harness: 'cursor 1.2',
  harness_trust: 'configured',
  origin: 'record',
};

/** The note's file, one line per entry; line numbers start at 1. */
export const NOTE_TEXT = [
  '---',
  'title: Refund window',
  'type: decision',
  '---',
  '# Refund window',
  '',
  '## Observations',
  '- [decision] The refund window is 30 days #stated (by:ada@1a2b3c4d 2026-11-02) src:[[Pricing review 2026-11-28]] @m4 (2026-11-01)',
  `- [fact] Refunds go through ${ANCHOR} #inferred (by:cursor-ada@5e6f7a8b 2026-11-20) (2026-11-20)`,
  '- [supersedes] The window becomes 45 days, replacing [[Refund window#^d7e2abc9b87a]] #stated (by:ada@1a2b3c4d 2026-11-30) src:[[Pricing review 2026-11-28]] (2026-11-28)',
  '- [note] Customers asked about it',
  '',
  '## Relations',
  '- depends_on [[Payments Platform]]',
  '',
].join('\n');

export function noteLoc(line: number, lineId: string, vault = VAULT, note = NOTE): NoteLoc {
  return { vault, note, checksum: CHECKSUM, lines: [line, line], line_id: lineId };
}

export function obsLine(overrides: Partial<ObsLine> & { loc: NoteLoc }): ObsLine {
  return {
    category: 'fact',
    provenance: 'stated',
    author: ADA,
    sources: [],
    pointers: [],
    anchors: [],
    ...overrides,
  };
}

/** The four observation lines of NOTE_TEXT. */
export const LINES: ObsLine[] = [
  obsLine({
    loc: noteLoc(8, 'd7e2abc9b87a'),
    category: 'decision',
    provenance: 'stated',
    author: ADA,
    written: '2026-11-02',
    date: '2026-11-01',
    valid: { from: '2026-11-01', to: '2026-11-28' },
    sources: [{ target: 'Pricing review 2026-11-28', at: 'm4', resolved: true }],
    write_id: 'w-0001',
    superseded_by: [noteLoc(10, 'a1b2c3d4e5f6')],
  }),
  obsLine({
    loc: noteLoc(9, '7eb7bae91f7a'),
    category: 'fact',
    provenance: 'inferred',
    author: CURSOR,
    written: '2026-11-20',
    date: '2026-11-20',
    valid: { from: '2026-11-20' },
    anchors: [{ anchor: ANCHOR, line: 9, drift: 'changed', basis: 'symbol', head: 'f'.repeat(40) }],
    write_id: 'w-0002',
  }),
  obsLine({
    loc: noteLoc(10, 'a1b2c3d4e5f6'),
    category: 'supersedes',
    provenance: 'stated',
    author: ADA,
    written: '2026-11-30',
    date: '2026-11-28',
    valid: { from: '2026-11-28' },
    sources: [{ target: 'Pricing review 2026-11-28', resolved: true }],
    pointers: [
      { type: 'supersedes', target: 'Refund window', line_id: 'd7e2abc9b87a', resolved: true },
    ],
    write_id: 'w-0003',
  }),
  obsLine({
    loc: noteLoc(11, '0f1e2d3c4b5a'),
    category: 'note',
    provenance: null,
    author: { ...ADA, origin: 'implicit' },
  }),
];

/** `read` of the whole note at `detailed`. */
export const NOTE_READ: ReadResult = {
  loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM },
  text: NOTE_TEXT,
  truncated: false,
  lines: LINES,
};

/** An evidence edge from a line to a note its writer was served. */
export function evidenceEdge(from: NoteLoc, to: NoteLoc): Link {
  return { kind: 'evidence', from, to, depth: 1 };
}

// ---- citations that lead on to others ----

/** A made-up vault for `traceOrigins`: its notes as `read` gives them, and the edges out of each line. */
export interface CitedVault {
  reads: Map<string, ReadResult>;
  /** By `edgesKey`: two notes with the same line share its id. */
  edges: Map<string, Link[]>;
}

export const edgesKey = (note: string, lineId: string) => `${note}#${lineId}`;

/** The recorded answers of examples/source-lineage/lift.jsonl. */
export function recordedVault(jsonl: string): CitedVault {
  const vault: CitedVault = { reads: new Map(), edges: new Map() };
  for (const row of jsonl.trim().split('\n')) {
    const [tool, args, body] = JSON.parse(row) as
      ['read', ReadArgs, ReadResult] | ['links', LinksArgs, LinksResult];
    if (tool === 'read') vault.reads.set(args.note ?? '', body);
    else if (args.kind?.includes('relation')) {
      vault.edges.set(edgesKey(args.note ?? '', args.line_id ?? ''), body.edges ?? []);
    }
  }
  return vault;
}

/** What a client was asked, in order. */
export interface CitedCall {
  tool: ToolName | 'session';
  note?: string | undefined;
  args?: unknown;
  signal?: AbortSignal | undefined;
}

/**
 * A client over `vault`, answering as the server does: `read` by path or title, whole, by
 * lines or up to `max_lines`, and `links` by line, in pages. `before` runs first at each
 * call and may throw.
 */
export function citedClient(
  vault: CitedVault,
  { before, vaults = ['org'] }: { before?: (call: CitedCall) => unknown; vaults?: string[] } = {},
): ApiClient & { asked: CitedCall[] } {
  const asked: CitedCall[] = [];
  const say = async (call: CitedCall) => {
    asked.push(call);
    await before?.(call);
  };
  const base = scriptedClient(() => new Error('not scripted'));
  return {
    ...base,
    asked,
    session: async () => {
      await say({ tool: 'session' });
      return { ...SESSION, vaults: { read: vaults, write: [] } };
    },
    call: (async (tool: ToolName, args: ReadArgs & LinksArgs, options?: CallOptions) => {
      await say({ tool, note: args.note, args, signal: options?.signal });
      const gone = new ApiError(
        404,
        'not_found',
        `no note ${args.note ?? ''} in ${args.vault ?? ''}`,
      );
      if (tool === 'read') {
        const name = args.note ?? '';
        const read = vault.reads.get(name) ?? vault.reads.get(`${name}.md`) ?? named(vault, name);
        if (!read) throw gone;
        // `max_lines` gives the first lines of a note, and says when it has more.
        const text = read.text.replace(/\n$/, '').split('\n');
        const most = args.lines ? text.length : (args.max_lines ?? text.length);
        const lines = read.lines?.filter((l) =>
          args.lines ? l.loc.lines?.[0] === args.lines[0] : (l.loc.lines?.[0] ?? 0) <= most,
        );
        const first =
          text.length > most
            ? { text: `${text.slice(0, most).join('\n')}\n`, truncated: true }
            : {};
        return { ...read, ...(lines ? { lines } : {}), ...first };
      }
      if (tool === 'search') {
        // Only what `traceOrigins` asks: the notes of a file name, grouped by path.
        const glob = (args.path ?? '').replace(/^\*\*\//, '');
        const wanted = new RegExp(
          `(?:^|/)${glob.replace('.', '\\.').replace(/\*/g, '[^/]*')}$`,
          'u',
        );
        const groups = [...vault.reads.keys()]
          .filter((note) => wanted.test(note))
          .map((note) => ({ key: `org:${note}`, count: 1 }));
        const limit = args.limit ?? 20;
        return { more: groups.length > limit, groups: groups.slice(0, limit) };
      }
      if (tool !== 'links') throw new Error(`the trace calls no ${tool}`);
      if (args.kind?.includes('evidence') || args.direction !== 'out')
        return { more: false, edges: [] };
      const edges = vault.edges.get(edgesKey(args.note ?? '', args.line_id ?? ''));
      if (!edges) throw gone;
      const from = Number(args.cursor ?? 0);
      const to = from + (args.limit ?? 20);
      return {
        more: to < edges.length,
        edges: edges.slice(from, to),
        ...(to < edges.length ? { cursor: String(to) } : {}),
      };
    }) as ApiClient['call'],
  };
}

/** The note a title means, else `ambiguous`, as `read` says it: it knows no file names. */
function named(vault: CitedVault, name: string): ReadResult | undefined {
  const all = [...vault.reads.values()];
  const titled = (r: ReadResult) => noteTitle(textByLine(r), 'note' in r.loc ? r.loc.note : '');
  const exact = all.filter((r) => titled(r) === name);
  const found =
    exact.length > 0 ? exact : all.filter((r) => titled(r).toLowerCase() === name.toLowerCase());
  if (found.length < 2) return found[0];
  const message = `${String(found.length)} notes have the title "${name}"`;
  throw new ApiError(409, 'ambiguous', message, {
    error: { code: 'ambiguous', message, candidates: found.map((r) => r.loc) },
  });
}

/** One note of `citingVault`: what its one line cites, by note name; several lines as several lists. */
export type Citing = Record<string, string[] | string[][]>;

/**
 * A vault `org` where note `a` has a line citing `b`, and so on. A name with a `/` is a
 * source, which need not be listed. Line n of note `a` has the id `lineIdOf('a', n)`.
 */
export function citingVault(citing: Citing): CitedVault {
  const vault: CitedVault = { reads: new Map(), edges: new Map() };
  const loc = (name: string): NoteLoc => ({
    vault: 'org',
    note: `${name}.md`,
    checksum: `sha256:${name}`,
  });
  for (const [name, cites] of Object.entries(citing)) {
    const each = (Array.isArray(cites[0]) ? cites : [cites]) as string[][];
    const lines = each.map((targets, i) => {
      const at = {
        ...loc(name),
        lines: [i + 3, i + 3] as [number, number],
        line_id: lineIdOf(name, i),
      };
      vault.edges.set(
        edgesKey(at.note, at.line_id),
        targets.map((t) => ({ kind: 'relation', name: 'src', from: at, to: loc(t), depth: 1 })),
      );
      return obsLine({ loc: at, sources: targets.map((target) => ({ target, resolved: true })) });
    });
    const text = each.map(
      (t) => `- [fact] ${name} says so${t.map((x) => ` src:[[${x}]]`).join('')}`,
    );
    vault.reads.set(`${name}.md`, {
      loc: loc(name),
      text: [`# ${name}`, '', ...text, ''].join('\n'),
      truncated: false,
      lines,
    });
    for (const target of each.flat()) {
      if (!target.includes('/')) continue;
      vault.reads.set(`${target}.md`, {
        loc: loc(target),
        text: `# ${target}\n`,
        truncated: false,
      });
    }
  }
  return vault;
}

export function lineIdOf(name: string, i = 0): string {
  const text = `${name}${String(i)}`;
  return Array.from(text, (c) => c.charCodeAt(0).toString(16))
    .join('')
    .padStart(12, '0')
    .slice(-12);
}

/** A line of a vault with its text: by note, and by id or place. */
export function lineOf(vault: CitedVault, note: string, which: string | number = 0) {
  const read = vault.reads.get(note);
  const line =
    typeof which === 'number'
      ? read?.lines?.[which]
      : read?.lines?.find((l) => l.loc.line_id === which);
  if (!read || !line) throw new Error(`no line ${String(which)} in ${note}`);
  return { line, raw: rawLine(read, line) };
}

// ---- rendering with a session ----

/**
 * A client whose answers come from `answer`, recording every tool call it gets. The
 * lineage reads no view route, so `get` refuses.
 */
export function scriptedClient(
  answer: (tool: ToolName, args: Record<string, unknown>) => unknown,
): ApiClient & { calls: Array<{ tool: ToolName; args: Record<string, unknown> }> } {
  const calls: Array<{ tool: ToolName; args: Record<string, unknown> }> = [];
  return {
    calls,
    session: () => Promise.resolve(SESSION),
    call: (tool, args) => {
      const record = args as unknown as Record<string, unknown>;
      calls.push({ tool, args: record });
      try {
        const result = answer(tool, record);
        return result instanceof Error
          ? Promise.reject(result)
          : (Promise.resolve(result) as Promise<never>);
      } catch (error) {
        return Promise.reject(error instanceof Error ? error : new Error(String(error)));
      }
    },
    get: (route) => Promise.reject(new Error(`no answer for ${route}`)),
    openSession: () => Promise.reject(new Error('the lineage opens no write session')),
    closeSession: () => Promise.reject(new Error('the lineage opens no write session')),
    post: (route) => Promise.reject(new Error(`no answer for ${route}`)),
  };
}

/** `ui` inside a ready session on `client`, and a router at `path`. */
export function withSession(
  ui: ReactNode,
  client: ApiClient,
  {
    path = '/',
    session = SESSION,
    retry = () => undefined,
  }: { path?: string; session?: Session; retry?: () => void } = {},
): ReactNode {
  return createElement(
    SessionContext.Provider,
    {
      value: {
        state: { status: 'ready', session },
        api: client,
        signIn: () => undefined,
        signOut: () => undefined,
        retry,
      },
    },
    createElement(MemoryRouter, { initialEntries: [path] }, ui),
  );
}
