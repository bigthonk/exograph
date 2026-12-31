// What the briefing reads, and what it could not read. Everything comes through the
// typed client, read-only, from routes and tools that exist today:
//
// 1. `GET /api/graph` lists the project's notes (a vault, or a folder of it).
// 2. `read` at `detailed` gives each note's lines whole, with both of their times. No
//    tool lists lines by write time (`search` selects by observation date and needs a
//    query), so the briefing reads the notes and looks at every line itself.
// 3. `GET /api/review` gives the unreviewed inferences and the drifted anchors. It has
//    no project filter, so the queue of every readable vault is read and the project's
//    items are kept.
//
// Each step has a budget, and each thing left unread is a `Gap`: the page shows every
// gap, and never presents a partial reading as a complete one. Plain TypeScript, so it
// is tested without React.

import { ApiError, type ApiClient } from '../api/client';
import type {
  GraphNote,
  ObsLine,
  ReadArgs,
  ReadResult,
  ReviewItem,
  ReviewKind,
} from '../api/generated';
import { textByLine } from '../provenance';
import { verifiedReview } from './dismissal';
import { inScope, type Scope } from './scope';

/** The line categories a note must be read for: what the briefing's groups are made of. */
export const WATCHED = ['decision', 'supersedes', 'question', 'contradiction'] as const;

export interface Budget {
  /** Pages of `GET /api/graph` (200 notes each) to list the project's notes. */
  graphPages: number;
  /** Notes to read. */
  notes: number;
  /** Spans of one note (400 lines each). */
  spans: number;
  /** Pages of one review queue (200 items each). */
  reviewPages: number;
  /** Reads in flight at once. */
  inFlight: number;
}

export const BUDGET: Budget = { graphPages: 10, notes: 60, spans: 5, reviewPages: 5, inFlight: 4 };

/** The review queues the briefing reads. */
export const QUEUES = ['inference', 'drift'] as const satisfies readonly ReviewKind[];
export type Queue = (typeof QUEUES)[number];

/** One thing the briefing did not read, or could not. */
export type Gap =
  /** The listing of the project's notes stopped early: `listed` of `total` are known. */
  | { kind: 'listing'; listed: number; total: number; error?: ApiError }
  /** The server shortened an answer to its size limit. */
  | { kind: 'cut'; what: 'listing' | 'note' | Queue; note?: string }
  /** Notes left unread by the budget; `watched` of them hold decisions or questions. */
  | { kind: 'unread'; count: number; watched: number }
  /** A note that could not be read, or not to its end. */
  | { kind: 'note'; note: string; title: string; error?: ApiError }
  /** A review queue that could not be read, or not to its end. */
  | { kind: 'queue'; queue: Queue; read: number; total: number | null; error?: ApiError };

export interface LoadedNote {
  vault: string;
  path: string;
  title: string;
  /** Its observation lines, in file order. */
  lines: ObsLine[];
  /** The text of each line read, by its number in the file. */
  text: Map<number, string>;
}

export interface Loaded {
  scope: Scope;
  /** Every note of the project the listing named, in path order. */
  listed: GraphNote[];
  /** Every top folder of the vault with its count of notes; null when the server sent none. */
  folders: ReadonlyArray<{ path: string; notes: number }> | null;
  /** The notes read whole. */
  notes: LoadedNote[];
  /** The project's items of each queue. */
  review: Record<Queue, ReviewItem[]>;
  gaps: Gap[];
}

export interface LoadOptions {
  budget?: Partial<Budget>;
  /** Notes to read before any other: those a pin names. */
  first?: readonly string[];
  signal?: AbortSignal;
}

function asApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  return new ApiError(0, 'internal', error instanceof Error ? error.message : String(error));
}

function aborted(signal: AbortSignal | undefined): boolean {
  return signal?.aborted === true;
}

/** Whether a note holds a line of a category the briefing watches. */
export function isWatched(note: Pick<GraphNote, 'categories'>): boolean {
  return note.categories.some((c) => (WATCHED as readonly string[]).includes(c));
}

interface Listing {
  listed: GraphNote[];
  folders: Loaded['folders'];
  gaps: Gap[];
}

async function listNotes(
  api: ApiClient,
  scope: Scope,
  budget: Budget,
  signal: AbortSignal | undefined,
): Promise<Listing> {
  const listed: GraphNote[] = [];
  const paths = new Set<string>();
  const gaps: Gap[] = [];
  let folders: Loaded['folders'] = null;
  let total = 0;
  let cut = false;
  let cursor: string | undefined;
  for (let page = 0; ; page += 1) {
    if (page >= budget.graphPages) {
      gaps.push({ kind: 'listing', listed: listed.length, total });
      break;
    }
    const query = {
      vault: scope.vault,
      ...(scope.folder !== null ? { folder: scope.folder } : {}),
      ...(cursor !== undefined ? { cursor } : {}),
    };
    let graph;
    try {
      graph = await api.get('graph', query, signal ? { signal } : {});
    } catch (error) {
      // The first page failing leaves nothing to brief on: the caller shows the error.
      if (page === 0 || aborted(signal)) throw error;
      gaps.push({ kind: 'listing', listed: listed.length, total, error: asApiError(error) });
      break;
    }
    cut ||= graph.cut === true;
    for (const vault of graph.vaults) {
      if (vault.id !== scope.vault) continue;
      total = vault.notes;
      cut ||= vault.cut === true;
      if (vault.folder_index)
        folders = vault.folder_index.map((f) => ({ path: f.path, notes: f.notes }));
      for (const folder of vault.folders ?? []) {
        cut ||= folder.cut === true;
        // The server lists what the query names; a note of another place is not kept.
        // And a note is listed once, whatever a page repeats.
        for (const note of folder.notes) {
          if (!inScope(scope, note.vault, note.path) || paths.has(note.path)) continue;
          paths.add(note.path);
          listed.push(note);
        }
      }
    }
    if (!graph.more) break;
    if (graph.cursor === undefined) {
      // More to come and no way to ask for it: say so, and do not call it the whole list.
      gaps.push({ kind: 'listing', listed: listed.length, total });
      break;
    }
    cursor = graph.cursor;
  }
  if (cut) gaps.push({ kind: 'cut', what: 'listing' });
  return { listed, folders, gaps };
}

async function readNote(
  api: ApiClient,
  note: GraphNote,
  budget: Budget,
  signal: AbortSignal | undefined,
): Promise<{ note: LoadedNote; gaps: Gap[] }> {
  const lines = new Map<number, ObsLine>();
  const text = new Map<number, string>();
  const gaps: Gap[] = [];
  let next: [number, number] | undefined;
  let cut = false;
  for (let span = 0; ; span += 1) {
    if (span >= budget.spans) {
      gaps.push({ kind: 'note', note: note.path, title: note.title });
      break;
    }
    const args: ReadArgs = {
      vault: note.vault,
      note: note.path,
      verbosity: 'detailed',
      ...(next ? { lines: next } : {}),
    };
    let read: ReadResult;
    try {
      read = await api.call('read', args, signal ? { signal } : {});
    } catch (error) {
      if (aborted(signal)) throw error;
      gaps.push({ kind: 'note', note: note.path, title: note.title, error: asApiError(error) });
      break;
    }
    cut ||= read.cut === true;
    for (const [number, line] of textByLine(read)) text.set(number, line);
    for (const line of read.lines ?? []) {
      cut ||= line.cut === true;
      const number = line.loc.lines?.[0];
      if (number !== undefined) lines.set(number, line);
    }
    if (!read.truncated) break;
    if (!read.next) {
      gaps.push({ kind: 'note', note: note.path, title: note.title });
      break;
    }
    next = read.next;
  }
  await Promise.all(
    [...lines].map(async ([number, line]) => {
      if (line.category === 'endorsed' && !(await verifiedReview(line, text.get(number)))) {
        lines.set(number, { ...line, cut: true });
        cut = true;
      }
    }),
  );
  if (cut) gaps.push({ kind: 'cut', what: 'note', note: note.path });
  return {
    note: {
      vault: note.vault,
      path: note.path,
      title: note.title,
      lines: [...lines.entries()].sort(([a], [b]) => a - b).map(([, line]) => line),
      text,
    },
    gaps,
  };
}

async function readQueue(
  api: ApiClient,
  scope: Scope,
  queue: Queue,
  budget: Budget,
  signal: AbortSignal | undefined,
): Promise<{ items: ReviewItem[]; gaps: Gap[] }> {
  const items: ReviewItem[] = [];
  const gaps: Gap[] = [];
  let read = 0;
  let total: number | null = null;
  let cut = false;
  let cursor: string | undefined;
  for (let page = 0; ; page += 1) {
    if (page >= budget.reviewPages) {
      gaps.push({ kind: 'queue', queue, read, total });
      break;
    }
    let review;
    try {
      review = await api.get(
        'review',
        { kind: queue, limit: 200, ...(cursor !== undefined ? { cursor } : {}) },
        signal ? { signal } : {},
      );
    } catch (error) {
      if (aborted(signal)) throw error;
      gaps.push({ kind: 'queue', queue, read, total, error: asApiError(error) });
      break;
    }
    total = review.total;
    read += review.items.length;
    cut ||= review.cut === true || review.items.some((item) => item.cut === true);
    items.push(...review.items.filter((item) => inScope(scope, item.vault, item.note)));
    if (!review.more) break;
    if (review.cursor === undefined) {
      gaps.push({ kind: 'queue', queue, read, total });
      break;
    }
    cursor = review.cursor;
  }
  if (cut) gaps.push({ kind: 'cut', what: queue });
  return { items, gaps };
}

/** Runs `tasks` in order, at most `limit` at once, and gives their results in order. */
export async function inTurn<T>(
  tasks: ReadonlyArray<() => Promise<T>>,
  limit: number,
): Promise<T[]> {
  const results: T[] = [];
  let at = 0;
  const worker = async () => {
    while (at < tasks.length) {
      const index = at;
      at += 1;
      const task = tasks[index];
      if (task) results[index] = await task();
    }
  };
  await Promise.all(Array.from({ length: Math.max(1, Math.min(limit, tasks.length)) }, worker));
  return results;
}

/**
 * Reads the project. It rejects only when the project's notes cannot be listed at all
 * (or the caller stops it); everything else that fails is a gap of the answer.
 */
export async function loadProject(
  api: ApiClient,
  scope: Scope,
  options: LoadOptions = {},
): Promise<Loaded> {
  const budget: Budget = { ...BUDGET, ...options.budget };
  const { signal } = options;
  const listing = await listNotes(api, scope, budget, signal);
  const gaps = [...listing.gaps];

  // Pinned notes first, then those with decisions or questions, then the rest, each in
  // path order: what the budget leaves out is what matters least.
  const first = new Set(options.first ?? []);
  const rank = (note: GraphNote) => (first.has(note.path) ? 0 : isWatched(note) ? 1 : 2);
  const order = [...listing.listed].sort(
    (a, b) => rank(a) - rank(b) || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0),
  );
  const chosen = order.slice(0, Math.max(0, budget.notes));
  const left = order.slice(chosen.length);
  if (left.length > 0) {
    gaps.push({ kind: 'unread', count: left.length, watched: left.filter(isWatched).length });
  }

  const notes: LoadedNote[] = [];
  const reads = await inTurn(
    chosen.map((note) => () => readNote(api, note, budget, signal)),
    budget.inFlight,
  );
  for (const read of reads) {
    notes.push(read.note);
    gaps.push(...read.gaps);
  }

  const review: Record<Queue, ReviewItem[]> = { inference: [], drift: [] };
  for (const queue of QUEUES) {
    const answer = await readQueue(api, scope, queue, budget, signal);
    review[queue] = answer.items;
    gaps.push(...answer.gaps);
  }

  return { scope, listed: listing.listed, folders: listing.folders, notes, review, gaps };
}
