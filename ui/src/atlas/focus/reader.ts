// Reads what a search on the map shows: the notes that match, from `search`; how they
// connect, from `links`; and, from `read`, the titles and the lines that say whether a
// connection holds on the day shown. It asks the server, so it covers every note the
// caller may read and not only the ones drawn. Nothing is invented: every edge is one the
// server answered, and every note it could not read is said to be missing.

import { ApiError, type ApiClient } from '../../api/client';
import type {
  Hit,
  Link,
  LinksResult,
  NoteLoc,
  ObsLine,
  ReadResult,
  SearchResult,
} from '../../api/generated';
import {
  anchorFor,
  noteTitle,
  replacedCount,
  textByLine,
  textPlace,
  type DriftState,
} from '../../provenance';
import { filterHits, hitReplacements } from '../../search/filters';
import { toSearchArgs, type SearchState } from '../../search/grammar';
import { isNoteLoc, notePlace } from '../../search/loc';
import { noteKey } from '../layout';
import { asksOfLines, linePasses, linesOn, narrows, notePasses, placePasses } from './facets';

/** Matching notes shown at first, and added by each "Show more results". */
export const HITS_STEP = 12;
/** Connected nodes shown beside each HITS_STEP of matches at first. */
export const CONTEXT_CAP = 12;
/** Of those, the most that only one match connects to, for each match. */
export const OWN_CAP = 3;
/** Connections added by each "Show more" on one match. */
export const MORE_STEP = 6;
/** Calls in flight at once. */
export const IN_FLIGHT = 4;
/** Hits asked for in one page of `search`, and pages of a listing read for each step. */
const PAGE = 50;
const MAX_PAGES = 5;
/** Connected notes read, for each step, to fill the map before the rest are only counted. */
const MAX_TRIED = 48;
const MAX_LINKS = 200;
const MAX_LINES = 2000;
/** Times one reading starts again because the memory changed under it. */
const RESTARTS = 2;

export type NodeKind = 'match' | 'source' | 'code' | 'context';

export interface MatchLine {
  id: string | undefined;
  /** Where it is in the note's text, when it has no id (`textPlace`). */
  at: string | undefined;
  /** The line as the file holds it. */
  raw: string;
  line: ObsLine | undefined;
  replacements: NoteLoc[];
  /** From when each of them holds, in the same order, where its line was read. */
  starts?: Array<string | undefined>;
  /** The byte cap may have removed other replacements. */
  cut: boolean;
}

/** A direct link is possible only when there is one identifiable replacement. */
export function linkedReplacement(line: MatchLine): NoteLoc | undefined {
  const by = !line.cut && line.replacements.length === 1 ? line.replacements[0] : undefined;
  return by?.line_id && !by.cut ? by : undefined;
}

export interface FocusNode {
  /** `noteKey` of a note; the anchor of code. */
  key: string;
  kind: NodeKind;
  title: string;
  /** Where it is: the vault and folder of a note, the path of code in its repository. */
  place: string;
  /** The id of the repository of code. */
  repo: string | null;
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

export interface Rest {
  /** Those the server has listed so far. */
  count: number;
  /** False when a facet or the day may leave some of them out. */
  exact: boolean;
  /** The server has more to list. */
  more: boolean;
}

export interface FocusAnswer {
  nodes: FocusNode[];
  edges: FocusEdge[];
  /** Matching notes found so far, shown or not. */
  matched: number;
  /** The search has more pages: `matched` is a lower bound. */
  moreMatches: boolean;
  /** Connected nodes not shown, by match. */
  rest: Record<string, Rest>;
  /** No note holds every word: these hold the most. */
  partialMatch: boolean;
  /** What the server left out of the answer, in words. */
  notices: string[];
  /** The matches whose connections or text could not be read, and why. */
  failed: { titles: string[]; error: ApiError } | null;
  /** The vaults the search covered, whether or not a match is in them. */
  vaults: string[];
  /** Those of the matching notes found so far, shown or not. */
  matchVaults: string[];
  /** The days the lines read were written on, as their stamps say (`currentDay`). */
  written: string[];
  /** Nothing is missing that the server did not give: no failed call, no part left out. */
  whole: boolean;
  /** The connected nodes shown, in order, each with the match it was asked for of, if any. */
  taken: Taken;
}

export type Taken = ReadonlyArray<readonly [key: string, by: string | null]>;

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
  repo: string | null;
  matches: Set<string>;
  edges: Array<{ edge: FocusEdge; line: string | undefined }>;
}

export function isAbort(cause: unknown): boolean {
  // By name: what aborts a call need not be an Error of this page's own making.
  return (cause as { name?: unknown } | null)?.name === 'AbortError';
}

export function stopIfAborted(signal: AbortSignal) {
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
}

/** The memory changed between two calls of one reading, so it has to start again. */
class Moved extends Error {
  constructor(readonly error: ApiError) {
    super(error.message);
  }
}

function movedBy(error: ApiError): boolean {
  return error.code === 'cursor_expired' || error.code === 'not_found';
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

/** Runs `task` on each item, at most IN_FLIGHT at once, in order. */
async function each<T>(items: readonly T[], task: (item: T) => Promise<void>): Promise<void> {
  let next = 0;
  const lane = async () => {
    while (next < items.length) {
      const item = items[next++];
      try {
        if (item !== undefined) await task(item);
      } catch (cause) {
        // The other lanes stop too.
        next = items.length;
        throw cause;
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(IN_FLIGHT, items.length) }, lane));
}

const KIND_ORDER = { source: 0, code: 1, context: 2 } as const;

/** The best placed first: what joins the most matches, then evidence before the rest. */
function ranked(candidates: Iterable<Candidate>): Map<string, Candidate> {
  const order = [...candidates].sort(
    (a, b) =>
      b.matches.size - a.matches.size ||
      KIND_ORDER[a.kind] - KIND_ORDER[b.kind] ||
      (a.key < b.key ? -1 : 1),
  );
  return new Map(order.map((c) => [c.key, c]));
}

/** What a citation cites is evidence: it is shown for what cites it. */
function cites(edge: FocusEdge, key: string): boolean {
  return edge.kind === 'citation' && edge.to === key;
}

/**
 * Reads a search for the map, once: showing more takes a new one, which reads it all
 * again, so nothing on the map is left from before a change the server told of. What was
 * shown before is shown again where it still applies.
 */
export class FocusReader {
  private reading: Reading;
  /** Notes the server said are gone, in any try, and did not give since. */
  private readonly closed = new Set<string>();

  constructor(
    api: Api,
    state: SearchState,
    /** The day shown; null for now. */
    day: string | null,
    /** What the answer on the map now has beside the matches. */
    shown: Taken = [],
  ) {
    this.begin = (restarts) => new Reading(api, state, day, shown, restarts, this.closed);
    this.reading = this.begin(0);
  }

  private readonly begin: (restarts: number) => Reading;

  async load(wanted: Wanted, signal: AbortSignal): Promise<FocusAnswer> {
    for (let restarts = 1; ; restarts++) {
      // Its own signal: when a reading is given up, so is every call it still has out.
      const own = new AbortController();
      const stop = () => {
        own.abort();
      };
      signal.addEventListener('abort', stop);
      if (signal.aborted) stop();
      try {
        return await this.reading.load(wanted, own.signal);
      } catch (cause) {
        stop();
        if (!(cause instanceof Moved)) throw cause;
        // Nothing it read is trusted after that, by `lost` neither.
        this.reading = this.begin(restarts);
        if (restarts > RESTARTS) throw cause.error;
      } finally {
        signal.removeEventListener('abort', stop);
      }
    }
  }

  /**
   * Whether a note of an earlier answer is gone, or closed to the caller, as far as the
   * server says: that answer may then not stay on the map. `onWait` is told of a server
   * that asks for time instead, after which nothing more is asked.
   */
  lost(
    earlier: FocusAnswer,
    signal: AbortSignal,
    onWait: (error: ApiError) => void,
  ): Promise<boolean> {
    return this.reading.lost(earlier, signal, onWait);
  }
}

/** One go at it, from the first page of the search on. */
class Reading {
  private readonly matches = new Map<string, Match>();
  private cursor: string | undefined;
  private started = false;
  private readonly pages: SearchResult[] = [];
  private readonly reads = new Map<string, ReadResult>();
  private readonly links = new Map<string, { edges: Link[]; more: boolean; cursor?: string }>();
  /** Notes found deleted, or no longer readable. */
  private readonly gone = new Set<string>();
  /** The server asked for time. */
  private waits = false;

  constructor(
    private readonly api: Api,
    private readonly state: SearchState,
    private readonly day: string | null,
    private readonly shown: Taken,
    /** Times it was begun before, as the memory changed under it. */
    private readonly restarts: number,
    /** What any try found gone: a try that is given up still counts against `lost`. */
    private readonly closed: Set<string>,
  ) {}

  /** Reads on until `wanted` matching notes are known, or there are no more to find. */
  private async search(wanted: number, signal: AbortSignal): Promise<void> {
    // Each step may read on, so a search whose filters pass few lines gets through.
    const most = MAX_PAGES * Math.ceil(wanted / HITS_STEP);
    while (this.pages.length < most) {
      if (this.started && (this.cursor === undefined || this.matches.size >= wanted)) return;
      const args = toSearchArgs(this.state, {
        limit: PAGE,
        ...(this.cursor ? { cursor: this.cursor } : {}),
      });
      if (!args) return;
      let answer: SearchResult;
      try {
        answer = await this.api.call('search', args, { signal });
      } catch (cause) {
        if (this.cursor !== undefined && cause instanceof ApiError && movedBy(cause))
          throw new Moved(cause);
        if (asksToWait(asApiError(cause))) this.waits = true;
        throw cause;
      }
      this.pages.push(answer);
      this.started = true;
      this.cursor = answer.more ? answer.cursor : undefined;
      for (const hit of filterHits(answer.hits ?? [], this.state)) this.add(hit);
    }
  }

  private add(hit: Hit) {
    if (!isNoteLoc(hit.loc)) return;
    const { vault, note } = hit.loc;
    const key = noteKey(vault, note);
    // Another line of it, on a later page: the index still lists what is gone.
    if (this.gone.has(key)) return;
    const match = this.matches.get(key) ?? { key, vault, path: note, lines: [] };
    this.matches.set(key, match);
    const id = hit.loc.line_id;
    if (id !== undefined && match.lines.some((l) => l.id === id)) return;
    match.lines.push({
      id,
      at: textPlace(hit.loc),
      raw: (hit.text ?? []).join('\n'),
      line: hit.line,
      replacements: hitReplacements(hit),
      cut: Boolean(hit.cut || hit.line?.cut),
    });
  }

  /** The first page of a match's links, or with `next` the one after those read. */
  private async readLinks(match: Match, next: boolean, signal: AbortSignal): Promise<void> {
    const known = this.links.get(match.key);
    if (known && !(next && known.cursor !== undefined)) return;
    const page = (cursor: string | undefined) =>
      this.api.call(
        'links',
        {
          vault: match.vault,
          note: match.path,
          kind: ['relation', 'anchor'],
          direction: 'both',
          limit: MAX_LINKS,
          ...(cursor === undefined ? {} : { cursor }),
        },
        { signal },
      );
    let answer: LinksResult;
    try {
      answer = await page(known?.cursor);
    } catch (cause) {
      // It was there to list a moment ago: nothing read before is sure to be there now.
      if (known && cause instanceof ApiError && movedBy(cause)) throw new Moved(cause);
      throw cause;
    }
    this.links.set(match.key, {
      edges: [...(known?.edges ?? []), ...(answer.edges ?? [])],
      more: answer.more,
      ...(answer.more && answer.cursor !== undefined ? { cursor: answer.cursor } : {}),
    });
  }

  private refuses(): boolean {
    return this.waits;
  }

  async lost(
    earlier: FocusAnswer,
    signal: AbortSignal,
    onWait: (error: ApiError) => void,
  ): Promise<boolean> {
    let lost = false;
    // A replacement linked from a match need not be a node on the map.
    const named = new Map<string, Pick<FocusNode, 'vault' | 'path'>>();
    for (const node of earlier.nodes) {
      named.set(node.key, node);
      for (const line of node.lines) {
        const by = linkedReplacement(line);
        if (by) named.set(noteKey(by.vault, by.note), { vault: by.vault, path: by.note });
      }
    }
    await each([...named], async ([key, { vault, path }]) => {
      if (this.closed.has(key)) lost = true;
      if (lost || this.refuses() || vault === null || path === null || this.reads.has(key)) return;
      try {
        await this.api.call('read', { vault, note: path, max_lines: 1 }, { signal });
      } catch (cause) {
        if (isAbort(cause) || signal.aborted) throw cause;
        const error = asApiError(cause);
        if (error.code === 'not_found') lost = true;
        else if (asksToWait(error)) {
          this.waits = true;
          onWait(error);
        }
      }
    });
    return lost;
  }

  async load(wanted: Wanted, signal: AbortSignal): Promise<FocusAnswer> {
    let failure: ApiError | null = null;
    const failed = new Set<string>();
    const { gone } = this;
    /**
     * A call for one note. A failure leaves out what it was to give, and is said of the
     * matches it was for: a neighbour that was not read may be none the person may see.
     */
    const attempt = async (key: string, matches: readonly string[], task: () => Promise<void>) => {
      const fail = () => {
        for (const match of matches) failed.add(match);
      };
      stopIfAborted(signal);
      if (gone.has(key)) return false;
      if (this.waits) {
        fail();
        return false;
      }
      try {
        await task();
        return true;
      } catch (cause) {
        if (isAbort(cause) || signal.aborted) throw cause;
        if (cause instanceof Moved) {
          if (cause.error.code === 'not_found') this.closed.add(key);
          throw cause;
        }
        const error = asApiError(cause);
        if (error.unauthorized) throw error;
        // Deleted, or no longer readable.
        if (error.code === 'not_found') {
          this.closed.add(key);
          // The search listed it, so the memory changed since, and the reading starts
          // again. Listed still after that, it is only an index behind: it is left out.
          if (this.matches.has(key) && this.restarts < RESTARTS) throw new Moved(error);
          this.matches.delete(key);
          gone.add(key);
        } else {
          // Of several, the one that asks for the longest wait is held to.
          const wait = (e: ApiError) => (asksToWait(e) ? 1 + (e.retryAfter ?? 0) : 0);
          // The server's words may name the note that was asked for.
          const said = matches.includes(key)
            ? error
            : new ApiError(
                error.status,
                error.code,
                'A connected note could not be read.',
                undefined,
                undefined,
                error.retryAfter,
              );
          if (!failure || wait(error) > wait(failure)) failure = said;
          fail();
          if (asksToWait(error)) this.waits = true;
        }
        return false;
      }
    };
    const read = (vault: string, note: string, matches: readonly string[]) => {
      const key = noteKey(vault, note);
      return attempt(key, matches, async () => {
        if (this.reads.has(key)) return;
        const answer = await this.api.call(
          'read',
          { vault, note, verbosity: 'detailed', max_lines: MAX_LINES },
          { signal },
        );
        this.reads.set(key, answer);
        this.closed.delete(key);
      });
    };

    // The matches. One that is gone gives its place to the next.
    let shown: Match[];
    const asked = new Set<string>();
    for (;;) {
      await this.search(wanted.hits, signal);
      shown = [...this.matches.values()].slice(0, wanted.hits);
      const next = shown.filter((match) => !asked.has(match.key));
      if (next.length === 0) break;
      await each(next, async (match) => {
        asked.add(match.key);
        await read(match.vault, match.path, [match.key]);
        await attempt(match.key, [match.key], () => this.readLinks(match, false, signal));
      });
    }
    const shownKeys = new Set(shown.map((m) => m.key));

    // What is beside them. What was shown stays shown, before anything is added.
    let { between, candidates } = this.connections(shownKeys);
    const taken = new Map<string, string | null>();
    const refused = new Set<string>();
    /** Those looked at, whatever came of it. */
    const weighed = new Set<string>();
    const before = this.shown.flatMap(([key, by]) => {
      const c = candidates.get(key);
      return c ? [{ c, by }] : [];
    });
    const still = new Set<string>();
    await each(before, async ({ c }) => {
      weighed.add(c.key);
      if (await this.admit(c, read)) still.add(c.key);
    });
    for (const { c, by } of before) {
      if (still.has(c.key)) taken.set(c.key, by);
      else refused.add(c.key);
    }
    /** Adds the candidates that `fits`, the best placed first, reading at most `most`. */
    const take = async (by: string | null, fits: (c: Candidate) => boolean, most: number) => {
      let tried = 0;
      while (tried < most) {
        // A candidate holds its place while it is read, and gives it up if it is refused.
        const batch: Candidate[] = [];
        for (const c of candidates.values()) {
          if (batch.length === IN_FLIGHT) break;
          if (taken.has(c.key) || refused.has(c.key) || !fits(c)) continue;
          taken.set(c.key, by);
          batch.push(c);
        }
        if (batch.length === 0) return;
        tried += batch.filter((c) => c.path !== null && !this.reads.has(c.key)).length;
        const kept = new Set<string>();
        let moved = false;
        const matches = new Map(batch.map((c) => [c.key, c.matches.size]));
        await each(batch, async (c) => {
          weighed.add(c.key);
          if (await this.admit(c, read)) kept.add(c.key);
        });
        for (const c of batch) {
          if (!kept.has(c.key)) refused.add(c.key);
          // Fewer matches than it seemed to have: it is weighed again as what it is.
          else if (c.matches.size === matches.get(c.key)) continue;
          taken.delete(c.key);
          moved = true;
        }
        if (moved) candidates = ranked(candidates.values());
      }
    };
    const takenFor = (by: string | null) => [...taken].filter(([, of]) => of === by);
    const cap = CONTEXT_CAP * Math.ceil(wanted.hits / HITS_STEP);
    await take(
      null,
      (c) => {
        const first = takenFor(null);
        if (first.length >= cap) return false;
        if (c.matches.size > 1) return true;
        const [match = ''] = c.matches;
        const own = first.filter(([key]) => {
          const other = candidates.get(key);
          return other?.matches.size === 1 && other.matches.has(match);
        });
        return own.length < OWN_CAP;
      },
      MAX_TRIED * Math.ceil(wanted.hits / HITS_STEP),
    );
    // Then what was asked for of one match, beside all that.
    for (const match of shown) {
      const extra = wanted.more[match.key] ?? 0;
      const steps = Math.ceil(extra / MORE_STEP);
      for (let page = 0; takenFor(match.key).length < extra; page++) {
        await take(
          match.key,
          (c) => c.matches.has(match.key) && takenFor(match.key).length < extra,
          MAX_TRIED * steps,
        );
        const more = this.links.get(match.key)?.cursor !== undefined;
        if (takenFor(match.key).length >= extra || !more || page === MAX_PAGES * steps) break;
        if (!(await attempt(match.key, [match.key], () => this.readLinks(match, true, signal))))
          break;
        ({ between, candidates } = this.connections(shownKeys));
        // Every candidate is made anew, so what was found of each is found again; a note
        // that could not be read is not asked for twice.
        for (const key of weighed) {
          const c = candidates.get(key);
          const known = c && (c.path === null || this.reads.has(key));
          if (known && (await this.admit(c, read))) refused.delete(key);
          else {
            refused.add(key);
            taken.delete(key);
          }
        }
        candidates = ranked(candidates.values());
      }
    }

    const beside = [...taken.keys()].flatMap((key) => candidates.get(key) ?? []);
    const edges = [...between, ...beside.flatMap((c) => c.edges)];
    const rest: FocusAnswer['rest'] = {};
    for (const match of shown) {
      const count = [...candidates.values()].filter(
        (c) =>
          c.matches.has(match.key) && !taken.has(c.key) && !refused.has(c.key) && !gone.has(c.key),
      ).length;
      const more = this.links.get(match.key)?.more === true;
      if (count > 0 || more)
        rest[match.key] = { count, more, exact: this.day === null && !narrows(this.state) };
    }
    const error = failure as ApiError | null;
    const nodes = [
      ...shown.map((match) => this.matchNode(match)),
      ...beside.map((c) => this.contextNode(c)),
    ];
    return {
      nodes,
      edges: uniqueEdges(
        edges.filter(({ edge, line }) => this.holds(edge, line)).map(({ edge }) => edge),
      ),
      matched: this.matches.size,
      moreMatches: this.cursor !== undefined,
      rest,
      partialMatch: this.pages.some((page) => page.match === 'partial'),
      notices: this.notices(new Map(nodes.map((n) => [n.key, n.title]))),
      failed:
        error && failed.size > 0
          ? {
              titles: shown
                .filter((m) => failed.has(m.key))
                .map((m) => this.titleOf(m.key, m.path)),
              error,
            }
          : null,
      vaults: [...new Set(this.pages.flatMap((page) => page.vaults ?? []))],
      matchVaults: [...new Set([...this.matches.values()].map((match) => match.vault))],
      written: [
        ...new Set(
          [...this.reads.values()].flatMap((read) =>
            (read.lines ?? []).flatMap((line) => line.written ?? []),
          ),
        ),
      ],
      whole:
        failed.size === 0 &&
        this.cutShort().length === 0 &&
        !this.pages.some((p) => p.cut || p.unindexed?.notes || (p.partial ?? []).length > 0),
      taken: [...taken],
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
        // The matches are read by now, so an edge that one carries is weighed here.
        if (shown.has(from) && kind !== 'relation' && !this.holds(edge, line)) continue;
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
        if (at && !placePasses(this.state, at.vault, at.note) && !cites(edge, other)) continue;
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
          place: code ? code.path : at ? notePlace(at.vault, at.note) : '',
          repo: code?.repo ?? null,
          matches: new Set<string>(),
          edges: [],
        };
        if (cites(edge, other)) candidate.kind = 'source';
        candidate.matches.add(key);
        candidate.edges.push({ edge, line });
        found.set(other, candidate);
      }
    }
    return { between, candidates: ranked(found.values()) };
  }

  /**
   * Whether a connected node may be shown: it can be read, passes, and an edge holds. Only
   * the edges that hold, and the matches they lead to, are left on it.
   */
  private async admit(
    c: Candidate,
    read: (vault: string, note: string, matches: readonly string[]) => Promise<boolean>,
  ): Promise<boolean> {
    let passes = true;
    if (c.vault !== null && c.path !== null) {
      if (!(await read(c.vault, c.path, [...c.matches]))) return false;
      const answer = this.reads.get(c.key);
      passes = answer !== undefined && notePasses(this.state, answer, this.day);
    }
    // Evidence is shown for what cites it. The facets are about the notes, so any other
    // connection of the same note has to pass them.
    c.edges = c.edges.filter(
      ({ edge, line }) => (passes || cites(edge, c.key)) && this.holds(edge, line),
    );
    if (c.kind !== 'code')
      c.kind = c.edges.some(({ edge }) => cites(edge, c.key)) ? 'source' : 'context';
    c.matches = new Set(c.edges.map(({ edge }) => (edge.from === c.key ? edge.to : edge.from)));
    return c.edges.length > 0;
  }

  /**
   * Whether an edge holds on the day shown, as GET /api/graph has it: a citation or an
   * anchor with the line that carries it, a relation while both its notes have a line.
   * The facets hold for the line that carries it too: evidence of a line a filter hides
   * is not evidence of what is shown. What cannot be told does not hold.
   */
  private holds(edge: FocusEdge, line: string | undefined): boolean {
    const { day, state } = this;
    const carried = edge.kind !== 'relation';
    if (day === null && !(carried && asksOfLines(state))) return true;
    const from = this.reads.get(edge.from);
    if (!from) return false;
    if (carried) {
      return (
        line !== undefined &&
        linesOn(from, day).some((l) => l.loc.line_id === line && linePasses(l, state))
      );
    }
    const to = this.reads.get(edge.to);
    return to !== undefined && linesOn(from, day).length > 0 && linesOn(to, day).length > 0;
  }

  private titleOf(key: string, path: string): string {
    const answer = this.reads.get(key);
    return answer ? noteTitle(textByLine(answer), path) : fileName(path);
  }

  private matchNode(match: Match): FocusNode {
    // A replacement may be in the note without matching the query. Use the full
    // read for its start date, just as the note panel does.
    const day = this.day;
    const startOf = (loc: NoteLoc) =>
      this.reads
        .get(noteKey(loc.vault, loc.note))
        ?.lines?.find((line) => loc.line_id && line.loc.line_id === loc.line_id)?.valid?.from;
    return {
      key: match.key,
      kind: 'match',
      title: this.titleOf(match.key, match.path),
      place: notePlace(match.vault, match.path),
      repo: null,
      vault: match.vault,
      path: match.path,
      anchor: null,
      drift: null,
      // Now, which replacements have started is told when the lines are shown: the day may
      // change while they are.
      lines:
        day === null
          ? match.lines.map((line) => ({ ...line, starts: line.replacements.map(startOf) }))
          : match.lines.map((matchLine) => ({
              ...matchLine,
              replacements: matchLine.replacements.filter(
                (by) =>
                  replacedCount({ valid: matchLine.line?.valid, superseded_by: [by] }, day, {
                    raw: matchLine.raw,
                    startOf,
                  }) > 0,
              ),
            })),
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
      repo: c.repo,
      vault: c.vault,
      path: c.path,
      anchor: c.anchor,
      drift: c.drift,
      lines: [],
      alsoMatches: this.matches.has(c.key),
    };
  }

  /** The notes read in part only, when it takes their lines to tell what holds. */
  private cutShort(): string[] {
    if (this.day === null && !asksOfLines(this.state)) return [];
    return [...this.reads].filter(([, answer]) => answer.truncated).map(([key]) => key);
  }

  /** `titles`: of what is shown. Nothing left out is named here either. */
  private notices(titles: ReadonlyMap<string, string>): string[] {
    const said = new Set<string>();
    if (this.restarts > 0) said.add('The memory changed while it was read, so it was read again.');
    const long = this.cutShort();
    const names = long.flatMap((key) => titles.get(key) ?? []);
    const lines = MAX_LINES.toLocaleString();
    if (names.length > 0)
      said.add(
        `Only the first ${lines} lines of ${names.join(', ')} were read; connections further down may be missing.`,
      );
    if (long.length > names.length)
      said.add(
        `Some connected notes are longer than the ${lines} lines read of each, so connections may be missing.`,
      );
    const partial = new Set<string>();
    for (const page of this.pages) {
      if (page.unindexed?.notes) said.add('Notes are not indexed yet, so matches may be missing.');
      if (page.cut)
        said.add('The server cut its answer at the size limit; matches may be missing.');
      for (const part of page.partial ?? []) partial.add(part.vault ?? part.note ?? 'the memory');
      for (const skip of page.skipped ?? [])
        said.add(`The filter ${skip.filter} does not apply to ${skip.scope}.`);
    }
    if (partial.size > 0) said.add(`Only part of ${[...partial].join(', ')} was searched.`);
    return [...said];
  }
}

function uniqueEdges(edges: readonly FocusEdge[]): FocusEdge[] {
  return [...new Map(edges.map((edge) => [edge.key, edge])).values()];
}

/**
 * An earlier answer that stays because the next could not be had whole. What it counted
 * without showing was not looked at again, so how many that is, is no longer said.
 */
export function withoutCounts(earlier: FocusAnswer): FocusAnswer {
  const shown = earlier.nodes.filter((n) => n.kind === 'match').length;
  return {
    ...earlier,
    matched: shown,
    moreMatches: earlier.moreMatches || earlier.matched > shown,
    rest: Object.fromEntries(
      Object.keys(earlier.rest).map((key) => [key, { count: 0, exact: false, more: true }]),
    ),
  };
}
