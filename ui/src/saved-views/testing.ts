// A small invented memory that a test edits between two checks, answered as the server
// answers it: `GET /api/graph` in pages, `read` in spans, 404 for a vault out of reach.
// Imported by tests only.

import { ApiError, type ApiClient } from '../api/client';
import type { Graph, GraphNote, GraphQuery, NoteLoc, ObsLine, Session } from '../api/generated';
import { NO_FILTERS, type Filters } from '../atlas/model';
import { HOME, type AtlasLocation } from '../atlas/url';
import { ADA } from '../provenance/testing';
import { SESSION, fakeClient } from '../test/fixtures';
import { bookmarks, save } from './bookmarks';
import { reference, type Pin } from './reference';

export interface TestLine extends Partial<Omit<ObsLine, 'loc'>> {
  id: string;
  text: string;
}
export interface TestNote {
  title: string;
  lines: TestLine[];
}

export const locOf = (vault: string, note: string, id: string): NoteLoc => ({
  vault,
  note,
  checksum: `sha256:${'0'.repeat(64)}`,
  line_id: id,
});

export class Memory {
  session: Session = structuredClone(SESSION);
  /** By vault, by path. */
  vaults: Record<string, Record<string, TestNote>> = { eng: {}, shared: {} };
  pageSize = 200;
  /** Lines to a span of `read`. */
  span = 400;
  /** The answers the server shortens. */
  readonly cut = new Set<'graph' | 'read'>();
  checksum = 'sha256:0';
  /** Runs before each answer; one that throws fails the call. */
  before: (call: { tool: string; vault?: string | undefined; note?: string | undefined }) => void =
    () => undefined;
  readonly calls: Array<{ tool: string; vault?: string | undefined; note?: string | undefined }> =
    [];

  note(vault: string, path: string): TestNote {
    const note = this.vaults[vault]?.[path];
    if (!note) throw new Error(`no note ${path}`);
    return note;
  }

  readonly client: ApiClient = {
    ...fakeClient(),
    session: () => {
      this.answer({ tool: 'session' });
      return Promise.resolve(structuredClone(this.session));
    },
    get: async (route, query) => {
      if (route !== 'graph') throw new Error(`no answer for ${route}`);
      await Promise.resolve();
      return this.graph((query ?? {}) as GraphQuery) as never;
    },
    call: async (tool, args) => {
      if (tool !== 'read') throw new Error(`no answer for ${tool}`);
      await Promise.resolve();
      return this.read(args as { vault: string; note: string; lines?: [number, number] }) as never;
    },
  };

  private answer(call: Parameters<Memory['before']>[0]) {
    this.calls.push(call);
    this.before(call);
  }

  private open(vault: string) {
    const notes = this.session.vaults.read.includes(vault) ? this.vaults[vault] : undefined;
    if (!notes) throw new ApiError(404, 'not_found', `No vault "${vault}".`);
    return notes;
  }

  private graph({ vault = '', cursor }: GraphQuery): Graph {
    this.answer({ tool: 'graph', vault });
    const notes = Object.entries(this.open(vault)).sort(([a], [b]) => (a < b ? -1 : 1));
    const start = Number(cursor ?? 0);
    const end = start + this.pageSize;
    const listed = notes.slice(start, end).map(([path, { title, lines }]): GraphNote => {
      const has = (test: (line: TestLine) => boolean) => lines.filter(test).length;
      return {
        vault,
        path,
        title,
        lines: lines.length,
        valid_lines: lines.length,
        cites: false,
        anchored: false,
        prov: {
          stated: has((l) => (l.provenance ?? 'stated') === 'stated'),
          inferred: has((l) => l.provenance === 'inferred'),
          hunch: has((l) => l.provenance === 'hunch'),
          none: 0,
        },
        kinds: { human: lines.length, ai: 0 },
        categories: [...new Set(lines.map((l) => l.category ?? 'decision'))],
        drifted: has((l) => l.anchors?.some((a) => a.drift !== 'none') ?? false),
        superseded: has((l) => (l.superseded_by?.length ?? 0) > 0),
      };
    });
    const more = end < notes.length;
    return {
      vaults: [{ id: vault, notes: notes.length, folders: [{ path: '', notes: listed }] }],
      reefs: [],
      edges: [],
      ticks: [],
      more,
      ...(this.cut.has('graph') ? { cut: true } : {}),
      ...(more ? { cursor: String(end) } : {}),
    };
  }

  private read({
    vault,
    note: path,
    lines: asked,
  }: {
    vault: string;
    note: string;
    lines?: [number, number];
  }) {
    this.answer({ tool: 'read', vault, note: path });
    const note = this.open(vault)[path];
    if (!note) throw new ApiError(404, 'not_found', `No note "${path}".`);
    const start = asked?.[0] ?? 1;
    const end = Math.min(note.lines.length, start + this.span - 1);
    const part = note.lines.slice(start - 1, end);
    const truncated = end < note.lines.length;
    return {
      loc: {
        ...locOf(vault, path, ''),
        line_id: undefined,
        checksum: this.checksum,
        lines: [start, end],
      },
      text: part.map((l) => `- [${l.category ?? 'decision'}] ${l.text}`).join('\n'),
      truncated,
      ...(this.cut.has('read') ? { cut: true } : {}),
      ...(truncated ? { next: [end + 1, note.lines.length] } : {}),
      lines: part.map(({ id, ...line }, i) => ({
        category: 'decision',
        provenance: 'stated',
        author: ADA,
        sources: [],
        pointers: [],
        anchors: [],
        ...line,
        loc: { ...locOf(vault, path, id), lines: [start + i, start + i] },
      })),
    };
  }
}

/** Saves a view under `name` as the panel does, and gives its bookmark. */
export async function saveView(
  session: Session,
  name: string,
  view: { loc?: Partial<AtlasLocation>; filters?: Partial<Filters>; pins?: Pin[] },
) {
  const fragment = await reference(
    {
      loc: { ...HOME, ...view.loc },
      filters: { ...NO_FILTERS, ...view.filters },
      pins: view.pins ?? [],
      centre: null,
    },
    session.mode,
    [],
  );
  save(session, name, fragment);
  const saved = bookmarks(session).find((item) => item.name === name);
  if (!saved) throw new Error('not saved');
  return saved;
}
