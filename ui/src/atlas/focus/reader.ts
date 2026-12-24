// Reads what a search on the map shows: the notes that match, from `search`; how they
// connect, from `links`; and, from `read`, the titles and the lines that say whether a
// connection holds on the day shown. It asks the server, so it covers every note the
// caller may read and not only the ones drawn. Nothing is invented: every edge is one the
// server answered, and every note it could not read is said to be missing.

import { ApiError, type ApiClient } from '../../api/client';
import type { Hit, Link, NoteLoc, ObsLine, ReadResult, SearchResult } from '../../api/generated';
import { anchorFor, noteTitle, textByLine, type DriftState } from '../../provenance';
import { filterHits } from '../../search/filters';
import { toSearchArgs, type SearchState } from '../../search/grammar';
import { isNoteLoc } from '../../search/loc';
import { noteKey } from '../layout';
import { linesOn, narrows, notePasses, placePasses } from './facets';

/** Matching notes shown at first, and added by each "Show more results". */
export const HITS_STEP = 12;
/** Connected nodes shown beside the matches at first. */
export const CONTEXT_CAP = 12;
/** Of those, the most that only one match connects to, for each match. */
export const OWN_CAP = 3;
/** Connections added by each "Show more" on one match. */
export const MORE_STEP = 6;
/** Calls in flight at once. */
export const IN_FLIGHT = 4;
/** Hits asked for in one page of `search`, and pages read for one step. */
const PAGE = 50;
const MAX_PAGES = 5;
/** Connected notes read to fill the map before the rest are only counted. */
const MAX_TRIED = 48;
const MAX_LINKS = 200;
const MAX_LINES = 2000;

export type NodeKind = 'match' | 'source' | 'code' | 'context';

export interface MatchLine {
  id: string | undefined;
  /** The line as the file holds it. */
  raw: string;
  line: ObsLine | undefined;
}

export interface FocusNode {
  /** `noteKey` of a note; the anchor of code. */
  key: string;
  kind: NodeKind;
  title: string;
  /** Where it is: the vault and folder of a note, the repository and path of code. */
  place: string;
  vault: string | null;
  path: string | null;
  anchor: string | null;
  drift: DriftState | null;
  /** The matching lines of a match. */
  lines: MatchLine[];
  /** A connected note that matches too, further down the results. */
  alsoMatches: boolean;
}

export interface FocusEdge {
  key: string;
  kind: 'relation' | 'citation' | 'anchor';
  /** The relation's type as the note writes it; `cites` or `points to code` otherwise. */
  name: string;
  from: string;
  to: string;
}

export interface FocusAnswer {
  nodes: FocusNode[];
  edges: FocusEdge[];
  /** Matching notes found so far, shown or not. */
  matched: number;
  /** The search has more pages: `matched` is a lower bound. */
  moreMatches: boolean;
  /** Connected nodes not shown, by match. `exact` is false when some may not apply. */
  rest: Record<string, { count: number; exact: boolean }>;
  /** No note holds every word: these hold the most. */
  partialMatch: boolean;
  /** What the server left out of the answer, in words. */
  notices: string[];
  /** The notes whose connections or text could not be read, and why the first failed. */
  failed: { titles: string[]; error: ApiError } | null;
  vaults: string[];
}

export interface Wanted {
  /** Matching notes to show. */
  hits: number;
  /** Connections to show beyond the first, by match. */
  more: Readonly<Record<string, number>>;
}

type Api = Pick<ApiClient, 'call'>;

interface Match {
  key: string;
  vault: string;
  path: string;
  lines: MatchLine[];
}

interface Candidate {
  key: string;
  kind: 'source' | 'code' | 'context';
  vault: string | null;
  path: string | null;
  anchor: string | null;
  drift: DriftState | null;
  place: string;
  matches: Set<string>;
  edges: Array<{ edge: FocusEdge; line: string | undefined }>;
}

export function isAbort(cause: unknown): boolean {
  return cause instanceof DOMException && cause.name === 'AbortError';
}

function asApiError(cause: unknown): ApiError {
  return cause instanceof ApiError ? cause : new ApiError(0, 'network', String(cause));
}

/** The server asked for time: nothing more is sent until the person asks again. */
function asksToWait(error: ApiError): boolean {
  return error.status === 429 || error.status === 503;
}

function fileName(path: string): string {
  return (path.split('/').pop() ?? path).replace(/\.md$/i, '');
}

function placeOf(vault: string, path: string): string {
  const folder = path.split('/').slice(0, -1).join('/');
  return folder ? `${vault} · ${folder}` : vault;
}

/** Runs `task` on each item, at most IN_FLIGHT at once, in order. */
async function each<T>(items: readonly T[], task: (item: T) => Promise<void>): Promise<void> {
  let next = 0;
  const lane = async () => {
    while (next < items.length) {
      const item = items[next++];
      if (item !== undefined) await task(item);
    }
  };
  await Promise.all(Array.from({ length: Math.min(IN_FLIGHT, items.length) }, lane));
}

const KIND_ORDER = { source: 0, code: 1, context: 2 } as const;

/**
 * One search's reader. It keeps the pages, links and notes it has read, so showing more
 * reads only what is new. A refresh of the memory takes a new reader.
 */
export class FocusReader {
  private readonly matches = new Map<string, Match>();
  private cursor: string | undefined;
  private started = false;
  private readonly pages: SearchResult[] = [];
  private readonly reads = new Map<string, ReadResult>();
  private readonly links = new Map<string, { edges: Link[]; cut: boolean }>();

  constructor(
    private readonly api: Api,
    private readonly state: SearchState,
    /** The day shown; null for now. */
    private readonly day: string | null,
  ) {}

  /** Reads on until `wanted` matching notes are known, or there are no more to find. */
  private async search(wanted: number, signal: AbortSignal, restarted = false): Promise<void> {
    try {
      for (let page = 0; page < MAX_PAGES; page++) {
        if (this.started && (this.cursor === undefined || this.matches.size >= wanted)) return;
        const args = toSearchArgs(this.state, {
          limit: PAGE,
          ...(this.cursor ? { cursor: this.cursor } : {}),
        });
        if (!args) return;
        const answer = await this.api.call('search', args, { signal });
        this.pages.push(answer);
        this.started = true;
        this.cursor = answer.more ? answer.cursor : undefined;
        for (const hit of filterHits(answer.hits ?? [], this.state)) this.add(hit);
      }
    } catch (cause) {
      // The memory changed between two pages: once, the listing starts again.
      if (restarted || !(cause instanceof ApiError) || cause.code !== 'cursor_expired') throw cause;
      this.matches.clear();
      this.pages.length = 0;
      this.cursor = undefined;
      this.started = false;
      await this.search(wanted, signal, true);
    }
  }

  private add(hit: Hit) {
    if (!isNoteLoc(hit.loc)) return;
    const { vault, note } = hit.loc;
    const key = noteKey(vault, note);
    const match = this.matches.get(key) ?? { key, vault, path: note, lines: [] };
    this.matches.set(key, match);
    const id = hit.loc.line_id;
    if (id !== undefined && match.lines.some((l) => l.id === id)) return;
    match.lines.push({ id, raw: (hit.text ?? []).join('\n'), line: hit.line });
  }

  async load(wanted: Wanted, signal: AbortSignal): Promise<FocusAnswer> {
    await this.search(wanted.hits, signal);
    const shown = [...this.matches.values()].slice(0, wanted.hits);
    const shownKeys = new Set(shown.map((m) => m.key));

    let failure: ApiError | null = null;
    const failed = new Set<string>();
    /** A call for one note. A failure leaves that note out of the answer, and is said. */
    const attempt = async (path: string, task: () => Promise<void>): Promise<boolean> => {
      if (failure && asksToWait(failure)) {
        failed.add(path);
        return false;
      }
      try {
        await task();
        return true;
      } catch (cause) {
        if (isAbort(cause) || signal.aborted) throw cause;
        const error = asApiError(cause);
        // Deleted, or no longer readable, since the search: it is not there to show.
        if (error.code === 'not_found') return false;
        if (error.unauthorized) throw error;
        if (!failure || (asksToWait(error) && !asksToWait(failure))) failure = error;
        failed.add(path);
        return false;
      }
    };
    const read = (vault: string, note: string) =>
      attempt(note, async () => {
        const key = noteKey(vault, note);
        if (this.reads.has(key)) return;
        const answer = await this.api.call(
          'read',
          { vault, note, verbosity: 'detailed', max_lines: MAX_LINES },
          { signal },
        );
        this.reads.set(key, answer);
      });

    await each(shown, async (match) => {
      await read(match.vault, match.path);
      await attempt(match.path, async () => {
        if (this.links.has(match.key)) return;
        const answer = await this.api.call(
          'links',
          {
            vault: match.vault,
            note: match.path,
            kind: ['relation', 'anchor'],
            direction: 'both',
            limit: MAX_LINKS,
          },
          { signal },
        );
        this.links.set(match.key, { edges: answer.edges ?? [], cut: answer.more });
      });
    });

    const { between, candidates } = this.connections(shownKeys);
    const taken: Candidate[] = [];
    const refused = new Set<string>();
    const own = new Map<string, number>();
    let shared = 0;
    let tried = 0;
    let ownTaken = 0;
    const fits = (c: Candidate) => {
      if (c.matches.size > 1) return shared < CONTEXT_CAP;
      const [match = ''] = c.matches;
      const extra = wanted.more[match] ?? 0;
      return (
        (own.get(match) ?? 0) < OWN_CAP + extra && (extra > 0 || ownTaken + shared < CONTEXT_CAP)
      );
    };
    const count = (c: Candidate, by: 1 | -1) => {
      if (c.matches.size > 1) shared += by;
      else {
        const [match = ''] = c.matches;
        own.set(match, (own.get(match) ?? 0) + by);
        ownTaken += by;
      }
    };
    const waiting = [...candidates];
    const limit = MAX_TRIED + Object.values(wanted.more).reduce((sum, n) => sum + n, 0);
    while (tried < limit) {
      // A candidate holds its place while it is read, and gives it up if it is refused.
      const batch: Candidate[] = [];
      for (let i = 0; i < waiting.length && batch.length < IN_FLIGHT;) {
        const c = waiting[i];
        if (c && fits(c)) {
          count(c, 1);
          batch.push(c);
          waiting.splice(i, 1);
        } else i += 1;
      }
      if (batch.length === 0) break;
      tried += batch.length;
      const kept = new Set<Candidate>();
      await each(batch, async (c) => {
        if (await this.admit(c, read)) kept.add(c);
      });
      for (const c of batch) {
        if (kept.has(c)) taken.push(c);
        else {
          count(c, -1);
          refused.add(c.key);
        }
      }
    }

    const nodes = [
      ...shown.map((match) => this.matchNode(match)),
      ...taken
        .sort((a, b) => candidates.indexOf(a) - candidates.indexOf(b))
        .map((c) => this.contextNode(c)),
    ];
    const edges = [
      ...between.filter(({ edge, line }) => this.holds(edge, line)).map(({ edge }) => edge),
      ...taken.flatMap((c) =>
        c.edges.filter(({ edge, line }) => this.holds(edge, line)).map(({ edge }) => edge),
      ),
    ];
    const rest: FocusAnswer['rest'] = {};
    for (const match of shown) {
      const left = waiting.filter((c) => c.matches.has(match.key) && !refused.has(c.key)).length;
      const cut = this.links.get(match.key)?.cut === true;
      if (left > 0 || cut)
        rest[match.key] = {
          count: left,
          exact: !cut && this.day === null && !narrows(this.state),
        };
    }
    const error = failure as ApiError | null;
    return {
      nodes,
      edges: uniqueEdges(edges),
      matched: this.matches.size,
      moreMatches: this.cursor !== undefined,
      rest,
      partialMatch: this.pages.some((page) => page.match === 'partial'),
      notices: this.notices(),
      failed:
        error && failed.size > 0
          ? { titles: [...failed].map((path) => fileName(path)).sort(), error }
          : null,
      vaults: [...new Set(this.pages.flatMap((page) => page.vaults ?? []))],
    };
  }

  /** The edges between matches, and what is one edge from a match, the best placed first. */
  private connections(shown: ReadonlySet<string>) {
    const between: Candidate['edges'] = [];
    const found = new Map<string, Candidate>();
    const seen = new Set<string>();
    for (const key of shown) {
      for (const link of this.links.get(key)?.edges ?? []) {
        if (!('note' in link.from) || (link.kind !== 'relation' && link.kind !== 'anchor'))
          continue;
        const from = noteKey(link.from.vault, link.from.note);
        const code = 'path' in link.to ? link.to : null;
        const note = 'note' in link.to ? link.to : null;
        if (!code && !note) continue;
        const anchor = code ? (link.drift?.anchor ?? anchorFor(code)) : null;
        const to = note ? noteKey(note.vault, note.note) : (anchor ?? '');
        // A line that names its own note is no connection between two.
        if (from === to) continue;
        const kind = anchor !== null ? 'anchor' : link.name === 'src' ? 'citation' : 'relation';
        const name =
          kind === 'anchor'
            ? 'points to code'
            : kind === 'citation'
              ? 'cites'
              : (link.name ?? 'relates to').replace(/_/g, ' ');
        const edge: FocusEdge = {
          key: [kind, name, from, to].join('\u0000'),
          kind,
          name,
          from,
          to,
        };
        const line = link.from.line_id;
        const same = [edge.key, line ?? ''].join('\u0000');
        // Both matches at the ends of an edge answer it.
        if (seen.has(same)) continue;
        seen.add(same);
        const other = from === key ? to : from;
        if (shown.has(other)) {
          between.push({ edge, line });
          continue;
        }
        const at: NoteLoc | null = other === from ? link.from : note;
        // The facets that look only at the place need no reading.
        if (
          at &&
          !placePasses(this.state, at.vault, at.note) &&
          !(kind === 'citation' && note === at)
        )
          continue;
        if (
          at &&
          this.state.vault.length > 0 &&
          !placePasses({ ...this.state, path: '' }, at.vault, at.note)
        )
          continue;
        const candidate = found.get(other) ?? {
          key: other,
          kind: code ? 'code' : 'context',
          vault: at?.vault ?? null,
          path: at?.note ?? null,
          anchor,
          drift: link.drift?.drift ?? null,
          place: code ? `${code.repo} · ${code.path}` : at ? placeOf(at.vault, at.note) : '',
          matches: new Set<string>(),
          edges: [],
        };
        if (kind === 'citation' && other === to) candidate.kind = 'source';
        candidate.matches.add(key);
        candidate.edges.push({ edge, line });
        found.set(other, candidate);
      }
    }
    const candidates = [...found.values()].sort(
      (a, b) =>
        b.matches.size - a.matches.size ||
        KIND_ORDER[a.kind] - KIND_ORDER[b.kind] ||
        (a.key < b.key ? -1 : 1),
    );
    return { between, candidates };
  }

  /** Whether a connected node may be shown: it can be read, passes, and an edge holds. */
  private async admit(
    c: Candidate,
    read: (vault: string, note: string) => Promise<boolean>,
  ): Promise<boolean> {
    if (c.vault !== null && c.path !== null) {
      if (!(await read(c.vault, c.path))) return false;
      const answer = this.reads.get(c.key);
      // Evidence is shown for what cites it; the facets are about the notes.
      if (c.kind === 'context' && answer && !notePasses(this.state, answer, this.day)) return false;
    }
    return c.edges.some(({ edge, line }) => this.holds(edge, line));
  }

  /**
   * Whether an edge holds on the day shown, as GET /api/graph has it: a citation or an
   * anchor with the line that carries it, a relation while both its notes have a line.
   */
  private holds(edge: FocusEdge, line: string | undefined): boolean {
    const { day } = this;
    if (day === null) return true;
    const from = this.reads.get(edge.from);
    if (!from) return false;
    if (edge.kind === 'relation') {
      const to = this.reads.get(edge.to);
      return to !== undefined && linesOn(from, day).length > 0 && linesOn(to, day).length > 0;
    }
    if (line === undefined) return true;
    return linesOn(from, day).some((l) => l.loc.line_id === line);
  }

  private titleOf(key: string, path: string): string {
    const answer = this.reads.get(key);
    return answer ? noteTitle(textByLine(answer), path) : fileName(path);
  }

  private matchNode(match: Match): FocusNode {
    return {
      key: match.key,
      kind: 'match',
      title: this.titleOf(match.key, match.path),
      place: placeOf(match.vault, match.path),
      vault: match.vault,
      path: match.path,
      anchor: null,
      drift: null,
      lines: match.lines,
      alsoMatches: false,
    };
  }

  private contextNode(c: Candidate): FocusNode {
    const hash = c.anchor?.replace(/@[0-9a-f]+$/, '').split('#')[1];
    const file = c.place.split('/').pop() ?? c.place;
    return {
      key: c.key,
      kind: c.kind,
      title: c.path !== null ? this.titleOf(c.key, c.path) : (hash ?? file),
      place: c.place,
      vault: c.vault,
      path: c.path,
      anchor: c.anchor,
      drift: c.drift,
      lines: [],
      alsoMatches: this.matches.has(c.key),
    };
  }

  private notices(): string[] {
    const said = new Set<string>();
    for (const page of this.pages) {
      if (page.unindexed?.notes) said.add('Notes are not indexed yet, so matches may be missing.');
      if (page.cut)
        said.add('The server cut its answer at the size limit; matches may be missing.');
      for (const part of page.partial ?? [])
        said.add(`Only part of ${part.vault ?? part.note ?? 'the memory'} was searched.`);
      for (const skip of page.skipped ?? [])
        said.add(`The filter ${skip.filter} does not apply to ${skip.scope}.`);
    }
    return [...said];
  }
}

function uniqueEdges(edges: readonly FocusEdge[]): FocusEdge[] {
  return [...new Map(edges.map((edge) => [edge.key, edge])).values()];
}
