import type { ApiClient } from '../../api/client';
import type { GraphEdge, Session } from '../../api/generated';
import { activity, noteId, structure, type Coverage } from './pages';

const DAY = 86_400_000;

/** A complete reading. Keep locally only after explicit acknowledgment. */
export interface Visit {
  readonly viewer: string;
  readonly vaults: readonly string[];
  readonly at: number;
  readonly notes: readonly string[];
  readonly links: readonly string[];
  readonly seen: readonly (readonly [id: string, stamp: { vault: string; at: number }])[];
}

export interface WindowRequest {
  session: Session;
  /** Stable local memory identifier, never a bearer token. */
  root: string;
  /** Unix milliseconds, fixed across all pages. */
  now: number;
  acknowledged?: Visit | null;
  /** Positive page limits. Raise explicitly when retrying a budget gap. */
  activityPages?: number;
  graphPages?: number;
  signal?: AbortSignal;
}

interface Change {
  id: string;
  at: number;
  vault: string;
  note: string;
}

export interface WriteChange extends Change {
  kind: 'write';
  writeId: string;
  contributor: string;
  chain: string[];
  lineIds: string[];
  /** Whether the path was in the acknowledged graph. Late arrivals always stay unknown. */
  on: 'existing' | 'new' | 'unknown';
}

export type RecapChange =
  WriteChange | (Change & { kind: 'note' }) | (Change & { kind: 'link'; edge: GraphEdge });

export interface RecapWindow {
  since: number;
  until: number;
  changes: RecapChange[];
  /** First seen in the overlap at or before the cutoff. Excluded from interval counts. */
  late: WriteChange[];
  contributors: string[];
  counts: {
    writes: number | null;
    contributors: number | null;
    observations: number | null;
    appended: number | null;
    newNotes: number | null;
    newLinks: number | null;
  };
  coverage: {
    baseline: 'first-visit' | 'scope-changed' | 'acknowledged';
    activity: Coverage;
    graph: Coverage;
    /** No guarantee about indexing delays reaching back beyond this instant. */
    scannedFrom: number;
  };
  candidate: Visit | null;
}

function viewerKey(root: string, session: Session) {
  if (!root || session.cut || session.caller.cut || session.vaults.cut)
    throw new Error('Recap needs a complete viewer scope.');
  return JSON.stringify([root, session.mode, session.caller.actor, session.caller.chain]);
}

function sameVaults(left: readonly string[], right: ReadonlySet<string>) {
  return left.length === right.size && left.every((v) => right.has(v));
}

function order(a: RecapChange, b: RecapChange) {
  if (a.at !== b.at) return a.at - b.at;
  // Graph-only additions have an observation time, never a guessed write time.
  const rank = { write: 0, note: 1, link: 2 };
  return rank[a.kind] - rank[b.kind] || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
}

/** Read the current viewer's (last acknowledgment, now]. No writes or storage effects. */
export async function loadWindow(
  api: Pick<ApiClient, 'get' | 'session'>,
  { session, root, now, acknowledged, signal, activityPages = 20, graphPages = 30 }: WindowRequest,
): Promise<RecapWindow> {
  if (![activityPages, graphPages].every((n) => Number.isSafeInteger(n) && n > 0))
    throw new RangeError('Invalid recap page budget.');
  const viewer = viewerKey(root, session);
  const previous = acknowledged?.viewer === viewer ? acknowledged : null;
  const since = previous?.at ?? now - DAY;
  if (!Number.isSafeInteger(now) || !Number.isSafeInteger(since) || since > now)
    throw new RangeError('Invalid recap interval.');
  // Revisit a day of acknowledged IDs to catch indexing lag and same-second arrivals.
  const scannedFrom = previous ? since - DAY : since;
  const readable = new Set(session.vaults.read);
  const options = signal ? { signal } : {};
  const log = await activity(api, readable, scannedFrom, now, options, activityPages);
  const graph = await structure(api, readable, options, graphPages);
  signal?.throwIfAborted();
  const current = await api.session(options);
  if (viewerKey(root, current) !== viewer || !sameVaults(current.vaults.read, readable))
    throw new Error('Recap viewer changed during the reading.');
  signal?.throwIfAborted();

  // A grant or revocation changes what can be compared, not when the viewer last visited.
  const matching = previous !== null && sameVaults(previous.vaults, readable);
  const baseline = matching ? 'acknowledged' : previous ? 'scope-changed' : 'first-visit';
  const activityCoverage = graph.denied.size ? 'denied' : log.coverage;
  const complete = activityCoverage === 'complete';
  const comparable = matching && graph.coverage === 'complete';
  const known = new Map(previous?.seen);
  const priorVaults = new Set(previous?.vaults);
  const notes = new Set(previous?.notes);
  const links = new Set(previous?.links);
  const changes: RecapChange[] = [];
  const late: WriteChange[] = [];
  // An indexed write may temporarily disappear. Remember its ID until it
  // ages out of the overlap, even if this particular read did not see it.
  const seen = new Map(
    previous?.seen.filter(([, { vault, at }]) => readable.has(vault) && at >= now - DAY),
  );
  const actors = new Set<string>();
  let writes = 0,
    observations = 0,
    appended = 0,
    newNotes = 0,
    newLinks = 0;
  let allLines = true;
  let classified = true;
  for (const [id, row] of log.writes) {
    if (graph.denied.has(row.vault)) continue;
    const at = Date.parse(row.t);
    if (at >= now - DAY) seen.set(id, { vault: row.vault, at });
    if (at <= since && (!priorVaults.has(row.vault) || known.has(id))) continue;
    const path = noteId(row.vault, row.note);
    const write: WriteChange = {
      kind: 'write',
      id,
      at,
      vault: row.vault,
      note: row.note,
      contributor: row.author.actor,
      chain: row.author.chain,
      writeId: row.write_id,
      lineIds: row.lines.map((line) => line.line_id),
      on: 'unknown',
    };
    if (at <= since) {
      late.push(write);
      continue;
    }
    if (comparable && graph.notes.has(path)) write.on = notes.has(path) ? 'existing' : 'new';
    else classified = false;
    writes++;
    actors.add(write.contributor);
    observations += write.lineIds.length;
    if (!write.lineIds.length) allLines = false;
    if (write.on === 'existing') appended += write.lineIds.length;
    changes.push(write);
  }

  if (comparable) {
    for (const [id, location] of graph.notes) {
      if (notes.has(id)) continue;
      changes.push({ kind: 'note', id, at: now, ...location });
      newNotes++;
    }
    for (const [id, edge] of graph.links) {
      if (links.has(id)) continue;
      changes.push({ kind: 'link', id, at: now, ...edge.from, edge });
      newLinks++;
    }
  }
  return {
    since,
    until: now,
    changes: changes.sort(order),
    late: late.sort(order),
    contributors: [...actors].sort(),
    counts: {
      writes: complete ? writes : null,
      contributors: complete ? actors.size : null,
      observations: complete && allLines ? observations : null,
      appended: complete && allLines && comparable && classified ? appended : null,
      newNotes: comparable ? newNotes : null,
      newLinks: comparable ? newLinks : null,
    },
    coverage: { baseline, activity: activityCoverage, graph: graph.coverage, scannedFrom },
    candidate:
      complete && graph.coverage === 'complete'
        ? {
            viewer,
            vaults: [...readable],
            at: now,
            notes: [...graph.notes.keys()],
            links: [...graph.links.keys()],
            seen: [...seen],
          }
        : null,
  };
}
