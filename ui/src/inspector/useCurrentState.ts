// Loads incoming relation links and walks forward replacements/contradictions for the
// selected line in the Inspector (issue #970), then evaluates its current state for the
// selected effective date. Never emits a transient `current` badge while loading, enforces
// caller read-vault boundaries (reclassifying any 403/404 during verification as hidden),
// cancels underlying requests when all consumers abort, and scopes caches to the caller
// session and readable vaults.

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import { ApiError, MAX_RETRY_AFTER, type ApiClient } from '../api/client';
import type {
  LinksArgs,
  LinksResult,
  NoteLoc,
  ObsLine,
  ReadArgs,
  ReadResult,
  Session,
  ToolArgs,
  ToolName,
  ToolResult,
} from '../api/generated';
import type { SessionValue } from '../app/session-context';
import { rawLine } from '../provenance';
import {
  MAX_CHAIN_NODES,
  MAX_LINK_PAGES,
  directSuccessorsOf,
  evaluateCurrentState,
  isRecordCut,
  lineLocKey,
  outgoingContradictionKey,
  type CurrentStateEvaluation,
  type IncomingLinkSummary,
  type ResolvedNode,
} from './current-state';

/** Already-read observation lines in the open note, keyed by `lineLocKey`. */
export type KnownLineMap = ReadonlyMap<string, { line: ObsLine; raw: string | undefined }>;

/** Reference-counted cache entry so cancelling all consumers aborts the underlying fetch. */
export interface CachedLinksEntry {
  id: number;
  visitId: number;
  promise: Promise<LinksResult>;
  controller: AbortController;
  waiters: number;
  settled: boolean;
}

let nextCachedLinksEntryId = 0;

/**
 * Per-cache Retry-After cooldowns keyed by exact `links` args (independent of visitId)
 * so opening Why this line or revisiting cannot bypass a server-requested Retry-After.
 */
const linksCooldowns = new WeakMap<LinksCache, Map<string, { until: number; error: ApiError }>>();

function getCooldownMap(cache: LinksCache): Map<string, { until: number; error: ApiError }> {
  let map = linksCooldowns.get(cache);
  if (!map) {
    map = new Map();
    linksCooldowns.set(cache, map);
  }
  return map;
}

/** Shared per-session, per-revision cache for `links` calls. */
export type LinksCache = Map<string, CachedLinksEntry>;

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
  // HTTP 429 rate limits also carry code `'refused'` in Exograph's contract, but are
  // transient and retryable rather than access denials.
  if (error.status === 429) return false;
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

/** Normalizes a note path for exact path matching (no leading `./` or `/` or `.md`). */
function barePath(path: string): string {
  return path
    .trim()
    .replace(/^\.?\//, '')
    .replace(/\.md$/i, '');
}

/**
 * Calls `links` through a per-session, per-revision cache keyed by exact arguments and
 * optional write-session id. Reference-counts attached `AbortSignal`s so when every
 * consumer aborts, the underlying request is aborted and evicted. Failures evict all
 * cached pages for the same `(vault, note, line_id)` so retries and `cursor_expired`
 * restarts always hit the server cleanly.
 */
export function cachedLinksCall(
  api: ApiClient,
  cache: LinksCache,
  args: LinksArgs,
  options?: { signal?: AbortSignal; session?: string; visitId?: number },
): Promise<LinksResult> {
  const signal = options?.signal;
  if (signal?.aborted) {
    return Promise.reject(new DOMException('Aborted', 'AbortError'));
  }
  // Requests bound to a specific write session bypass the shared read cache and forward
  // all options directly.
  if (options?.session !== undefined) {
    return api.call('links', args, options);
  }
  const argsKey = JSON.stringify(args);
  const cooldownMap = getCooldownMap(cache);
  const activeCooldown = cooldownMap.get(argsKey);
  if (activeCooldown) {
    const remainingMs = activeCooldown.until - Date.now();
    if (remainingMs > 0) {
      const remainingSec = Math.max(1, Math.ceil(remainingMs / 1000));
      const { error } = activeCooldown;
      return Promise.reject(
        new ApiError(
          error.status,
          error.code,
          error.message,
          error.body,
          error.field,
          remainingSec,
        ),
      );
    }
    cooldownMap.delete(argsKey);
  }

  const visitId = options?.visitId ?? 0;
  const key = JSON.stringify([visitId, argsKey]);
  let entry = cache.get(key);
  if (!entry) {
    const controller = new AbortController();
    const promise = api.call('links', args, { signal: controller.signal });
    const created: CachedLinksEntry = {
      id: ++nextCachedLinksEntryId,
      visitId,
      promise,
      controller,
      waiters: 0,
      settled: false,
    };
    entry = created;
    promise.then(
      () => {
        created.settled = true;
      },
      (err: unknown) => {
        created.settled = true;
        if (cache.get(key) === created) cache.delete(key);
        if (err instanceof ApiError && err.retryAfter !== undefined && err.retryAfter > 0) {
          const waitSec = Math.min(err.retryAfter, MAX_RETRY_AFTER);
          cooldownMap.set(argsKey, { until: Date.now() + waitSec * 1000, error: err });
        }
        // Never evict newer requests (or any sibling on consumer-driven AbortError); only
        // clear older sibling pages of the same subject on server failures (e.g. cursor_expired).
        if (err instanceof DOMException && err.name === 'AbortError') return;
        for (const [cachedKey, cachedEntry] of [...cache.entries()]) {
          if (cachedEntry.id >= created.id) continue;
          try {
            const [, rawArgs] = JSON.parse(cachedKey) as [number, string];
            const parsed = JSON.parse(rawArgs) as LinksArgs;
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
      },
    );
    cache.set(key, created);
  }

  const active = entry;
  if (!signal) {
    // Count untracked consumers so aborting another signal-bearing consumer cannot
    // cancel a shared request still awaited without an AbortSignal.
    active.waiters += 1;
    return active.promise;
  }
  active.waiters += 1;
  return new Promise<LinksResult>((resolve, reject) => {
    let released = false;
    const release = () => {
      if (released) return;
      released = true;
      active.waiters = Math.max(0, active.waiters - 1);
      if (active.waiters === 0 && !active.settled) {
        if (cache.get(key) === active) cache.delete(key);
        active.controller.abort();
      }
    };
    const onAbort = () => {
      release();
      reject(new DOMException('Aborted', 'AbortError'));
    };
    signal.addEventListener('abort', onAbort, { once: true });
    active.promise.then(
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
  visitId?: number,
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
    let malformedEdges = 0;

    try {
      for (;;) {
        if (isAborted(signal)) {
          throw new DOMException('Aborted', 'AbortError');
        }
        const args: LinksArgs = cursor ? { ...base, cursor } : base;
        const result = await cachedLinksCall(
          api,
          cache,
          args,
          visitId !== undefined ? { signal, visitId } : { signal },
        );
        pages += 1;
        if (result.cut) cut = true;
        for (const edge of result.edges ?? []) {
          if (edge.name !== 'supersedes' && edge.name !== 'contradicts') continue;
          if (!isNoteEnd(edge.from) || !edge.from.line_id) {
            malformedEdges += 1;
            continue;
          }
          if (edge.name === 'supersedes') supersedes.push(edge.from);
          else contradicts.push(edge.from);
        }
        if (!result.more) {
          return {
            complete: !cut && malformedEdges === 0,
            ...(cut ? { cut: true } : {}),
            ...(malformedEdges > 0 ? { malformedEdges } : {}),
            supersedes,
            contradicts,
          };
        }
        if (!result.cursor || pages >= MAX_LINK_PAGES) {
          return {
            complete: false,
            truncated: true,
            ...(cut ? { cut: true } : {}),
            ...(malformedEdges > 0 ? { malformedEdges } : {}),
            supersedes,
            contradicts,
          };
        }
        cursor = result.cursor;
      }
    } catch (error) {
      if (isAborted(signal)) throw error;
      const apiErr = asApiError(error);
      if (cursor && apiErr.code === 'cursor_expired' && !restarted) {
        restarted = true;
        continue;
      }
      if (isHiddenError(apiErr)) {
        return {
          complete: false,
          accessDenied: true,
          supersedes: [],
          contradicts: [],
        };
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
    if (isAborted(signal)) throw new DOMException('Aborted', 'AbortError');
    const key = JSON.stringify(request);
    let promise = readCache.get(key);
    if (!promise) {
      promise = api.call('read', request, { signal });
      promise.catch(() => readCache.delete(key));
      readCache.set(key, promise);
    }
    const read = await promise;
    if (isAborted(signal)) throw new DOMException('Aborted', 'AbortError');
    const found = read.lines?.find((l) => l.loc.line_id === lineId);
    if (found) return { line: found, raw: rawLine(read, found) };
    if (!read.truncated || !read.next) return undefined;
    if (read.next[0] <= from) {
      throw new ApiError(0, 'internal', 'The server read did not advance to the next page.');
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
    if (isAborted(signal)) throw error;
    const apiErr = asApiError(error);
    if (isHiddenError(apiErr)) return { status: 'hidden' };
    if (apiErr.code === 'ambiguous') return { status: 'ambiguous' };
    // Never propagate raw external API error messages (which may echo restricted paths).
    return { status: 'error', error: apiErr };
  }
}

async function fetchNodeByPointer(
  api: ApiClient,
  vault: string,
  target: string,
  lineId: string,
  openNoteVault: string,
  openNotePath: string,
  knownLines: KnownLineMap,
  readable: ReadonlySet<string>,
  readCache: Map<string, Promise<ReadResult>>,
  signal: AbortSignal,
): Promise<ResolvedNode> {
  if (!readable.has(vault)) return { status: 'hidden' };
  // Only reuse the open note's already-read line when the pointer explicitly names the
  // open note's vault and path; title pointers always resolve via the server so duplicate
  // titles across notes return `ambiguous` or resolve to the right note.
  if (vault === openNoteVault && barePath(target) === barePath(openNotePath)) {
    const known = knownLines.get(lineLocKey({ vault, note: openNotePath, line_id: lineId }));
    if (known && !isRecordCut(known.line)) {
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
    if (isAborted(signal)) throw error;
    const apiErr = asApiError(error);
    if (isHiddenError(apiErr)) return { status: 'hidden' };
    if (apiErr.code === 'ambiguous') return { status: 'ambiguous' };
    // Never propagate raw external API error messages (which may echo restricted paths).
    return { status: 'error', error: apiErr };
  }
}

interface LoadedGraph {
  key: string;
  incoming: IncomingLinkSummary;
  nodes: Map<string, ResolvedNode>;
  outgoingContradictions: Map<string, ResolvedNode>;
  walkTruncated: boolean;
  /** Internal set of lineLocKeys denied (403/404 or unreadable vault) during this run. */
  deniedKeys: ReadonlySet<string>;
  /** Internal set of lineLocKeys hidden or failed during this run (for Cited by filtering). */
  blockedKeys: ReadonlySet<string>;
}

async function resolveCurrentStateGraph(
  api: ApiClient,
  linksCache: LinksCache,
  root: ObsLine,
  runKey: string,
  knownLines: KnownLineMap,
  readable: ReadonlySet<string>,
  visitId: number,
  signal: AbortSignal,
): Promise<LoadedGraph | undefined> {
  const readCache = new Map<string, Promise<ReadResult>>();
  // Per-run links cache for non-root nodes so external notes' incoming links are always
  // re-fetched alongside fresh reads (never kept stale across note-level navigation),
  // while deduplicating repeated visits to the same diamond node within one run.
  const externalLinksCache: LinksCache = new Map();
  const nodes = new Map<string, ResolvedNode>();
  const outgoingContradictions = new Map<string, ResolvedNode>();
  const deniedKeys = new Set<string>();
  const blockedKeys = new Set<string>();
  const rootKey = lineLocKey(root.loc);
  let walkTruncated = false;

  // Defense in depth: never issue lookups when caller lacks read access to the root vault.
  if (!readable.has(root.loc.vault)) {
    deniedKeys.add(rootKey);
    blockedKeys.add(rootKey);
    return {
      key: runKey,
      incoming: { complete: false, accessDenied: true, supersedes: [], contradicts: [] },
      nodes,
      outgoingContradictions,
      walkTruncated: false,
      deniedKeys,
      blockedKeys,
    };
  }

  // 1. Incoming relation links on the selected line (shared within this visit with LineagePanel).
  const incoming = await fetchIncomingLinks(api, linksCache, root.loc, signal, visitId);
  if (isAborted(signal)) return undefined;
  if (incoming.accessDenied) {
    deniedKeys.add(rootKey);
    blockedKeys.add(rootKey);
    return {
      key: runKey,
      incoming,
      nodes,
      outgoingContradictions,
      walkTruncated: false,
      deniedKeys,
      blockedKeys,
    };
  }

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
    if (node.status === 'hidden') {
      deniedKeys.add(key);
      blockedKeys.add(key);
    } else if (node.status === 'error' || node.status === 'ambiguous') {
      blockedKeys.add(key);
    }
    return node;
  };

  // Enrich a loaded contradiction or contradiction target with its incoming relation links
  // AND verify incoming links on each of its replacements so an unchecked replacement can
  // never clear an active dispute.
  const inspectContradictionNode = async (
    key: string,
    node: Extract<ResolvedNode, { status: 'loaded' }>,
  ): Promise<ResolvedNode | undefined> => {
    if (node.incoming) return node;
    const cIncoming = await fetchIncomingLinks(api, externalLinksCache, node.loc, signal);
    if (isAborted(signal)) return undefined;
    if (cIncoming.accessDenied) {
      const hidden: ResolvedNode = { status: 'hidden' };
      nodes.set(key, hidden);
      deniedKeys.add(key);
      blockedKeys.add(key);
      return hidden;
    }
    if (cIncoming.error) {
      blockedKeys.add(key);
    }
    const enriched: ResolvedNode = { ...node, incoming: cIncoming };
    nodes.set(key, enriched);
    for (const replLoc of directSuccessorsOf(node.line, cIncoming)) {
      if (isAborted(signal)) return undefined;
      const replNode = await ensureNode(replLoc);
      if (isAborted(signal)) return undefined;
      if (replNode && replNode.status === 'loaded' && !replNode.incoming) {
        const replKey = lineLocKey(replNode.loc);
        const replIncoming = await fetchIncomingLinks(
          api,
          externalLinksCache,
          replNode.loc,
          signal,
        );
        if (isAborted(signal)) return undefined;
        if (replIncoming.accessDenied) {
          nodes.set(replKey, { status: 'hidden' });
          deniedKeys.add(replKey);
          blockedKeys.add(replKey);
        } else {
          if (replIncoming.error) blockedKeys.add(replKey);
          nodes.set(replKey, { ...replNode, incoming: replIncoming });
        }
      }
    }
    return enriched;
  };

  const loadContradictions = async (locs: readonly NoteLoc[]) => {
    for (const cLoc of locs) {
      if (isAborted(signal)) return;
      const node = await ensureNode(cLoc);
      if (!node || node.status !== 'loaded') continue;
      await inspectContradictionNode(lineLocKey(node.loc), node);
    }
  };

  const loadOutgoingContradictions = async (from: ObsLine) => {
    for (const pointer of from.pointers.filter((p) => p.type === 'contradicts' && p.resolved)) {
      if (isAborted(signal)) return;
      const outKey = outgoingContradictionKey(from.loc, pointer.target, pointer.line_id);
      if (outgoingContradictions.has(outKey)) continue;
      if (inspected >= MAX_CHAIN_NODES) {
        walkTruncated = true;
        break;
      }
      inspected += 1;
      const node = await fetchNodeByPointer(
        api,
        from.loc.vault,
        pointer.target,
        pointer.line_id,
        root.loc.vault,
        root.loc.note,
        knownLines,
        readable,
        readCache,
        signal,
      );
      if (isAborted(signal)) return;
      if (node.status === 'loaded') {
        const nodeKey = lineLocKey(node.loc);
        const existing = nodes.get(nodeKey);
        const baseNode = existing?.status === 'loaded' ? existing : node;
        if (!existing) nodes.set(nodeKey, baseNode);
        const enriched = await inspectContradictionNode(nodeKey, baseNode);
        if (isAborted(signal)) return;
        outgoingContradictions.set(outKey, enriched ?? { status: 'hidden' });
      } else {
        if (node.status === 'hidden') {
          for (const [k, entry] of knownLines) {
            if (
              entry.line.loc.vault === from.loc.vault &&
              entry.line.loc.line_id === pointer.line_id
            ) {
              deniedKeys.add(k);
              blockedKeys.add(k);
            }
          }
        }
        outgoingContradictions.set(outKey, node);
      }
    }
  };

  // 2. Load contradictions targeting the selected line.
  await loadContradictions(incoming.contradicts);
  if (isAborted(signal)) return undefined;

  // 3. Load outgoing contradiction targets when the selected line itself contradicts another.
  await loadOutgoingContradictions(root);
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
      // replacements and active disputes against terminal successors. If access was
      // revoked before `links` completes, immediately reclassify the node as hidden.
      const nodeIncoming = await fetchIncomingLinks(api, externalLinksCache, node.loc, signal);
      if (isAborted(signal)) return undefined;
      if (nodeIncoming.accessDenied) {
        nodes.set(key, { status: 'hidden' });
        deniedKeys.add(key);
        blockedKeys.add(key);
        continue;
      }
      if (nodeIncoming.error) {
        blockedKeys.add(key);
      }
      const enriched: ResolvedNode = { ...node, incoming: nodeIncoming };
      nodes.set(key, enriched);

      await loadContradictions(nodeIncoming.contradicts);
      if (isAborted(signal)) return undefined;

      await loadOutgoingContradictions(node.line);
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
    deniedKeys,
    blockedKeys,
  };
}

interface CurrentStateWithMeta {
  query: CurrentStateQuery;
  deniedKeys: ReadonlySet<string>;
  blockedKeys: ReadonlySet<string>;
}

const EMPTY_STRING_SET: ReadonlySet<string> = new Set();

function useCurrentStateWithMeta({
  api,
  linksCache,
  line,
  raw,
  day,
  asOf,
  callerKey,
  readableVaults,
  knownLines,
  revisionKey,
  visitId = 0,
  enabled = true,
}: {
  api: ApiClient;
  linksCache: LinksCache;
  line: ObsLine | undefined;
  raw: string | undefined;
  day: string;
  asOf: string | undefined;
  callerKey: string;
  readableVaults: readonly string[];
  knownLines: KnownLineMap;
  revisionKey: string;
  visitId?: number;
  enabled?: boolean;
}): CurrentStateWithMeta {
  const [attempt, setAttempt] = useState(0);
  const vaultsKey = readableVaults.join('\n');
  const targetKey = line
    ? JSON.stringify([
        line.loc.vault,
        line.loc.note,
        line.loc.line_id ?? null,
        revisionKey,
        callerKey,
        vaultsKey,
        visitId,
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

    resolveCurrentStateGraph(
      api,
      linksCache,
      line,
      targetKey,
      knownLines,
      readable,
      visitId,
      signal,
    ).then(
      (graph) => {
        if (!isAborted(signal) && graph) setLoaded(graph);
      },
      (error: unknown) => {
        if (isAborted(signal)) return;
        const apiErr = asApiError(error);
        const hidden = isHiddenError(apiErr);
        const rootKey = lineLocKey(line.loc);
        setLoaded({
          key: targetKey,
          incoming: hidden
            ? { complete: false, accessDenied: true, supersedes: [], contradicts: [] }
            : { complete: false, error: apiErr, supersedes: [], contradicts: [] },
          nodes: new Map(),
          outgoingContradictions: new Map(),
          walkTruncated: false,
          deniedKeys: hidden ? new Set([rootKey]) : EMPTY_STRING_SET,
          blockedKeys: new Set([rootKey]),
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

  if (!line || targetKey === null) {
    return {
      query: { status: 'idle' },
      deniedKeys: EMPTY_STRING_SET,
      blockedKeys: EMPTY_STRING_SET,
    };
  }
  if (!evaluation) {
    return {
      query: { status: 'loading' },
      deniedKeys: EMPTY_STRING_SET,
      blockedKeys: EMPTY_STRING_SET,
    };
  }
  return {
    query: { status: 'ready', evaluation, retry },
    deniedKeys: loaded?.key === targetKey ? loaded.deniedKeys : EMPTY_STRING_SET,
    blockedKeys: loaded?.key === targetKey ? loaded.blockedKeys : EMPTY_STRING_SET,
  };
}

/**
 * Loads the incoming relation links and forward replacement/contradiction graph for the
 * selected line, then evaluates its current state as of `day`.
 *
 * Returns `{ status: 'loading' }` synchronously whenever the line, revision, caller
 * identity, readable vaults, visit, or retry attempt changes (and whenever `enabled` is
 * false during fast keyboard moves), ensuring no transient `current` badge is ever shown.
 */
export function useCurrentState(
  params: Parameters<typeof useCurrentStateWithMeta>[0],
): CurrentStateQuery {
  return useCurrentStateWithMeta(params).query;
}

/**
 * Mirrors `AtRest`'s `requestAnimationFrame` + `delayMs` settling cadence for narrow
 * viewports (where `AtRest` is not mounted) so rapid `j`/`k` stepping skips intermediate
 * server lookups while initial deep-link loads settle immediately.
 */
export function useNarrowSettled(
  key: string | undefined,
  noteReady: boolean,
  active: boolean,
  delayMs: number,
): boolean {
  const [settled, setSettled] = useState<{ initialized: boolean; key: string | undefined }>({
    initialized: false,
    key: undefined,
  });
  if (!settled.initialized && noteReady) {
    setSettled({ initialized: true, key });
  } else if (key === undefined && settled.key !== undefined) {
    setSettled({ initialized: true, key: undefined });
  }
  useEffect(() => {
    if (!active || key === undefined || key === settled.key) return;
    let timer: number | undefined;
    const frame = window.requestAnimationFrame(() => {
      timer = window.setTimeout(() => {
        setSettled({ initialized: true, key });
      }, delayMs);
    });
    return () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(timer);
    };
  }, [active, key, settled.key, delayMs]);
  return settled.initialized && key === settled.key;
}

/** Extracts `${vault}\n${line_id}` identifiers from a set of `lineLocKey`s. */
function vaultLineIdsOf(keys: ReadonlySet<string>): Set<string> {
  const ids = new Set<string>();
  for (const key of keys) {
    const [vault, , lineId] = key.split('\n');
    if (vault && lineId) ids.add(`${vault}\n${lineId}`);
  }
  return ids;
}

/**
 * Filters `superseded_by` and backward `supersedes` pointers on an ObsLine using a
 * positive allowlist of verified readable locations and session-scoped denials.
 * Returns `undefined` when access to the line itself is denied.
 */
export function filterSafeObsLine(
  line: ObsLine,
  readableVaults: readonly string[],
  currentState: CurrentStateQuery,
  knownLines: KnownLineMap,
  deniedLineKeys: ReadonlySet<string> = EMPTY_STRING_SET,
): ObsLine | undefined {
  const readableSet = new Set(readableVaults);
  if (!readableSet.has(line.loc.vault)) return undefined;
  if (deniedLineKeys.has(lineLocKey(line.loc))) return undefined;
  if (currentState.status === 'ready' && currentState.evaluation.accessDenied) {
    return undefined;
  }
  const verifiedKeys =
    currentState.status === 'ready' ? currentState.evaluation.verifiedReadableKeys : undefined;
  const deniedIds = vaultLineIdsOf(deniedLineKeys);

  let nextBy = line.superseded_by;
  if (nextBy && nextBy.length > 0) {
    const filteredBy = nextBy.filter((loc) => {
      if (!readableSet.has(loc.vault)) return false;
      const key = lineLocKey(loc);
      if (deniedLineKeys.has(key)) return false;
      if (verifiedKeys !== undefined) return verifiedKeys.has(key);
      // Before verification finishes, allow only successors already confirmed readable in the
      // open note so an external 404/403/503/ambiguous successor is never transiently linked.
      return knownLines.has(key);
    });
    if (filteredBy.length !== nextBy.length) nextBy = filteredBy;
  }

  let nextPointers = line.pointers;
  if (deniedIds.size > 0 && nextPointers.length > 0) {
    const filteredPointers = nextPointers.filter(
      (p) => !(p.type === 'supersedes' && deniedIds.has(`${line.loc.vault}\n${p.line_id}`)),
    );
    if (filteredPointers.length !== nextPointers.length) nextPointers = filteredPointers;
  }

  if (nextBy === line.superseded_by && nextPointers === line.pointers) return line;
  return {
    ...line,
    ...(nextBy !== undefined ? { superseded_by: nextBy } : {}),
    pointers: nextPointers,
  };
}

/**
 * Bundles the per-session/per-revision shared links cache, narrow-viewport settling,
 * current-state verification, and consistent WhyPanel access filtering for `NoteInspector`.
 */
export function useInspectorCurrentState({
  sessionCtx,
  session,
  noteVault,
  notePath,
  noteChecksum,
  noteReady,
  refreshes,
  inspectedLine,
  inspectedRaw,
  inspectedKey,
  panelLine,
  currentKey,
  restedKey,
  hasCurrent,
  wide,
  day,
  asOf,
  knownLines,
  delayMs,
}: {
  sessionCtx: SessionValue;
  session: Session;
  noteVault: string | undefined;
  notePath: string | undefined;
  noteChecksum: string | undefined;
  noteReady: boolean;
  refreshes: number;
  inspectedLine: ObsLine | undefined;
  inspectedRaw: string | undefined;
  inspectedKey: string | undefined;
  panelLine: ObsLine | undefined;
  currentKey: string | undefined;
  restedKey: string | undefined;
  hasCurrent: boolean;
  wide: boolean;
  day: string;
  asOf: string | undefined;
  knownLines: KnownLineMap;
  delayMs: number;
}): {
  sharedSession: SessionValue;
  currentState: CurrentStateQuery;
  safePanelLine: ObsLine | undefined;
  sessionScopeKey: string;
  deniedLineKeys: ReadonlySet<string>;
  blockedKeys: ReadonlySet<string>;
} {
  const narrowReady = useNarrowSettled(inspectedKey, noteReady, !wide, delayMs);
  const callerKey = JSON.stringify([
    session.caller.actor,
    session.caller.chain,
    session.caller.identity_trust,
    session.mode,
  ]);
  const vaultsKey = session.vaults.read.join('\n');
  const sessionScopeKey = JSON.stringify([callerKey, vaultsKey]);
  const revisionKey = JSON.stringify([
    noteVault ?? null,
    notePath ?? null,
    noteChecksum ?? null,
    refreshes,
    callerKey,
    vaultsKey,
  ]);
  const [linksRevision, setLinksRevision] = useState<{ key: string; cache: LinksCache }>(() => ({
    key: revisionKey,
    cache: new Map<string, CachedLinksEntry>(),
  }));
  if (linksRevision.key !== revisionKey) {
    setLinksRevision({ key: revisionKey, cache: new Map<string, CachedLinksEntry>() });
  }
  const linksCache = linksRevision.cache;

  // Establish a fresh verification boundary whenever selection changes (including rapid
  // revisits before `REST_MS` or clearing and re-selecting the same line) so a new visit
  // never reuses a settled OR still-pending links request from an earlier visit.
  const [visit, setVisit] = useState<{ key: string | undefined; id: number }>(() => ({
    key: inspectedKey,
    id: 0,
  }));
  if (visit.key !== inspectedKey) {
    setVisit({ key: inspectedKey, id: visit.id + 1 });
  }
  const visitIdRef = useRef(visit.id);
  useLayoutEffect(() => {
    visitIdRef.current = visit.id;
    for (const [k, entry] of [...linksCache.entries()]) {
      if (entry.visitId !== visit.id) linksCache.delete(k);
    }
  }, [linksCache, visit.id]);

  // Remember lines denied (root OR same-note/external graph 403/404) for the lifetime of
  // this session/note revision so changing or clearing selection never restores them.
  const [deniedState, setDeniedState] = useState<{
    revision: string;
    keys: ReadonlySet<string>;
  }>(() => ({ revision: revisionKey, keys: new Set<string>() }));
  if (deniedState.revision !== revisionKey) {
    setDeniedState({ revision: revisionKey, keys: new Set<string>() });
  }

  const inspectedAlreadyDenied =
    inspectedLine !== undefined && deniedState.keys.has(lineLocKey(inspectedLine.loc));

  const {
    query: currentState,
    deniedKeys: graphDeniedKeys,
    blockedKeys: graphBlockedKeys,
  } = useCurrentStateWithMeta({
    api: sessionCtx.api,
    linksCache,
    line: inspectedLine,
    raw: inspectedRaw,
    day,
    asOf,
    callerKey,
    readableVaults: session.vaults.read,
    knownLines,
    revisionKey,
    visitId: visit.id,
    enabled:
      !inspectedAlreadyDenied && (wide ? !hasCurrent || restedKey === currentKey : narrowReady),
  });

  // Merge any newly discovered denials from either root or graph verification.
  let hasNewDenial = false;
  for (const k of graphDeniedKeys) {
    if (!deniedState.keys.has(k)) {
      hasNewDenial = true;
      break;
    }
  }
  if (
    !hasNewDenial &&
    inspectedLine &&
    currentState.status === 'ready' &&
    currentState.evaluation.accessDenied &&
    !deniedState.keys.has(lineLocKey(inspectedLine.loc))
  ) {
    hasNewDenial = true;
  }
  if (hasNewDenial) {
    const next = new Set(deniedState.keys);
    for (const k of graphDeniedKeys) next.add(k);
    if (inspectedLine && currentState.status === 'ready' && currentState.evaluation.accessDenied) {
      next.add(lineLocKey(inspectedLine.loc));
    }
    setDeniedState({ revision: revisionKey, keys: next });
  }

  const blockedKeys = useMemo<ReadonlySet<string>>(() => {
    if (deniedState.keys.size === 0 && graphBlockedKeys.size === 0) return EMPTY_STRING_SET;
    const union = new Set<string>(deniedState.keys);
    for (const k of graphBlockedKeys) union.add(k);
    return union;
  }, [deniedState.keys, graphBlockedKeys]);

  const accessFilterRef = useRef<{
    readableVaults: readonly string[];
    knownLines: KnownLineMap;
    verifiedKeys: ReadonlySet<string> | undefined;
    deniedKeys: ReadonlySet<string>;
    accessDenied: boolean;
  }>({
    readableVaults: session.vaults.read,
    knownLines,
    verifiedKeys:
      currentState.status === 'ready' ? currentState.evaluation.verifiedReadableKeys : undefined,
    deniedKeys: deniedState.keys,
    accessDenied:
      inspectedAlreadyDenied ||
      (currentState.status === 'ready' && currentState.evaluation.accessDenied),
  });
  useLayoutEffect(() => {
    accessFilterRef.current = {
      readableVaults: session.vaults.read,
      knownLines,
      verifiedKeys:
        currentState.status === 'ready' ? currentState.evaluation.verifiedReadableKeys : undefined,
      deniedKeys: deniedState.keys,
      accessDenied:
        inspectedAlreadyDenied ||
        (currentState.status === 'ready' && currentState.evaluation.accessDenied),
    };
  }, [session.vaults.read, knownLines, currentState, deniedState.keys, inspectedAlreadyDenied]);

  const sharedSession = useMemo<SessionValue>(() => {
    const baseApi = sessionCtx.api;
    const api: ApiClient = {
      ...baseApi,
      call<K extends ToolName>(
        tool: K,
        args: ToolArgs[K],
        options?: { signal?: AbortSignal; session?: string },
      ): Promise<ToolResult[K]> {
        if (tool === 'links') {
          return cachedLinksCall(baseApi, linksCache, args as LinksArgs, {
            ...options,
            visitId: visitIdRef.current,
          }) as Promise<ToolResult[K]>;
        }
        if (tool === 'read') {
          if (accessFilterRef.current.accessDenied) {
            return Promise.reject(new ApiError(404, 'not_found', 'Not found'));
          }
          return baseApi.call('read', args as ReadArgs, options).then((res) => {
            const {
              readableVaults,
              knownLines: known,
              verifiedKeys,
              deniedKeys,
              accessDenied,
            } = accessFilterRef.current;
            if (accessDenied) {
              throw new ApiError(404, 'not_found', 'Not found');
            }
            const readableSet = new Set(readableVaults);
            const deniedIds = vaultLineIdsOf(deniedKeys);
            if (!res.lines || res.lines.length === 0) return res as ToolResult[K];
            const removedLineNums = new Set<number>();
            const sanitizedLines: ObsLine[] = [];
            let changed = false;
            for (const obs of res.lines) {
              const obsKey = lineLocKey(obs.loc);
              if (!readableSet.has(obs.loc.vault) || deniedKeys.has(obsKey)) {
                changed = true;
                if (obs.loc.lines) {
                  for (let n = obs.loc.lines[0]; n <= obs.loc.lines[1]; n += 1) {
                    removedLineNums.add(n);
                  }
                }
                continue;
              }
              let nextBy = obs.superseded_by;
              if (nextBy && nextBy.length > 0) {
                const filteredBy = nextBy.filter((loc) => {
                  if (!readableSet.has(loc.vault)) return false;
                  const locKey = lineLocKey(loc);
                  if (deniedKeys.has(locKey)) return false;
                  return verifiedKeys !== undefined ? verifiedKeys.has(locKey) : known.has(locKey);
                });
                if (filteredBy.length !== nextBy.length) {
                  nextBy = filteredBy;
                  changed = true;
                }
              }
              let nextPointers = obs.pointers;
              if (deniedIds.size > 0 && nextPointers.length > 0) {
                const filteredPointers = nextPointers.filter(
                  (p) =>
                    !(p.type === 'supersedes' && deniedIds.has(`${obs.loc.vault}\n${p.line_id}`)),
                );
                if (filteredPointers.length !== nextPointers.length) {
                  nextPointers = filteredPointers;
                  changed = true;
                }
              }
              if (nextBy !== obs.superseded_by || nextPointers !== obs.pointers) {
                sanitizedLines.push({
                  ...obs,
                  ...(nextBy !== undefined ? { superseded_by: nextBy } : {}),
                  pointers: nextPointers,
                });
              } else {
                sanitizedLines.push(obs);
              }
            }
            if (!changed) return res as ToolResult[K];
            let nextText = res.text;
            if (removedLineNums.size > 0 && typeof nextText === 'string') {
              const offset = res.lines[0]?.loc.lines?.[0] ?? 1;
              const split = nextText.split('\n');
              for (const num of removedLineNums) {
                const idx = num - offset;
                if (idx >= 0 && idx < split.length) split[idx] = '';
              }
              nextText = split.join('\n');
            }
            return { ...res, text: nextText, lines: sanitizedLines } as ToolResult[K];
          });
        }
        return baseApi.call(tool, args, options);
      },
    };
    return { ...sessionCtx, api };
  }, [sessionCtx, linksCache]);

  const safePanelLine = useMemo(
    () =>
      panelLine
        ? filterSafeObsLine(
            panelLine,
            session.vaults.read,
            currentState,
            knownLines,
            deniedState.keys,
          )
        : undefined,
    [panelLine, session.vaults.read, currentState, knownLines, deniedState.keys],
  );

  return {
    sharedSession,
    currentState,
    safePanelLine,
    sessionScopeKey,
    deniedLineKeys: deniedState.keys,
    blockedKeys,
  };
}
