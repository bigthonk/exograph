// The calls the lineage of a line needs (design spec 8.3): its evidence edges, the lines
// that point at it, and its replacement chain. Every call goes through the typed client
// as the signed-in caller, so the server's vault rules decide what is listed: a read-set
// entry or a pointer into a vault the caller cannot read never arrives, and the page
// adds nothing of its own (not even a count).

import { useCallback, useEffect, useState } from 'react';

import { ApiError, type ApiClient } from '../api/client';
import type { Link, LinksArgs, NoteLoc, ObsLine, ReadArgs, ReadResult } from '../api/generated';
import { useApi } from '../app/session-context';
import { rawLine } from './note';

// ---- paged links ----

export interface PagedLinks {
  edges: Link[];
  loading: boolean;
  error: ApiError | undefined;
  /** The server has more edges after these. */
  more: boolean;
  /** A cursor expired, so the list started again from its first page (spec 9). */
  restarted: boolean;
  loadMore: () => void;
  reload: () => void;
}

/**
 * `links` with `args`, one page at a time: `loadMore` follows the cursor. Null args
 * make no call. A change of args starts over and cancels the call in flight.
 */
export function usePagedLinks(args: LinksArgs | null): PagedLinks {
  const api = useApi();
  const key = args === null ? null : JSON.stringify(args);
  // The page asked for: a new key starts over; `n` names each ask.
  const [page, setPage] = useState<{
    key: string | null;
    cursor: string | undefined;
    n: number;
    restarted: boolean;
  }>({ key, cursor: undefined, n: 0, restarted: false });
  if (page.key !== key) setPage({ key, cursor: undefined, n: page.n + 1, restarted: false });
  const [settled, setSettled] = useState<{
    n: number;
    key: string;
    edges: Link[];
    cursor: string | undefined;
    more: boolean;
    error: ApiError | undefined;
  } | null>(null);

  useEffect(() => {
    if (key === null || page.key !== key) return;
    const controller = new AbortController();
    const request = JSON.parse(key) as LinksArgs;
    api
      .call('links', page.cursor ? { ...request, cursor: page.cursor } : request, {
        signal: controller.signal,
      })
      .then(
        (result) => {
          if (controller.signal.aborted) return;
          const fresh = result.edges ?? [];
          setSettled((prev) => ({
            n: page.n,
            key,
            edges: page.cursor && prev?.key === key ? [...prev.edges, ...fresh] : fresh,
            cursor: result.cursor,
            more: result.more,
            error: undefined,
          }));
        },
        (error: unknown) => {
          if (controller.signal.aborted) return;
          if (page.cursor && (error as ApiError).code === 'cursor_expired') {
            // The list changed under the cursor: start again from the first page.
            setPage((p) => ({ key: p.key, cursor: undefined, n: p.n + 1, restarted: true }));
            return;
          }
          setSettled((prev) => ({
            n: page.n,
            key,
            edges: prev?.key === key ? prev.edges : [],
            cursor: prev?.key === key ? prev.cursor : undefined,
            more: prev?.key === key ? prev.more : false,
            error: error as ApiError,
          }));
        },
      );
    return () => {
      controller.abort();
    };
  }, [api, key, page]);

  const cursor = settled?.key === key ? settled.cursor : undefined;
  const loadMore = useCallback(() => {
    if (cursor) setPage((p) => ({ key: p.key, cursor, n: p.n + 1, restarted: p.restarted }));
  }, [cursor]);
  const reload = useCallback(() => {
    setPage((p) => ({ key: p.key, cursor: undefined, n: p.n + 1, restarted: false }));
  }, []);

  const current = settled?.key === key ? settled : null;
  return {
    edges: current?.edges ?? [],
    loading: key !== null && settled?.n !== page.n,
    error: current?.error,
    more: current?.more ?? false,
    restarted: page.restarted,
    loadMore,
    reload,
  };
}

// ---- one line, wherever it is ----

/** One line of the replacement chain, or a pointer that does not lead to one. */
export interface ChainStep {
  /** Where it is, as far as is known: the vault and path, or a pointer's note title. */
  vault: string | undefined;
  note: string;
  line_id: string;
  line: ObsLine | undefined;
  raw: string | undefined;
  /** The pointer to it does not resolve: no such line in that note, or no such note. */
  unresolved: boolean;
  /**
   * Reading the line failed (the server's error), or its pointer names a title more
   * than one note in that vault has (`ambiguous`, with the server's candidates).
   */
  failed?: ApiError;
  /** The line the inspector shows. */
  current?: true;
}

/** Reads, kept for the life of a lineage panel, so moving between lines asks again for nothing. */
export type ReadCache = Map<string, Promise<ReadResult>>;

function cachedRead(api: ApiClient, cache: ReadCache, args: ReadArgs): Promise<ReadResult> {
  const key = JSON.stringify(args);
  let found = cache.get(key);
  if (!found) {
    found = api.call('read', args);
    // A failure is not kept: the next ask tries again.
    found.catch(() => cache.delete(key));
    cache.set(key, found);
  }
  return found;
}

/**
 * Finds the line with `lineId` in a note, reading from `args` and then each next span
 * until it is found or the note ends (a note longer than one span arrives in parts, and
 * is read to its end: a line past some fixed count of spans is not "unresolved").
 */
async function findLine(
  api: ApiClient,
  cache: ReadCache,
  args: ReadArgs,
  lineId: string,
): Promise<{ line: ObsLine; raw: string | undefined } | undefined> {
  let request = args;
  let from = 0;
  for (;;) {
    const read = await cachedRead(api, cache, request);
    const line = read.lines?.find((l) => l.loc.line_id === lineId);
    if (line) return { line, raw: rawLine(read, line) };
    if (!read.truncated || !read.next) return undefined;
    if (read.next[0] <= from) {
      // A next span that does not move on would loop for ever: say so, do not guess.
      throw new ApiError(
        0,
        'internal',
        `The read of ${args.note ?? 'the note'} did not move past line ${String(from)}.`,
      );
    }
    from = read.next[0];
    request = { ...args, lines: read.next };
  }
}

function failure(error: unknown): ApiError {
  return error instanceof ApiError
    ? error
    : new ApiError(0, 'network', error instanceof Error ? error.message : String(error));
}

/** A line given by where the index located it (a `superseded_by` entry). */
async function lineAt(api: ApiClient, cache: ReadCache, loc: NoteLoc): Promise<ChainStep> {
  const base = { vault: loc.vault, note: loc.note, line_id: loc.line_id ?? '' };
  try {
    const found = await findLine(
      api,
      cache,
      {
        note: loc.note,
        vault: loc.vault,
        ...(loc.lines ? { lines: loc.lines } : {}),
        verbosity: 'detailed',
      },
      base.line_id,
    );
    return { ...base, line: found?.line, raw: found?.raw, unresolved: !found };
  } catch (error) {
    if ((error as ApiError).code === 'not_found') {
      return { ...base, line: undefined, raw: undefined, unresolved: true };
    }
    return { ...base, line: undefined, raw: undefined, unresolved: false, failed: failure(error) };
  }
}

/**
 * A line given by a pointer `[[Title#^id]]`. Pointers resolve inside the pointing
 * note's own vault (contract 7.8 row 39), so the line is looked for there and nowhere
 * else.
 */
async function lineByPointer(
  api: ApiClient,
  cache: ReadCache,
  target: string,
  lineId: string,
  vault: string,
): Promise<ChainStep> {
  const base = { vault, note: target, line_id: lineId };
  try {
    const found = await findLine(
      api,
      cache,
      { note: target, vault, verbosity: 'detailed' },
      lineId,
    );
    return found
      ? { ...base, note: found.line.loc.note, line: found.line, raw: found.raw, unresolved: false }
      : { ...base, line: undefined, raw: undefined, unresolved: true };
  } catch (error) {
    const code = (error as ApiError).code;
    if (code === 'not_found') {
      return { ...base, line: undefined, raw: undefined, unresolved: true };
    }
    return { ...base, line: undefined, raw: undefined, unresolved: false, failed: failure(error) };
  }
}

/** How many steps the chain loads before it asks to load more (spec 8.3). */
export const CHAIN_PAGE = 20;

export interface ReplacementChain {
  /** Oldest first; the current line is among them, marked `current`. */
  steps: ChainStep[];
  loading: boolean;
  /** Steps exist past the ones loaded. */
  more: boolean;
  loadMore: () => void;
  /** Walks again, after a step could not be read. */
  retry: () => void;
}

const stepKey = (s: { vault?: string | undefined; note: string; line_id: string }) =>
  `${s.vault ?? ''}\n${s.note}\n${s.line_id}`;

/**
 * The `[supersedes]` / `superseded_by` chain of `line` (spec 8.3): back along the line's
 * own `supersedes` pointers to what it replaced, forward along `superseded_by` to what
 * replaced it, oldest first, at most `CHAIN_PAGE` steps besides the line until
 * `loadMore`. A step whose pointer does not resolve says so and ends its branch. The
 * whole chain is read whatever date a view shows: `read` takes no `as_of` for a note,
 * and each step shows when it was valid.
 */
export function useReplacementChain(
  line: ObsLine | undefined,
  raw: string | undefined,
  cache: ReadCache,
): ReplacementChain {
  const api = useApi();
  const [limit, setLimit] = useState(CHAIN_PAGE);
  const lineKey = line ? stepKey({ ...line.loc, line_id: line.loc.line_id ?? '' }) : null;
  const [result, setResult] = useState<{
    key: string;
    lineKey: string;
    steps: ChainStep[];
    more: boolean;
  } | null>(null);
  const [shownFor, setShownFor] = useState(lineKey);
  if (shownFor !== lineKey) {
    setShownFor(lineKey);
    setLimit(CHAIN_PAGE);
  }
  const [attempt, setAttempt] = useState(0);
  const runKey = lineKey === null ? null : `${lineKey}\n${String(limit)}\n${String(attempt)}`;

  useEffect(() => {
    const start = line;
    if (!start || runKey === null || lineKey === null) return;
    let cancelled = false;
    const seen = new Set<string>([stepKey({ ...start.loc, line_id: start.loc.line_id ?? '' })]);
    let budget = limit;

    async function walk() {
      if (!start) return;
      const backward: ChainStep[] = [];
      const forward: ChainStep[] = [];
      let more = false;

      // Back: what this line replaced, and what that replaced.
      let frontier: ObsLine[] = [start];
      while (frontier.length > 0 && !cancelled) {
        const next: ObsLine[] = [];
        for (const from of frontier) {
          for (const pointer of from.pointers.filter((p) => p.type === 'supersedes')) {
            if (budget <= 0) {
              more = true;
              break;
            }
            const step = pointer.resolved
              ? await lineByPointer(api, cache, pointer.target, pointer.line_id, from.loc.vault)
              : {
                  vault: from.loc.vault,
                  note: pointer.target,
                  line_id: pointer.line_id,
                  line: undefined,
                  raw: undefined,
                  unresolved: true,
                };
            const key = stepKey(step);
            if (seen.has(key)) continue;
            seen.add(key);
            budget -= 1;
            backward.push(step);
            if (step.line) next.push(step.line);
          }
        }
        frontier = next;
      }

      // Forward: what replaced this line, and what replaced that.
      frontier = [start];
      while (frontier.length > 0 && !cancelled) {
        const next: ObsLine[] = [];
        for (const from of frontier) {
          for (const loc of from.superseded_by ?? []) {
            if (budget <= 0) {
              more = true;
              break;
            }
            const key = stepKey({ ...loc, line_id: loc.line_id ?? '' });
            if (seen.has(key)) continue;
            seen.add(key);
            budget -= 1;
            const step = await lineAt(api, cache, loc);
            forward.push(step);
            if (step.line) next.push(step.line);
          }
        }
        frontier = next;
      }

      if (cancelled || runKey === null || lineKey === null) return;
      const current: ChainStep = {
        vault: start.loc.vault,
        note: start.loc.note,
        line_id: start.loc.line_id ?? '',
        line: start,
        raw,
        unresolved: false,
        current: true,
      };
      setResult({
        key: runKey,
        lineKey,
        steps: [...backward.reverse(), current, ...forward],
        more,
      });
    }
    void walk();
    return () => {
      cancelled = true;
    };
  }, [api, cache, runKey, lineKey, line, raw, limit]);

  const loadMore = useCallback(() => {
    setLimit((l) => l + CHAIN_PAGE);
  }, []);
  // Failed reads are not cached, so walking again asks for them again.
  const retry = useCallback(() => {
    setAttempt((a) => a + 1);
  }, []);

  const done = result !== null && result.key === runKey;
  // While more steps load, the steps already shown stay.
  const shown = result !== null && result.lineKey === lineKey ? result.steps : [];
  return {
    steps: shown,
    loading: runKey !== null && !done,
    more: done && result.more,
    loadMore,
    retry,
  };
}

/** A read cache that lasts as long as the component holding it. */
export function useReadCache(): ReadCache {
  const [cache] = useState<ReadCache>(() => new Map());
  return cache;
}
