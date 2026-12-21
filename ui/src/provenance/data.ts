// The calls the lineage of a line needs (design spec 8.3): its evidence edges, the lines
// that point at it, and its replacement chain. Every call goes through the typed client
// as the signed-in caller, so the server's vault rules decide what is listed: a read-set
// entry or a pointer into a vault the caller cannot read never arrives, and the page
// adds nothing of its own (not even a count).

import { useCallback, useEffect, useState } from 'react';

import type { ApiClient, ApiError } from '../api/client';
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
  const [page, setPage] = useState<{ key: string | null; cursor: string | undefined; n: number }>({
    key,
    cursor: undefined,
    n: 0,
  });
  if (page.key !== key) setPage({ key, cursor: undefined, n: page.n + 1 });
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
    if (cursor) setPage((p) => ({ key: p.key, cursor, n: p.n + 1 }));
  }, [cursor]);
  const reload = useCallback(() => {
    setPage((p) => ({ key: p.key, cursor: undefined, n: p.n + 1 }));
  }, []);

  const current = settled?.key === key ? settled : null;
  return {
    edges: current?.edges ?? [],
    loading: key !== null && settled?.n !== page.n,
    error: current?.error,
    more: current?.more ?? false,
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
  /** The pointer to it does not resolve, or the line could not be read. */
  unresolved: boolean;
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

/** A line given by where the index located it (a `superseded_by` entry). */
async function lineAt(
  api: ApiClient,
  cache: ReadCache,
  loc: NoteLoc,
  asOf: string | undefined,
): Promise<ChainStep> {
  const base = { vault: loc.vault, note: loc.note, line_id: loc.line_id ?? '' };
  try {
    const read = await cachedRead(api, cache, {
      note: loc.note,
      vault: loc.vault,
      ...(loc.lines ? { lines: loc.lines } : {}),
      ...(asOf ? { as_of: asOf } : {}),
      verbosity: 'detailed',
    });
    const line = read.lines?.find((l) => l.loc.line_id === loc.line_id);
    return { ...base, line, raw: line ? rawLine(read, line) : undefined, unresolved: !line };
  } catch {
    return { ...base, line: undefined, raw: undefined, unresolved: true };
  }
}

/** A line given by a pointer `[[Title#^id]]`: looked for in `vault` first, then anywhere readable. */
async function lineByPointer(
  api: ApiClient,
  cache: ReadCache,
  target: string,
  lineId: string,
  vault: string | undefined,
  asOf: string | undefined,
): Promise<ChainStep> {
  const tries: ReadArgs[] = [];
  const common = { note: target, ...(asOf ? { as_of: asOf } : {}), verbosity: 'detailed' as const };
  if (vault) tries.push({ ...common, vault });
  tries.push(common);
  for (const args of tries) {
    try {
      const read = await cachedRead(api, cache, args);
      const line = read.lines?.find((l) => l.loc.line_id === lineId);
      if (line) {
        return {
          vault: line.loc.vault,
          note: line.loc.note,
          line_id: lineId,
          line,
          raw: rawLine(read, line),
          unresolved: false,
        };
      }
    } catch {
      // not_found or ambiguous: try the next way, then say it does not resolve.
    }
  }
  return {
    vault: undefined,
    note: target,
    line_id: lineId,
    line: undefined,
    raw: undefined,
    unresolved: true,
  };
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
}

const stepKey = (s: { vault?: string | undefined; note: string; line_id: string }) =>
  `${s.vault ?? ''}\n${s.note}\n${s.line_id}`;

/**
 * The `[supersedes]` / `superseded_by` chain of `line` (spec 8.3): back along the line's
 * own `supersedes` pointers to what it replaced, forward along `superseded_by` to what
 * replaced it, oldest first, at most `CHAIN_PAGE` steps besides the line until
 * `loadMore`. A step whose pointer does not resolve says so and ends its branch.
 */
export function useReplacementChain(
  line: ObsLine | undefined,
  raw: string | undefined,
  asOf: string | undefined,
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
  const runKey = lineKey === null ? null : `${lineKey}\n${String(limit)}\n${asOf ?? ''}`;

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
              ? await lineByPointer(
                  api,
                  cache,
                  pointer.target,
                  pointer.line_id,
                  from.loc.vault,
                  asOf,
                )
              : {
                  vault: undefined,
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
            const step = await lineAt(api, cache, loc, asOf);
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
  }, [api, cache, runKey, lineKey, line, raw, limit, asOf]);

  const loadMore = useCallback(() => {
    setLimit((l) => l + CHAIN_PAGE);
  }, []);

  const done = result !== null && result.key === runKey;
  // While more steps load, the steps already shown stay.
  const shown = result !== null && result.lineKey === lineKey ? result.steps : [];
  return {
    steps: shown,
    loading: runKey !== null && !done,
    more: done && result.more,
    loadMore,
  };
}

/** A read cache that lasts as long as the component holding it. */
export function useReadCache(): ReadCache {
  const [cache] = useState<ReadCache>(() => new Map());
  return cache;
}
