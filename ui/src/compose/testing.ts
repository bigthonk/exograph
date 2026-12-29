// Fakes for composer tests, and for the views that mount a composer (review, activity).
// Imported by tests only, so none of it reaches the bundle.

import { createElement, type ReactNode } from 'react';
import { MemoryRouter } from 'react-router';

import { ApiError, type ApiClient } from '../api/client';
import type {
  AppendResult,
  GetRouteName,
  Hit,
  NoteAppendArgs,
  ObsLine,
  ReadArgs,
  ReadResult,
  SearchArgs,
  Session,
  ToolName,
} from '../api/generated';
import { SessionContext } from '../app/session-context';
import { KeyboardContext, type KeyboardValue } from '../keyboard/context';
import { parseLine } from '../provenance';
import { ADA, CHECKSUM, NOTE, VAULT } from '../provenance/testing';
import { SESSION, STATUS } from '../test/fixtures';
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

/** A signed-in person with a private vault and a team's, as the launch-date story has it. */
export const ALICE: Session = {
  ...SESSION,
  caller: { actor: 'person:alice', chain: ['person:alice'], identity_trust: 'local' },
  vaults: {
    read: ['org', 'person/alice', 'team/launch'],
    write: ['person/alice', 'team/launch'],
  },
};

interface MemoryNote {
  title: string;
  /** The lines above the observations, when they are not the usual ones. */
  head: string[];
  lines: Array<{ id: string; raw: string }>;
}

/**
 * A memory that answers as the server does, for whole journeys: notes by path or title,
 * a checksum that moves with every write, appends that never edit a line, and a search
 * for lines holding every word. `rival` is somebody else's write, behind the page's back.
 */
export function fakeMemory(
  seed: Record<string, { title: string; lines: string[]; head?: string[] }> = {},
  detailLimit = Infinity,
) {
  const notes = new Map<string, MemoryNote>();
  const writes = new Map<string, string>();
  const author = {
    ...ADA,
    ...ALICE.caller,
    harness: `exograph-ui ${ALICE.server.version}`,
    harness_trust: 'client-reported' as const,
  };
  let ids = 0;
  const add = (vault: string, path: string, title: string, raw: string, head?: string[]) => {
    const key = `${vault}\n${path}`;
    const note = notes.get(key) ?? {
      title,
      head: head ?? ['---', `title: ${title}`, '---', `# ${title}`, '', '## Observations'],
      lines: [],
    };
    ids += 1;
    const id = ids.toString(16).padStart(12, '0');
    note.lines.push({ id, raw });
    notes.set(key, note);
    return id;
  };
  for (const [place, note] of Object.entries(seed)) {
    const [vault = '', path = ''] = place.split('\n');
    for (const raw of note.lines) add(vault, path, note.title, raw, note.head);
  }
  const text = (note: MemoryNote) => [...note.head, ...note.lines.map((l) => l.raw)];
  // Of the text, as the server's: a note put back as it was has its old checksum again.
  const checksum = (key: string) => {
    const note = notes.get(key);
    let hash = 0x811c9dc5;
    for (const c of note ? text(note).join('\n') : '') {
      hash = Math.imul(hash ^ (c.codePointAt(0) ?? 0), 0x01000193) >>> 0;
    }
    return `sha256:${hash.toString(16).padStart(64, '0')}`;
  };
  const find = (vault: string, named: string): [string, MemoryNote] | undefined =>
    [...notes].find(
      ([key, note]) =>
        key === `${vault}\n${named}` ||
        // As the server matches a title: whole, in any case.
        (key.startsWith(`${vault}\n`) && note.title.toLowerCase() === named.toLowerCase()),
    );
  const obs = (key: string, index: number, revision = checksum(key)): ObsLine => {
    const [vault = '', path = ''] = key.split('\n');
    const note = notes.get(key);
    const head = note?.head.length ?? 0;
    const { id = '', raw = '' } = note?.lines[index] ?? {};
    const parsed = parseLine(raw);
    const loc = (at: number) => ({
      vault,
      note: path,
      checksum: revision,
      lines: [head + 1 + at, head + 1 + at] as [number, number],
      line_id: note?.lines[at]?.id ?? '',
    });
    const by = (note?.lines ?? []).flatMap((l, at) =>
      l.raw.includes(`#^${id}]]`) && parseLine(l.raw).category === 'supersedes' ? [loc(at)] : [],
    );
    const actor = `person:${parsed.stamp?.name ?? 'alice'}`;
    const write = writes.get(id);
    return {
      loc: loc(index),
      category: parsed.category ?? '',
      provenance: parsed.provenance ?? null,
      author: write ? author : { ...ADA, actor, chain: [actor] },
      ...(write ? { write_id: write, written: '2026-12-18' } : {}),
      sources: parsed.sources.map((s) => ({ ...s, resolved: true })),
      ...(parsed.unsourced === undefined ? {} : { unsourced: parsed.unsourced }),
      pointers: [],
      anchors: [],
      ...(by.length > 0 ? { superseded_by: by } : {}),
    };
  };
  const read = (args: ReadArgs): ReadResult | Error => {
    const found = find(args.vault ?? '', args.note ?? '');
    if (!found) return new ApiError(404, 'not_found', `no note ${args.note ?? ''}`);
    const [key, note] = found;
    const [vault = '', path = ''] = key.split('\n');
    // A part at a time, as the server: from the span asked for, `max_lines` at most.
    const all = text(note);
    const [from, to] = args.lines ?? [1, all.length];
    const end = Math.min(to, all.length, from + (args.max_lines ?? 400) - 1);
    const truncated = end < Math.min(to, all.length);
    const revision = checksum(key);
    return {
      loc: {
        vault,
        note: path,
        checksum: revision,
        // Named whole only when it is, as the server does.
        ...(args.lines || truncated ? { lines: [from, end] as [number, number] } : {}),
      },
      text: `${all.slice(from - 1, end).join('\n')}\n`,
      truncated,
      ...(args.verbosity === 'detailed' && end - from + 1 > detailLimit ? { cut: true } : {}),
      ...(truncated ? { next: [end + 1, to] as [number, number] } : {}),
      ...(args.verbosity === 'detailed'
        ? {
            lines: note.lines
              .map((_, i) => obs(key, i, revision))
              .filter((l) => {
                const at = l.loc.lines?.[0] ?? 0;
                return at >= from && at <= end;
              }),
          }
        : {}),
    };
  };
  const append = (args: NoteAppendArgs): AppendResult | Error => {
    const vault = args.vault ?? '';
    const key = `${vault}\n${args.note}`;
    if (notes.has(key)) {
      if (args.title !== undefined) {
        const message = 'title: the note exists';
        return new ApiError(
          400,
          'invalid_argument',
          message,
          { error: { code: 'invalid_argument', message, field: 'title' } },
          'title',
        );
      }
      if (args.expected_checksum !== checksum(key)) {
        return new ApiError(409, 'stale_checksum', 'the note changed');
      }
    } else if (args.title === undefined) return new ApiError(404, 'not_found', 'no note');
    const written = (args.observations ?? []).map((o) => {
      const cited = (o.sources ?? []).map((s) => ` src:[[${s.title}]]${s.at ? ` @${s.at}` : ''}`);
      const unsourced = o.unsourced ? ` (unsourced - owner fiat, ${o.unsourced})` : '';
      const raw = `- [${o.category}] ${o.text} #${o.provenance} (by:alice@1a2b3c4d 2026-12-18)${cited.join('')}${unsourced} (2026-12-18)`;
      return { line: 0, line_id: add(vault, args.note, args.title ?? '', raw), raw };
    });
    const write = `aaaaaaaaaaaa.${String(writes.size + 1)}`;
    for (const line of written) writes.set(line.line_id, write);
    return {
      vault,
      note: args.note,
      checksum: checksum(key),
      write_id: write,
      author,
      written: written.map(({ line, line_id }) => ({ line, line_id })),
      text: written.map((w) => w.raw),
    };
  };
  const search = (args: SearchArgs) => {
    const words = args.query.toLowerCase().split(/\s+/);
    const hits = [...notes].flatMap(([key, note]) =>
      args.vault && !args.vault.includes(key.split('\n')[0] ?? '')
        ? []
        : note.lines.flatMap<Hit>((l, i) =>
            words.every((w) => l.raw.toLowerCase().includes(w))
              ? [
                  {
                    loc: obs(key, i).loc,
                    scope: 'notes',
                    score: 1,
                    text: [l.raw],
                    line: obs(key, i),
                  },
                ]
              : [],
          ),
    );
    // A page at a time, as the server serves them.
    const from = Number(args.cursor ?? 0);
    const to = from + (args.limit ?? 20);
    const more = hits.length > to;
    return { more, hits: hits.slice(from, to), ...(more ? { cursor: String(to) } : {}) };
  };
  const transport = fakeTransport({ read, append });
  const api = fakeApi((route, args) => {
    if (route === 'status')
      return {
        ...STATUS,
        server: { ...STATUS.server, vaults: ALICE.vaults.read, write_vaults: ALICE.vaults.write },
        author,
      };
    if (route === 'read') return read(args as ReadArgs);
    if (route === 'search') return search(args as SearchArgs);
    if (route === 'graph') {
      const { vault } = args as { vault: string };
      const titled = [...notes].flatMap(([key, note]) =>
        key.startsWith(`${vault}\n`) ? [{ path: key.split('\n')[1] ?? '', title: note.title }] : [],
      );
      return {
        vaults: [
          {
            id: vault,
            notes: titled.length,
            folders: [{ path: 'notes', notes: titled }],
            sources: [{ path: 'sources/launch-call.md', title: 'Launch call 2026-12-17' }],
          },
        ],
        reefs: [],
        edges: [],
        ticks: [],
        more: false,
      };
    }
    return new Error(`unexpected ${route}`);
  });
  api.session = () => Promise.resolve(ALICE);
  return {
    api,
    transport,
    /** The observation lines of a note, as its file holds them. */
    lines: (vault: string, path: string) =>
      (notes.get(`${vault}\n${path}`)?.lines ?? []).map((l) => l.raw),
    /** The id of the line whose text holds `part`. */
    idOf: (part: string) =>
      [...notes.values()].flatMap((n) => n.lines).find((l) => l.raw.includes(part))?.id ?? '',
    /** A line somebody else writes, making the note when it is not there. */
    rival: (vault: string, path: string, raw: string, title = 'Launch date') =>
      add(vault, path, title, raw),
    /** Somebody edits the lines of a note by hand: an edited line is another line. */
    edit: (vault: string, path: string, change: (raw: string) => string) => {
      const note = notes.get(`${vault}\n${path}`);
      for (const line of note?.lines ?? []) {
        const raw = change(line.raw);
        if (raw === line.raw) continue;
        ids += 1;
        Object.assign(line, { raw, id: ids.toString(16).padStart(12, '0') });
      }
    },
    /** Somebody rewrites what stands above a note's observations. */
    rehead: (vault: string, path: string, head: string[]) => {
      const note = notes.get(`${vault}\n${path}`);
      if (note) note.head = head;
    },
    /** Somebody renames a note, in its frontmatter; its path stays. */
    rename: (vault: string, path: string, title: string) => {
      const note = notes.get(`${vault}\n${path}`);
      if (!note) return;
      note.head = note.head.map((l) => l.replace(note.title, title));
      note.title = title;
    },
  };
}
