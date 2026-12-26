// Where each search was left, for as long as this session's client lives, so that Back
// puts it there again (design spec 8.2). Kept by history entry and not by what is searched:
// the same search made twice is two. What was found is not kept: it is read again, as some
// of it may have changed or be closed since.

import type { ApiClient } from '../api/client';
import type { Hit } from '../api/generated';
import { isNoteLoc } from './loc';
import { locKey } from './opened';

/** Which hit of a list, so that it can be found in the list read next. */
export interface HitMark {
  index: number;
  /** What it is a hit of, the same before and after its note or file changed. */
  place: string;
  /** Its whole location. */
  exact: string;
  /** Its lines, the same in another commit or version that did not move them. */
  lines: string;
  /** How many hits of the same place come before it. */
  nth: number;
}

export interface Place {
  /** How many pages of results had been read. */
  pages: number;
  /** Null when nothing was found, and only the code reader was open. */
  selected: HitMark | null;
  /** What had the focus: a result, the code reader, or something else. */
  focus: 'result' | 'reader' | null;
  /** The address of the link under the result that had it, if one of those did (GroupNotes). */
  under: string | null;
  /** The code reader was opened from the search field, where Close leads back to. */
  fromField: boolean;
  /** The groups of the grouped view (origins.ts) whose hits are all listed. */
  unfolded: readonly string[];
  /** How far the view was scrolled. */
  scroll: number;
  /** Where the reader, if it had the focus, or else the selected result, if any, began. */
  from: number | null;
}

/** Entries kept, the latest ones: a query as it is typed takes several. */
const ENTRIES = 200;

export class SearchMemory {
  private readonly places = new Map<string, Place>();

  keep(entry: string, place: Place) {
    this.places.delete(entry);
    this.places.set(entry, place);
    for (const oldest of this.places.keys()) {
      if (this.places.size <= ENTRIES) break;
      this.places.delete(oldest);
    }
  }

  placeOf(entry: string): Place | null {
    return this.places.get(entry) ?? null;
  }
}

const memories = new WeakMap<ApiClient, SearchMemory>();

export function memoryOf(api: ApiClient): SearchMemory {
  const known = memories.get(api);
  if (known) return known;
  const made = new SearchMemory();
  memories.set(api, made);
  return made;
}

/**
 * A line by its id, code by its file and symbol or lines, a commit by its id and by whether
 * its message or its diff matched.
 */
function hitPlace(hit: Hit): string {
  const loc = hit.loc;
  if (isNoteLoc(loc)) {
    return JSON.stringify(['note', loc.vault, loc.note, loc.line_id ?? loc.lines ?? null]);
  }
  if ('path' in loc) {
    return JSON.stringify(['code', loc.repo, loc.path, loc.symbol ?? loc.lines ?? null]);
  }
  return JSON.stringify([hit.scope, loc.repo, loc.commit]);
}

/** The whole location, whatever order its parts came in. */
function exactly({ loc }: Hit): string {
  return isNoteLoc(loc)
    ? JSON.stringify([loc.vault, loc.note, loc.checksum, loc.line_id ?? null, loc.lines ?? null])
    : locKey(loc);
}

function linesOf({ loc }: Hit): string {
  return JSON.stringify(('lines' in loc && loc.lines) || null);
}

export function markOf(hits: readonly Hit[], index: number): HitMark | null {
  const hit = hits[index];
  if (!hit) return null;
  const place = hitPlace(hit);
  return {
    index,
    place,
    exact: exactly(hit),
    lines: linesOf(hit),
    nth: hits.slice(0, index).filter((other) => hitPlace(other) === place).length,
  };
}

/**
 * Where the marked hit is in `hits`. Several hits can share a place (two in one symbol):
 * the one whose location is unchanged, or else, in another commit, the one on the same
 * lines, or else the one that comes as far down among the hits of that place. For a hit that
 * is gone, what is now at its index, or the last.
 */
export function findMark(mark: HitMark, hits: readonly Hit[]): number {
  const there = hits.flatMap((hit, at) => (hitPlace(hit) === mark.place ? [{ hit, at }] : []));
  const only = (same: (hit: Hit) => boolean) => {
    const those = there.filter(({ hit }) => same(hit));
    return those.length === 1 ? those[0] : undefined;
  };
  const found =
    only((hit) => exactly(hit) === mark.exact) ??
    only((hit) => linesOf(hit) === mark.lines) ??
    there[Math.min(mark.nth, there.length - 1)];
  return found?.at ?? Math.max(0, Math.min(mark.index, hits.length - 1));
}
