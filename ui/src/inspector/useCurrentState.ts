// Loads incoming relation links and walks forward replacements/contradictions for the
// selected line in the Inspector (issue #970), then evaluates its current state for the
// selected effective date. Never emits a transient `current` badge while loading, enforces
// caller read-vault boundaries, and deduplicates `links` queries with the shared cache.

import { useCallback, useEffect, useMemo, useState } from 'react';

import { ApiError, type ApiClient } from '../api/client';
import type {
  LinksArgs,
  LinksResult,
  NoteLoc,
  ObsLine,
  ReadArgs,
  ReadResult,
} from '../api/generated';
import { rawLine } from '../provenance';
import {
  MAX_CHAIN_NODES,
  MAX_LINK_PAGES,
  directSuccessorsOf,
  evaluateCurrentState,
  isRecordCut,
  lineLocKey,
  type CurrentStateEvaluation,
  type IncomingLinkSummary,
  type ResolvedNode,
} from './current-state';

/** Already-read observation lines in the open note, keyed by `lineLocKey`. */
export type KnownLineMap = ReadonlyMap<string, { line: ObsLine; raw: string | undefined }>;

/** Shared per-revision cache for `links` calls so the banner and WhyPanel share page 1. */
export type LinksCache = Map<string, Promise<LinksResult>>;

export type CurrentStateQuery =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'ready'; evaluation: CurrentStateEvaluation; retry: () => void };

function isNoteEnd(end: unknown): end is NoteLoc {
  return typeof end === 'object' && end !== null && 'note' in end;
}

function asApiError(error: unknown): ApiError {
  return error instanceof ApiError
    ? error
    : new ApiError(0, 'network', error instanceof Error ? error.message : String(error));
}

function isHiddenError(error: ApiError): boolean {
  return (
    error.code === 'not_found' ||
    error.code === 'refused' ||
    error.status === 404 ||
    error.status === 403
  );
}

/** Reads `signal.aborted` without TypeScript narrowing it to false across `await` points. */
function isAborted(signal: AbortSignal): boolean {
  return signal.aborted;
}

/**
 * Calls `links` through a per-revision cache keyed by exact arguments.
 * Failures evict all cached pages for the same `(vault, note, line_id)` so retries
 * and `cursor_expired` restarts always hit the server cleanly.
 */
export function cachedLinksCall(
  api: ApiClient,
  cache: LinksCache,
  args: LinksArgs,
  signal?: AbortSignal,
): Promise<LinksResult> {
  if (signal?.aborted) {
    return Promise.reject(new DOMException('Aborted', 'AbortError'));
  }
  const key = JSON.stringify(args);
  let promise = cache.get(key);
  if (!promise) {
    promise = api.call('links', args);
    promise.catch(() => {
      cache.delete(key);
      // Also clear sibling pages for the same subject on failure (e.g. cursor_expired).
      for (const cachedKey of [...cache.keys()]) {
        try {
          const parsed = JSON.parse(cachedKey) as LinksArgs;
          if (
            parsed.vault === args.vault &&
            parsed.note === args.note &&
            parsed.line_id === args.line_id &&
            parsed.direction === args.direction
          ) {
            cache.delete(cachedKey);
          }
        } catch {
          // Ignore malformed key.
        }
      }
    });
    cache.set(key, promise);
  }
  if (!signal) return promise;
  return new Promise<LinksResult>((resolve, reject) => {
    const onAbort = () => {
      reject(new DOMException('Aborted', 'AbortError'));
    };
    signal.addEventListener('abort', onAbort, { once: true });
    promise.then(
      (value) => {
        signal.removeEventListener('abort', onAbort);
        if (!signal.aborted) resolve(value);
      },
      (err: unknown) => {
        signal.removeEventListener('abort', onAbort);
        if (!signal.aborted) reject(err instanceof Error ? err : new Error(String(err)));
      },
    );
  });
}

async function fetchIncomingLinks(
  api: ApiClient,
  cache: LinksCache,
  loc: Pick<NoteLoc, 'vault' | 'note' | 'line_id'>,
  signal: AbortSignal,
): Promise<IncomingLinkSummary> {
  if (!loc.line_id) {
    return { complete: false, supersedes: [], contradicts: [] };
  }
  const base: LinksArgs = {
    note: loc.note,
    vault: loc.vault,
    line_id: loc.line_id,
    kind: ['relation'],
    direction: 'in',
    limit: 20,
    verbosity: 'detailed',
  };

  let restarted = false;
  for (;;) {
    const supersedes: NoteLoc[] = [];
    const contradicts: NoteLoc[] = [];
    let cursor: string | undefined;
    let pages = 0;
    let cut = false;

    try {
      for (;;) {
        if (signal.aborted) {
          throw new DOMException('Aborted', 'AbortError');
        }
        const args: LinksArgs = cursor ? { ...base, cursor } : base;
        const result = await cachedLinksCall(api, cache, args, signal);
        pages += 1;
        if (result.cut) cut = true;
        for (const edge of result.edges ?? []) {
          if (!isNoteEnd(edge.from)) continue;
          if (edge.name === 'supersedes') supersedes.push(edge.from);
          else if (edge.name === 'contradicts') contradicts.push(edge.from);
        }
        if (!result.more) {
          return {
            complete: !cut,
            ...(cut ? { cut: true } : {}),
            supersedes,
            contradicts,
          };
        }
        if (!result.cursor || pages >= MAX_LINK_PAGES) {
          return {
            complete: false,
            truncated: true,
            ...(cut ? { cut: true } : {}),
            supersedes,
            contradicts,
          };
        }
        cursor = result.cursor;
      }
    } catch (error) {
      if (signal.aborted) throw error;
      const apiErr = asApiError(error);
      if (cursor && apiErr.code === 'cursor_expired' && !restarted) {
        restarted = true;
        continue;
      }
      return {
        complete: false,
        error: apiErr,
        supersedes,
        contradicts,
      };
    }
  }
}

async function readLineInNote(
  api: ApiClient,
  readCache: Map<string, Promise<ReadResult>>,
  args: ReadArgs,
  lineId: string,
  signal: AbortSignal,
): Promise<{ line: ObsLine; raw: string | undefined } | undefined> {
  let request = args;
  let from = 0;
  for (;;) {
    if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
    const key = JSON.stringify(request);
    let promise = readCache.get(key);
    if (!promise) {
      promise = api.call('read', request);
      promise.catch(() => readCache.delete(key));
      readCache.set(key, promise);
    }
    const read = await promise;
    if (isAborted(signal)) throw new DOMException('Aborted', 'AbortError');
    const found = read.lines?.find((l) => l.loc.line_id === lineId);
    if (found) return { line: found, raw: rawLine(read, found) };
    if (!read.truncated || !read.next) return undefined;
    if (read.next[0] <= from) {
      throw new ApiError(
        0,
        'internal',
        `The read of ${args.note ?? 'the note'} did not advance past line ${String(from)}.`,
      );
    }
    from = read.next[0];
    request = { ...args, lines: read.next };
  }
}

async function fetchNodeByLoc(
  api: ApiClient,
  loc: NoteLoc,
  knownLines: KnownLineMap,
  readable: ReadonlySet<string>,
  readCache: Map<string, Promise<ReadResult>>,
  signal: AbortSignal,
): Promise<ResolvedNode> {
  if (!loc.line_id || !readable.has(loc.vault)) {
    return { status: 'hidden' };
  }
  const key = lineLocKey(loc);
  const known = knownLines.get(key);
  if (known && !isRecordCut(known.line)) {
    return { status: 'loaded', loc: known.line.loc, line: known.line, raw: known.raw };
  }
  try {
    let found = await readLineInNote(
      api,
      readCache,
      {
        note: loc.note,
        vault: loc.vault,
        ...(loc.lines ? { lines: loc.lines } : {}),
        verbosity: 'detailed',
      },
      loc.line_id,
      signal,
    );
    // If the indexed span moved within the same note, scan the note from the start once.
    if (!found && loc.lines) {
      found = await readLineInNote(
        api,
        readCache,
        { note: loc.note, vault: loc.vault, verbosity: 'detailed' },
        loc.line_id,
        signal,
      );
    }
    if (!found) return { status: 'hidden' };
    if (!readable.has(found.line.loc.vault)) return { status: 'hidden' };
    return { status: 'loaded', loc: found.line.loc, line: found.line, raw: found.raw };
  } catch (error) {
    if (signal.aborted) throw error;
    const apiErr = asApiError(error);
    if (isHiddenError(apiErr)) return { status: 'hidden' };
    if (apiErr.code === 'ambiguous') return { status: 'ambiguous' };
    return { status: 'error', error: apiErr, reason: apiErr.message };
  }
}

async function fetchNodeByPointer(
  api: ApiClient,
  vault: string,
  target: string,
  lineId: string,
  knownLines: KnownLineMap,
  readable: ReadonlySet<string>,
  readCache: Map<string, Promise<ReadResult>>,
  signal: AbortSignal,
): Promise<ResolvedNode> {
  if (!readable.has(vault)) return { status: 'hidden' };
  for (const known of knownLines.values()) {
    if (
      known.line.loc.vault === vault &&
      known.line.loc.line_id === lineId &&
      !isRecordCut(known.line)
    ) {
      return { status: 'loaded', loc: known.line.loc, line: known.line, raw: known.raw };
    }
  }
  try {
    const found = await readLineInNote(
      api,
      readCache,
      { note: target, vault, verbosity: 'detailed' },
      lineId,
      signal,
    );
    if (!found) return { status: 'hidden' };
    if (!readable.has(found.line.loc.vault)) return { status: 'hidden' };
    return { status: 'loaded', loc: found.line.loc, line: found.line, raw: found.raw };
  } catch (error) {
    if (signal.aborted) throw error;
    const apiErr = asApiError(error);
    if (isHiddenError(apiErr)) return { status: 'hidden' };
    if (apiErr.code === 'ambiguous') return { status: 'ambiguous' };
    return { status: 'error', error: apiErr, reason: apiErr.message };
  }
}

interface LoadedGraph {
  key: string;
  incoming: IncomingLinkSummary;
  nodes: Map<string, ResolvedNode>;
  outgoingContradictions: Map<string, ResolvedNode>;
  walkTruncated: boolean;
}

async function resolveCurrentStateGraph(
  api: ApiClient,
  linksCache: LinksCache,
  root: ObsLine,
  runKey: string,
  knownLines: KnownLineMap,
  readable: ReadonlySet<string>,
  signal: AbortSignal,
): Promise<LoadedGraph | undefined> {
  const readCache = new Map<string, Promise<ReadResult>>();
  const nodes = new Map<string, ResolvedNode>();
  const outgoingContradictions = new Map<string, ResolvedNode>();
  let walkTruncated = false;

  // 1. Incoming relation links on the selected line (shared with LineagePanel via cache).
  const incoming = await fetchIncomingLinks(api, linksCache, root.loc, signal);
  if (isAborted(signal)) return undefined;

  const rootKey = lineLocKey(root.loc);
  const visited = new Set<string>([rootKey]);
  let inspected = 0;

  const ensureNode = async (loc: NoteLoc): Promise<ResolvedNode | undefined> => {
    const key = lineLocKey(loc);
    const existing = nodes.get(key);
    if (existing) return existing;
    if (inspected >= MAX_CHAIN_NODES) {
      walkTruncated = true;
      return undefined;
    }
    inspected += 1;
    const node = await fetchNodeByLoc(api, loc, knownLines, readable, readCache, signal);
    if (isAborted(signal)) return undefined;
    nodes.set(key, node);
    return node;
  };

  // Helper to inspect contradictions pointing at any line (and whether each contradiction
  // itself was superseded, so resolved historical disputes are not mislabeled active).
  const loadContradictions = async (locs: readonly NoteLoc[]) => {
    for (const cLoc of locs) {
      if (isAborted(signal)) return;
      const node = await ensureNode(cLoc);
      if (!node || node.status !== 'loaded') continue;
      for (const replLoc of node.line.superseded_by ?? []) {
        if (isAborted(signal)) return;
        await ensureNode(replLoc);
      }
    }
  };

  // 2. Load contradictions targeting the selected line.
  await loadContradictions(incoming.contradicts);
  if (isAborted(signal)) return undefined;

  // 3. Load outgoing contradiction targets when the selected line itself contradicts another.
  for (const pointer of root.pointers.filter((p) => p.type === 'contradicts' && p.resolved)) {
    if (isAborted(signal)) return undefined;
    const outKey = `${pointer.target}\n${pointer.line_id}`;
    if (outgoingContradictions.has(outKey)) continue;
    if (inspected >= MAX_CHAIN_NODES) {
      walkTruncated = true;
      break;
    }
    inspected += 1;
    const node = await fetchNodeByPointer(
      api,
      root.loc.vault,
      pointer.target,
      pointer.line_id,
      knownLines,
      readable,
      readCache,
      signal,
    );
    if (isAborted(signal)) return undefined;
    outgoingContradictions.set(outKey, node);
    if (node.status === 'loaded') {
      nodes.set(lineLocKey(node.loc), node);
      for (const replLoc of node.line.superseded_by ?? []) {
        if (isAborted(signal)) return undefined;
        await ensureNode(replLoc);
      }
    }
  }
  if (isAborted(signal)) return undefined;

  // 4. BFS forward through the replacement DAG.
  let frontier: NoteLoc[] = directSuccessorsOf(root, incoming);
  while (frontier.length > 0 && !isAborted(signal)) {
    const nextFrontier: NoteLoc[] = [];
    for (const loc of frontier) {
      if (isAborted(signal)) return undefined;
      const key = lineLocKey(loc);
      if (visited.has(key)) continue;
      visited.add(key);

      const node = await ensureNode(loc);
      if (isAborted(signal) || !node || node.status !== 'loaded') continue;

      // Fetch incoming links on each loaded successor so we detect both further
      // replacements and active disputes against terminal successors.
      const nodeIncoming = await fetchIncomingLinks(api, linksCache, node.loc, signal);
      if (isAborted(signal)) return undefined;
      const enriched: ResolvedNode = { ...node, incoming: nodeIncoming };
      nodes.set(key, enriched);

      await loadContradictions(nodeIncoming.contradicts);
      if (isAborted(signal)) return undefined;

      for (const nextLoc of directSuccessorsOf(node.line, nodeIncoming)) {
        const nextKey = lineLocKey(nextLoc);
        if (!visited.has(nextKey)) nextFrontier.push(nextLoc);
      }
    }
    frontier = nextFrontier;
  }

  if (isAborted(signal)) return undefined;
  return {
    key: runKey,
    incoming,
    nodes,
    outgoingContradictions,
    walkTruncated,
  };
}

/**
 * Loads the incoming relation links and forward replacement/contradiction graph for the
 * selected line, then evaluates its current state as of `day`.
 *
 * Returns `{ status: 'loading' }` synchronously whenever the line, revision, access set,
 * or retry attempt changes (and whenever `enabled` is false during fast keyboard moves),
 * ensuring no transient `current` badge is ever shown before verification finishes.
 */
export function useCurrentState({
  api,
  linksCache,
  line,
  raw,
  day,
  asOf,
  readableVaults,
  knownLines,
  revisionKey,
  enabled = true,
}: {
  api: ApiClient;
  linksCache: LinksCache;
  line: ObsLine | undefined;
  raw: string | undefined;
  day: string;
  asOf: string | undefined;
  readableVaults: readonly string[];
  knownLines: KnownLineMap;
  revisionKey: string;
  /** False while `AtRest` holds back server lookups during rapid selection moves. */
  enabled?: boolean;
}): CurrentStateQuery {
  const [attempt, setAttempt] = useState(0);
  const vaultsKey = readableVaults.join('\n');
  const targetKey = line
    ? JSON.stringify([
        line.loc.vault,
        line.loc.note,
        line.loc.line_id ?? null,
        revisionKey,
        vaultsKey,
        attempt,
      ])
    : null;

  const [loaded, setLoaded] = useState<LoadedGraph | null>(null);

  const retry = useCallback(() => {
    linksCache.clear();
    setAttempt((n) => n + 1);
  }, [linksCache]);

  useEffect(() => {
    if (!enabled || !line || targetKey === null) return;
    if (loaded?.key === targetKey) return;

    const controller = new AbortController();
    const { signal } = controller;
    const readable = new Set(readableVaults);

    resolveCurrentStateGraph(api, linksCache, line, targetKey, knownLines, readable, signal).then(
      (graph) => {
        if (!isAborted(signal) && graph) setLoaded(graph);
      },
      (error: unknown) => {
        if (isAborted(signal)) return;
        setLoaded({
          key: targetKey,
          incoming: { complete: false, error: asApiError(error), supersedes: [], contradicts: [] },
          nodes: new Map(),
          outgoingContradictions: new Map(),
          walkTruncated: false,
        });
      },
    );

    return () => {
      controller.abort();
    };
    // `readableVaults` is captured via `vaultsKey` inside `targetKey`; `knownLines` tracks
    // `revisionKey`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, linksCache, enabled, line, targetKey, loaded?.key]);

  const evaluation = useMemo<CurrentStateEvaluation | undefined>(() => {
    if (!line || targetKey === null || !enabled || loaded === null || loaded.key !== targetKey) {
      return undefined;
    }
    return evaluateCurrentState({
      line,
      raw,
      day,
      asOf,
      readableVaults,
      incoming: loaded.incoming,
      nodes: loaded.nodes,
      outgoingContradictions: loaded.outgoingContradictions,
      walkTruncated: loaded.walkTruncated,
    });
  }, [line, raw, day, asOf, readableVaults, targetKey, enabled, loaded]);

  if (!line || targetKey === null) return { status: 'idle' };
  if (!evaluation) return { status: 'loading' };
  return { status: 'ready', evaluation, retry };
}
