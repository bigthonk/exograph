// Invented vaults, answered as the server answers GET /api/graph, `read` and `links`: for
// the tests and the example. The answers are worked out from the lines, with the server's
// own habits kept, since the reader is there to deal with them: `as_of` keeps a relation
// once both notes have a line that applies, a link outside the observation lines is there
// on every day, and `valid.to` and `superseded_by` are today's. history.server.test.js
// holds this against a real server.

import { ApiError } from '../../api/client';
import type {
  Graph,
  GraphEdge,
  GraphNote,
  GraphQuery,
  Link,
  LinksArgs,
  LinksResult,
  NoteLoc,
  ObsLine,
  ReadArgs,
  ReadResult,
} from '../../api/generated';
import { topFolder } from '../../atlas/model';
import { span } from '../model';
import type { HistorySource } from './listing';

export interface SyntheticLink {
  /** A relation's type; none for a citation (a path under sources/) or an anchor. */
  name?: string;
  /** A note's path, of this vault unless `vault` says another. */
  note?: string;
  vault?: string;
  repo?: string;
}

export interface SyntheticLine {
  id: string;
  /** The stamp: a day, a month or a year. */
  written?: string;
  /** The observation date. */
  date?: string;
  /** The line's own `@effective` range. */
  effective?: { from: string; to?: string };
  /** The line it replaces: `<path>#<id>`, of the same vault. */
  supersedes?: string;
  links?: readonly SyntheticLink[];
  /** `fact` when not given; a line that replaces another is `supersedes`. */
  category?: string;
  /** `stated` when not given. */
  provenance?: 'stated' | 'inferred' | 'hunch';
}

export interface SyntheticNote {
  path: string;
  title?: string;
  lines: readonly SyntheticLine[];
  /** Links of its Relations section, which no observation line carries. */
  relations?: readonly SyntheticLink[];
}

export type SyntheticVaults = Record<string, readonly SyntheticNote[]>;

/** One request, as the reader made it. */
export type SyntheticCall =
  | { route: 'graph'; query: GraphQuery }
  | { route: 'read'; args: ReadArgs }
  | { route: 'links'; args: LinksArgs };

const FIRST_LINE = 5;

function countOf(lines: readonly SyntheticLine[]) {
  const counts = { stated: 0, inferred: 0, hunch: 0 };
  for (const { provenance = 'stated' } of lines) counts[provenance] += 1;
  return counts;
}

const categoryOf = (line: SyntheticLine) =>
  line.supersedes === undefined ? (line.category ?? 'fact') : 'supersedes';

export class SyntheticServer implements HistorySource {
  readonly calls: SyntheticCall[] = [];
  /** The most requests there were at once. */
  peak = 0;
  /** Requests that were called off before their answer. */
  cancelled = 0;
  /** Vaults the viewer may read; all of them when not set. */
  readable: ReadonlySet<string> | null = null;
  /** Those of them that closed since. */
  readonly closed = new Set<string>();
  /** The server's own day: what a listing without `as_of` counts as valid. */
  today = '2026-12-31';
  /** Runs before each answer: hold it, fail it, or change the vaults under it. */
  onCall: (call: SyntheticCall) => unknown = () => undefined;
  /** Rewrites a graph answer on its way out. */
  rewrite: (graph: Graph, query: GraphQuery) => Graph = (graph) => graph;
  pageNotes = 200;
  private running = 0;
  /** Bumped by `edit`: cursors given before it have expired. */
  private version = 0;

  constructor(private vaults: SyntheticVaults) {}

  edit(vaults: SyntheticVaults) {
    this.vaults = vaults;
    this.version += 1;
  }

  get: HistorySource['get'] = async (route, query, options) => {
    if (route !== 'graph') throw new Error(`no answer for ${route}`);
    const asked: GraphQuery = (query as GraphQuery | undefined) ?? {};
    const answer = await this.answer({ route: 'graph', query: asked }, options?.signal, () =>
      this.rewrite(this.graph(asked), asked),
    );
    return answer as never;
  };

  call: HistorySource['call'] = async (tool, args, options) => {
    if (tool === 'read') {
      const asked = args as ReadArgs;
      const read = () => this.read(asked);
      return (await this.answer({ route: 'read', args: asked }, options?.signal, read)) as never;
    }
    if (tool !== 'links') throw new Error(`no answer for ${tool}`);
    const asked = args as LinksArgs;
    const links = () => this.links(asked);
    return (await this.answer({ route: 'links', args: asked }, options?.signal, links)) as never;
  };

  private async answer<T>(
    call: SyntheticCall,
    signal: AbortSignal | undefined,
    work: () => T,
  ): Promise<T> {
    this.calls.push(call);
    this.running += 1;
    this.peak = Math.max(this.peak, this.running);
    let abort = () => {};
    const aborted = new Promise<never>((_, reject) => {
      abort = () => {
        this.cancelled += 1;
        reject(new DOMException('Aborted', 'AbortError'));
      };
      signal?.addEventListener('abort', abort, { once: true });
    });
    try {
      await Promise.race([aborted, Promise.resolve().then(() => this.onCall(call))]);
      return work();
    } finally {
      signal?.removeEventListener('abort', abort);
      this.running -= 1;
    }
  }

  // ---- what the lines say ----

  private opens(vault: string): boolean {
    return !this.closed.has(vault) && (this.readable?.has(vault) ?? true);
  }

  private notesOf(vault: string): readonly SyntheticNote[] {
    const notes = this.opens(vault) ? this.vaults[vault] : undefined;
    if (!notes) throw new ApiError(404, 'not_found', `no vault "${vault}" that you can read`);
    return notes;
  }

  private laterLines(vault: string, note: string, id: string) {
    return this.notesOf(vault).flatMap((other) =>
      other.lines
        .filter((line) => line.supersedes === `${note}#${id}`)
        .map((line) => ({ note: other, line })),
    );
  }

  private startOf(line: SyntheticLine): string | undefined {
    return span(line.effective?.from ?? line.date)?.first;
  }

  private validity(vault: string, note: string, line: SyntheticLine) {
    const from = this.startOf(line);
    const ends = this.laterLines(vault, note, line.id).flatMap(
      ({ line: by }) => this.startOf(by) ?? span(by.written)?.first ?? [],
    );
    const to = line.effective?.to ?? ends.sort()[0];
    return { from, to };
  }

  private applies(vault: string, note: string, line: SyntheticLine, day: string): boolean {
    const { from, to } = this.validity(vault, note, line);
    return from !== undefined && from <= day && (to === undefined || day < to);
  }

  // ---- GET /api/graph ----

  private graph({ vault = '', folder, as_of: day, cursor }: GraphQuery): Graph {
    const all = [...this.notesOf(vault)].sort((a, b) => (a.path < b.path ? -1 : 1));
    const notes = all.filter((n) => folder === undefined || n.path.startsWith(`${folder}/`));
    const start = this.startOfPage(cursor);
    const page = notes.slice(start, start + this.pageNotes);
    const counts = (note: SyntheticNote) =>
      note.lines.filter((l) => day === undefined || this.applies(vault, note.path, l, day));
    const ticks = notes.flatMap((note) =>
      counts(note).flatMap((line) => {
        const { from, to } = this.validity(vault, note.path, line);
        return [from, to].filter((tick) => tick !== undefined);
      }),
    );
    const folders = new Map<string, GraphNote[]>();
    for (const note of page) {
      const lines = counts(note);
      const top = topFolder(note.path);
      const summary: GraphNote = {
        vault,
        path: note.path,
        title: note.title ?? note.path,
        lines: note.lines.length,
        valid_lines: note.lines.filter((l) => this.applies(vault, note.path, l, day ?? this.today))
          .length,
        cites: false,
        anchored: false,
        prov: { ...countOf(lines), none: 0 },
        kinds: { human: lines.length, ai: 0 },
        categories: [...new Set(lines.map(categoryOf))].sort(),
        drifted: 0,
        superseded: note.lines.filter((l) => this.laterLines(vault, note.path, l.id).length > 0)
          .length,
      };
      folders.set(top, [...(folders.get(top) ?? []), summary]);
    }
    const end = start + page.length;
    const more = end < notes.length;
    return {
      vaults: [
        {
          id: vault,
          notes: notes.length,
          folders: [...folders].map(([path, list]) => ({ path, notes: list })),
        },
      ],
      reefs: [],
      edges: this.edges(vault, page, day),
      ticks: [...new Set(ticks)].sort(),
      ...(day === undefined ? {} : { resolved: { input: day, date: day } }),
      more,
      ...(more ? { cursor: `${String(this.version)}:${String(end)}` } : {}),
    };
  }

  private edges(vault: string, page: readonly SyntheticNote[], day: string | undefined) {
    const appliesAt = (id: string, path: string) =>
      day === undefined ||
      (this.vaults[id] ?? []).some(
        (n) => n.path === path && n.lines.some((l) => this.applies(id, path, l, day)),
      );
    const edges = new Map<string, GraphEdge>();
    for (const note of page) {
      const from = { vault, note: note.path };
      const carried = [
        ...note.lines.flatMap((line) => (line.links ?? []).map((link) => ({ link, line }))),
        ...(note.relations ?? []).map((link) => ({ link, line: undefined })),
      ];
      for (const { link, line } of carried) {
        const to = { vault: link.vault ?? vault, note: link.note ?? '' };
        if (link.repo === undefined && !this.opens(to.vault)) continue;
        // The server's rule: a relation is not dated by its own line.
        const there =
          link.name === undefined
            ? day === undefined || !line || this.applies(vault, note.path, line, day)
            : appliesAt(vault, note.path) && appliesAt(to.vault, to.note);
        if (!there) continue;
        const edge: GraphEdge =
          link.repo !== undefined
            ? { kind: 'anchor', from, to: { repo: link.repo } }
            : link.name === undefined
              ? { kind: 'citation', from, to }
              : { kind: 'relation', name: link.name, from, to };
        edges.set(JSON.stringify(edge), edge);
      }
    }
    return [...edges.values()];
  }

  // ---- read and links ----

  private noteAt(vault: string, path: string): SyntheticNote {
    const note = this.notesOf(vault).find((n) => n.path === path);
    if (!note) throw new ApiError(404, 'not_found', `no note in vault ${vault} has the path`);
    return note;
  }

  private locOf(vault: string, note: SyntheticNote, id?: string): NoteLoc {
    const loc = { vault, note: note.path, checksum: `sha256:${JSON.stringify(note)}` };
    const at = note.lines.findIndex((l) => l.id === id) + FIRST_LINE;
    return id === undefined ? loc : { ...loc, line_id: id, lines: [at, at] };
  }

  private obsLine(vault: string, note: SyntheticNote, line: SyntheticLine): ObsLine {
    const { from, to } = this.validity(vault, note.path, line);
    const by = this.laterLines(vault, note.path, line.id);
    return {
      loc: this.locOf(vault, note, line.id),
      category: categoryOf(line),
      provenance: line.provenance ?? 'stated',
      author: {
        id: '00000000',
        kind: 'human',
        actor: 'person:ada',
        chain: ['person:ada'],
        owners: {},
        identity_trust: 'local',
        origin: 'record',
      },
      ...(line.written === undefined ? {} : { written: line.written }),
      ...(line.date === undefined ? {} : { date: line.date }),
      ...(from === undefined ? {} : { valid: { from, ...(to === undefined ? {} : { to }) } }),
      sources: [],
      pointers: [],
      anchors: [],
      ...(by.length === 0
        ? {}
        : { superseded_by: by.map((b) => this.locOf(vault, b.note, b.line.id)) }),
    };
  }

  private read({ vault = '', note: path = '', lines, max_lines: max = 400 }: ReadArgs): ReadResult {
    const note = this.noteAt(vault, path);
    const last = note.lines.length + FIRST_LINE - 1;
    const first = lines?.[0] ?? 1;
    const end = Math.min(last, first + max - 1);
    const text = [
      ...Array.from({ length: FIRST_LINE - 1 }, () => ''),
      ...note.lines.map(({ id, effective: own }) => {
        const range = !own ? '' : own.to ? `@effective[${own.from},${own.to}) ` : '';
        return `- [fact] ${range}line ${id}`;
      }),
    ];
    const within = ({ loc }: ObsLine) =>
      (loc.lines?.[0] ?? 0) >= first && (loc.lines?.[0] ?? 0) <= end;
    return {
      loc: { ...this.locOf(vault, note), lines: [first, end] },
      text: text.slice(first - 1, end).join('\n'),
      truncated: end < last,
      ...(end < last ? { next: [end + 1, last] as [number, number] } : {}),
      lines: note.lines.map((line) => this.obsLine(vault, note, line)).filter(within),
    };
  }

  private links({ vault = '', note: path = '', limit = 50, cursor }: LinksArgs): LinksResult {
    const note = this.noteAt(vault, path);
    const linkOf = (link: SyntheticLink, id?: string): Link => ({
      kind: link.repo === undefined ? 'relation' : 'anchor',
      depth: 1,
      from: this.locOf(vault, note, id),
      to:
        link.repo === undefined
          ? { vault: link.vault ?? vault, note: link.note ?? '', checksum: 'sha256:0' }
          : { repo: link.repo },
      ...(link.repo === undefined ? { name: link.name ?? 'src' } : {}),
    });
    const edges = [
      ...note.lines.flatMap((line) => (line.links ?? []).map((link) => linkOf(link, line.id))),
      ...(note.relations ?? []).map((link) => linkOf(link)),
    ];
    // As in the graph, a link into a vault that the viewer may not read is not told.
    const told = edges.filter(({ to }) => !('vault' in to) || this.opens(to.vault));
    const start = this.startOfPage(cursor);
    const end = start + limit;
    const more = end < told.length;
    return {
      more,
      edges: told.slice(start, end),
      ...(more ? { cursor: `${String(this.version)}:${String(end)}` } : {}),
    };
  }

  private startOfPage(cursor: string | undefined): number {
    const [version, offset] = (cursor ?? `${String(this.version)}:0`).split(':').map(Number);
    if (version !== this.version) throw new ApiError(410, 'cursor_expired', 'expired');
    return offset ?? 0;
  }
}
