// Made-up lines and notes for tests, shaped as the contract says. Imported by tests
// only (here and in other views), so none of it reaches the bundle.

import { createElement, type ReactNode } from 'react';
import { MemoryRouter } from 'react-router';

import type { ApiClient } from '../api/client';
import type {
  Author,
  Link,
  NoteLoc,
  ObsLine,
  ReadResult,
  Session,
  ToolName,
} from '../api/generated';
import { SessionContext } from '../app/session-context';
import { SESSION } from '../test/fixtures';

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
