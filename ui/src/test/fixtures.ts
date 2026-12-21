// Made-up answers for tests, shaped as the contract says.

import type { ApiClient } from '../api/client';
import type { GetRouteName, PostRouteName, Session, StatusResult, ToolName } from '../api/generated';
import { TOOLS } from '../api/generated';

export const SESSION: Session = {
  api: 1,
  server: { name: 'exograph', version: '0.0.0-test' },
  mode: 'local',
  caller: { actor: 'person:alice', chain: [], identity_trust: 'local' },
  vaults: { read: ['eng', 'shared'], write: ['eng'] },
  tools: [...TOOLS],
};

export const STATUS: StatusResult = {
  server: {
    version: '0.0.0-test',
    schema: 1,
    role: 'reader',
    principal: 'person:alice',
    vaults: ['eng', 'shared'],
    write_vaults: ['eng'],
  },
  totals: { repos: 1, behind: 0, max_lag_seconds: 0 },
  repos: [{ repo: 'payments', ref: 'main', lag_seconds: 0, blobs: 12, symbols: 40, commits: 3 }],
  vault: {
    notes: 7,
    lines: 120,
    defects: 0,
    drifted: 1,
    rejected_authors: 0,
    skipped: { oversize: 0, unreadable: 0 },
  },
};

/** A call a fake client was made: a read route's query as its `args`. */
export interface FakeCall {
  tool: ToolName | GetRouteName | PostRouteName;
  args: unknown;
  /** The write session it ran in, when it ran in one. */
  session?: string;
}

/**
 * A client that answers from `answers`, by tool or read route, and records the calls
 * made, and the write sessions opened and closed (ids `fake-session-1`, ...).
 */
export function fakeClient(
  answers: Partial<Record<ToolName | GetRouteName, unknown>> = {},
  session: Session | Error = SESSION,
): ApiClient & { calls: FakeCall[]; sessions: { opened: string[]; closed: string[] } } {
  const calls: FakeCall[] = [];
  const sessions = { opened: [] as string[], closed: [] as string[] };
  return {
    calls,
    sessions,
    session: () => (session instanceof Error ? Promise.reject(session) : Promise.resolve(session)),
    openSession: () => {
      const id = `fake-session-${sessions.opened.length + 1}`;
      sessions.opened.push(id);
      return Promise.resolve(id);
    },
    closeSession: (id) => {
      sessions.closed.push(id);
      return Promise.resolve();
    },
    call: (tool, args, options) => {
      calls.push({ tool, args, ...(options?.session ? { session: options.session } : {}) });
      return tool in answers
        ? Promise.resolve(answers[tool] as never)
        : Promise.reject(new Error(`no answer for ${tool}`));
    },
    get: (route, query) => {
      calls.push({ tool: route, args: query });
      return route in answers
        ? Promise.resolve(answers[route] as never)
        : Promise.reject(new Error(`no answer for ${route}`));
    },
    post: (route, body, options) => {
      calls.push({
        tool: route as FakeCall['tool'],
        args: body,
        ...(options?.session ? { session: options.session } : {}),
      });
      return (route as string) in answers
        ? Promise.resolve(answers[route as keyof typeof answers] as never)
        : Promise.reject(new Error(`no answer for ${route}`));
    },
  };
}
