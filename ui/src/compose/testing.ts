// Fakes for composer tests, and for the views that mount a composer (review, activity).
// Imported by tests only, so none of it reaches the bundle.

import { createElement, type ReactNode } from 'react';
import { MemoryRouter } from 'react-router';

import { ApiError, type ApiClient } from '../api/client';
import type {
  AppendResult,
  GetRouteName,
  NoteAppendArgs,
  ReadArgs,
  ReadResult,
  Session,
  ToolName,
} from '../api/generated';
import { SessionContext } from '../app/session-context';
import { KeyboardContext, type KeyboardValue } from '../keyboard/context';
import { ADA, CHECKSUM, NOTE, VAULT } from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { WriteTransportContext, type WriteTransport } from './transport';

/** A session that writes the provenance fixtures' vault, as person:ada. */
export const WRITER: Session = {
  ...SESSION,
  caller: { actor: 'person:ada', chain: ['person:ada'], identity_trust: 'local' },
  vaults: { read: [VAULT, 'org'], write: [VAULT] },
};

/** One call a fake transport got. */
export type TransportCall =
  | { op: 'open'; session: string }
  | { op: 'close'; session: string }
  | { op: 'read'; session: string; args: ReadArgs }
  | { op: 'append'; session: string; args: NoteAppendArgs };

export interface FakeTransport extends WriteTransport {
  calls: TransportCall[];
  /** The `note_append` calls, in order. */
  appends: () => Array<{ session: string; args: NoteAppendArgs }>;
}

/** The answer of a write, as the server gives it at `detailed`. */
export function appendResult(
  args: NoteAppendArgs,
  checksum = `sha256:${'9'.repeat(64)}`,
): AppendResult {
  return {
    vault: args.vault ?? VAULT,
    note: args.note,
    checksum,
    write_id: 'w-ui-0001',
    author: { ...ADA, origin: 'record' },
    written: [{ line: 12, line_id: 'feedfacecafe' }],
    text: (args.observations ?? []).map(
      (o) => `- [${o.category}] ${o.text} #stated (by:ada@1a2b3c4d 2026-12-21) (2026-12-21)`,
    ),
  };
}

/**
 * A write transport that answers `read` and `note_append` from the given functions
 * (an Error rejects), numbers its sessions s1, s2, ..., and records every call.
 */
export function fakeTransport({
  read = () => ({
    loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM },
    text: '',
    truncated: false,
  }),
  append = (args) => appendResult(args),
  open,
}: {
  read?: (args: ReadArgs, session: string) => ReadResult | Error;
  append?: (args: NoteAppendArgs, session: string) => AppendResult | Error;
  open?: (n: number) => string | Error;
} = {}): FakeTransport {
  const calls: TransportCall[] = [];
  let opened = 0;
  const settle = <T>(value: T | Error): Promise<T> =>
    value instanceof Error ? Promise.reject(value) : Promise.resolve(value);
  return {
    calls,
    appends: () =>
      calls.flatMap((c) => (c.op === 'append' ? [{ session: c.session, args: c.args }] : [])),
    open: () => {
      opened += 1;
      const id = open ? open(opened) : `s${String(opened)}`;
      if (id instanceof Error) return Promise.reject(id);
      calls.push({ op: 'open', session: id });
      return Promise.resolve(id);
    },
    close: (session) => {
      calls.push({ op: 'close', session });
      return Promise.resolve();
    },
    read: (args, session) => {
      calls.push({ op: 'read', session, args });
      return settle(read(args, session));
    },
    append: (args, session) => {
      calls.push({ op: 'append', session, args });
      return settle(append(args, session));
    },
  };
}

/** One call a fake client got; `session` is the write session its options carried. */
export type ApiCall = { tool: string; args: unknown; session?: string };

/**
 * A typed client that answers tools and read routes from `answer` (an Error rejects).
 * With `sessions`, it also opens and closes write sessions (w1, w2, ...), as the
 * server's `POST /api/session/new` and `DELETE /api/session/<id>` do, and records them
 * in `opened` and `closed`; without, opening one is refused.
 */
export function fakeApi(
  answer: (route: string, args: unknown) => unknown = () => new Error('no answer'),
  { sessions = false }: { sessions?: boolean } = {},
): ApiClient & { calls: ApiCall[]; opened: string[]; closed: string[] } {
  const calls: ApiCall[] = [];
  const opened: string[] = [];
  const closed: string[] = [];
  const reply = (route: string, args: unknown, options?: object) => {
    const session =
      options && 'session' in options && typeof options.session === 'string'
        ? options.session
        : undefined;
    calls.push(session === undefined ? { tool: route, args } : { tool: route, args, session });
    try {
      const value = answer(route, args);
      return value instanceof Error ? Promise.reject(value) : Promise.resolve(value as never);
    } catch (error) {
      return Promise.reject(error instanceof Error ? error : new Error(String(error)));
    }
  };
  const client = {
    calls,
    opened,
    closed,
    session: () => Promise.resolve(WRITER),
    call: (tool: ToolName, args: unknown, options?: object) => reply(tool, args, options),
    get: (route: GetRouteName, query?: unknown, options?: object) =>
      reply(route, query ?? {}, options),
    post: (route: string, body: unknown, options?: object) => reply(route, body, options),
    openSession: () => {
      if (!sessions) {
        return Promise.reject(new ApiError(503, 'refused', 'this fake opens no write session'));
      }
      const id = `w${String(opened.length + 1)}`;
      opened.push(id);
      return Promise.resolve(id);
    },
    closeSession: (id: string) => {
      closed.push(id);
      return Promise.resolve();
    },
  };
  return client as ApiClient & typeof client;
}

const KEYBOARD: KeyboardValue = {
  characterKeys: true,
  setCharacterKeys: () => undefined,
  overlayOpen: false,
  openKeyboardMap: () => undefined,
};

/** `ui` signed in as `session`, with `api`, a write transport, the frame's keyboard and a router. */
export function signedIn(
  ui: ReactNode,
  {
    api = fakeApi(),
    transport,
    session = WRITER,
    path = '/',
    keyboard = KEYBOARD,
  }: {
    api?: ApiClient;
    transport?: WriteTransport;
    session?: Session;
    path?: string;
    keyboard?: KeyboardValue;
  } = {},
): ReactNode {
  const routed = createElement(MemoryRouter, { initialEntries: [path] }, ui);
  const keyed = createElement(KeyboardContext.Provider, { value: keyboard }, routed);
  const written = transport
    ? createElement(WriteTransportContext.Provider, { value: transport }, keyed)
    : keyed;
  return createElement(
    SessionContext.Provider,
    {
      value: {
        state: { status: 'ready', session },
        api,
        signIn: () => undefined,
        signOut: () => undefined,
        retry: () => undefined,
      },
    },
    written,
  );
}
