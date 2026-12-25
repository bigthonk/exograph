// What a map without a visible note means, from what the Atlas store already knows. A
// failure, a refusal, a filter and a past date each hide notes in their own way, and none
// of them is an empty memory. Pure: no React, no request.

import type { ApiError } from '../../api/client';
import type { Session } from '../../api/generated';
import type { AtlasSnapshot } from '../data';
import { activeFilterCount, onlyVault, passes, type Filters, type Scene } from '../model';

/** A note a call wrote, as the live event names it. */
export interface FirstWrite {
  vault: string;
  note: string;
  /** The first line written, when the event names one. */
  line?: string;
}

/** Where the first memory is: the whole note when its write was seen, else its vault. */
export type FirstMemory = FirstWrite | { vault: string; note?: undefined };

export type Stage =
  /** `indexing`: the server runs, and its index cannot answer yet. */
  | { kind: 'loading'; indexing: boolean }
  /** No vault in reach, or the server refused. Says nothing of what is there. */
  | { kind: 'denied'; error: ApiError | null }
  | { kind: 'disconnected'; error: ApiError }
  /** Any other failure, such as a busy server. */
  | { kind: 'failed'; error: ApiError }
  | { kind: 'filtered'; by: 'filters' | 'date' }
  /** `cut`: the server left part of the map out, so there may be more. */
  | { kind: 'empty'; cut: boolean }
  /** A write was seen, and the map does not have it yet. */
  | { kind: 'first-write'; write: FirstWrite }
  /** Notes are on the map: nothing to say. */
  | { kind: 'shown' };

/** Whether the map has a note, in the overview or in a listing that is ahead of it. */
export function hasNotes({ overview, held }: AtlasSnapshot): boolean {
  return held > 0 || (overview?.vaults.some((vault) => vault.notes > 0) ?? false);
}

/** Whether the filters hide every note the map holds. */
export function hidesEveryNote(
  scene: Pick<Scene, 'notes'>,
  filters: Filters,
  focusedVault: string | null,
): boolean {
  if (scene.notes.size === 0 || activeFilterCount(filters) === 0) return false;
  for (const note of scene.notes.values()) if (passes(filters, note, focusedVault)) return false;
  return true;
}

function failureOf({ error, vaults }: AtlasSnapshot): ApiError | null {
  if (error) return error;
  for (const vault of vaults.values()) if (vault.status === 'error') return vault.error;
  return null;
}

function stageOfFailure(error: ApiError): Stage {
  if (error.code === 'network') return { kind: 'disconnected', error };
  if (error.code === 'not_indexed') return { kind: 'loading', indexing: true };
  // A vault out of reach answers as one that does not exist (contract 7.3).
  if (error.status === 401 || error.status === 403 || error.code === 'not_found') {
    return { kind: 'denied', error };
  }
  return { kind: 'failed', error };
}

export function stageOf({
  readable,
  snapshot,
  filteredOut,
  write,
}: {
  /** The vaults the session reads. */
  readable: readonly string[];
  snapshot: AtlasSnapshot;
  /** The filters hide every note on the map (`hidesEveryNote`), or are on over an empty one. */
  filteredOut: boolean;
  write: FirstWrite | null;
}): Stage {
  if (readable.length === 0) {
    // A server that did not answer has refused nothing.
    const failure = failureOf(snapshot);
    return failure ? stageOfFailure(failure) : { kind: 'denied', error: null };
  }
  // A failure to read again leaves the last good map, and the page's own banner tells of it.
  if (hasNotes(snapshot)) {
    return filteredOut ? { kind: 'filtered', by: 'filters' } : { kind: 'shown' };
  }
  const failure = failureOf(snapshot);
  if (failure) return stageOfFailure(failure);
  const { overview, asOf, pendingAsOf } = snapshot;
  if (!overview || (pendingAsOf !== undefined && pendingAsOf !== asOf)) {
    return { kind: 'loading', indexing: false };
  }
  if (asOf !== null) return { kind: 'filtered', by: 'date' };
  if (write) return { kind: 'first-write', write };
  // With filters on, the way back comes first: an empty map is told of without them.
  if (filteredOut) return { kind: 'filtered', by: 'filters' };
  return { kind: 'empty', cut: overview.cut };
}

/**
 * The vault a write goes to when it names none: the caller's own, which the session lists
 * first (contract 7.3). Null when the caller can write to none.
 */
export function destinationOf(session: Session): string | null {
  return session.vaults.write[0] ?? null;
}

/** How many notes each vault has. A listing can be ahead of the overview, as in `hasNotes`. */
function countsOf({ overview, vaults }: AtlasSnapshot) {
  return (overview?.vaults ?? []).map(({ id, notes }) => ({
    id,
    notes: Math.max(notes, vaults.get(id)?.loaded ?? 0),
  }));
}

/** Where the first memory is once the map has notes; null when that cannot be told. */
export function firstMemoryOf(
  snapshot: AtlasSnapshot,
  write: FirstWrite | null,
): FirstMemory | null {
  const vaults = countsOf(snapshot);
  if (write && vaults.some(({ id, notes }) => id === write.vault && notes > 0)) return write;
  const vault = onlyVault(vaults);
  return vault === null ? null : { vault };
}

/**
 * The one note that the map has, at Now. Undefined while its listing is on the way, and null
 * when there can be another, or the map is not of Now or is about to leave it.
 */
export function onlyNoteOf({
  overview,
  vaults,
  asOf,
  pendingAsOf,
}: AtlasSnapshot): { vault: string; note: string } | null | undefined {
  if (!overview || overview.cut || asOf !== null || typeof pendingAsOf === 'string') return null;
  // A listing can know of more notes than the overview counted, or than it holds.
  const held = overview.vaults
    .map(({ id, notes }) => ({ id, notes, listing: vaults.get(id) }))
    .filter(({ notes, listing }) => notes || listing?.total || listing?.loaded || listing?.cut);
  const [only] = held;
  if (!only || held.length > 1 || only.notes > 1) return null;
  const { id: vault, listing } = only;
  if (listing && (listing.total > 1 || listing.loaded > 1 || listing.partial || listing.cut))
    return null;
  const note = listing?.folders.flatMap(({ notes }) => notes)[0]?.path;
  return note === undefined ? undefined : { vault, note };
}
