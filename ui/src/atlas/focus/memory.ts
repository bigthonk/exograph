// What the atlas remembers while the person is elsewhere, for as long as this session's
// client lives: each overview as it was left, so Clear and Back put back the one a search
// began from, and how far a search was opened and where its map was, so Back does too.
// What a search found is not kept: it is read again, as some of it may be closed since.
// Both are kept by history entry and not by what they show: the same search made twice is
// two searches.

import type { ApiClient } from '../../api/client';
import type { Camera } from '../camera';
import type { Filters } from '../model';
import type { Taken, Wanted } from './reader';

export interface OverviewMemory {
  /** Its address, without the day. */
  search: string;
  filters: Filters;
  /** The vault its folder filter belongs to. */
  vault: string | null;
  expanded: ReadonlySet<string>;
}

export interface FocusMemory {
  wanted: Wanted;
  /** What was shown beside the matches, to be shown again if it still may. */
  taken: Taken;
}

/** Searches and overviews kept, the latest ones. */
const SEARCHES = 8;
const OVERVIEWS = 50;

/** Where the map and the list of the results were, and Find code when there were none. */
export interface Place {
  /** Null while the map is fitted. */
  zoom: number | null;
  left: number;
  top: number;
  list: number;
  /** What was last looked for in Find code beside them; null for the search's own words. */
  code: string | null;
}

/** Where a search opens. */
const START: Place = { zoom: null, left: 0, top: 0, list: 0, code: null };

/**
 * The search a history entry belongs to: the entry that began it, which every entry made
 * by choosing something in its results carries on.
 */
export function runOf(location: { key: string; state: unknown }): string {
  return textIn(location.state, 'run') ?? location.key;
}

/** The entry of the overview that a search began from, and that Clear goes back to. */
export function overviewIn(state: unknown): string | null {
  return textIn(state, 'overview');
}

function textIn(state: unknown, what: string): string | null {
  const value = (state as Record<string, unknown> | null)?.[what];
  return typeof value === 'string' ? value : null;
}

/** Puts `value` last, and lets the oldest go. */
function keepLatest<T>(map: Map<string, T>, key: string, value: T, most: number) {
  map.delete(key);
  map.set(key, value);
  for (const oldest of map.keys()) {
    if (map.size <= most) break;
    map.delete(oldest);
  }
}

export class AtlasMemory {
  private readonly overviews = new Map<string, OverviewMemory & { camera: Camera | null }>();
  /** Of the overview on screen; null until something moved it: it is then fitted. */
  private camera: Camera | null = null;
  private entry: string | null = null;
  private readonly searches = new Map<string, { focus: FocusMemory; place: Place }>();

  /** An overview comes on screen, at `camera`. */
  openOverview(camera: Camera | null) {
    this.camera = camera;
    this.entry = null;
  }

  keepOverview(entry: string, overview: OverviewMemory) {
    this.entry = entry;
    keepLatest(this.overviews, entry, { ...overview, camera: this.camera }, OVERVIEWS);
  }

  keepCamera(camera: Camera) {
    this.camera = camera;
    const kept = this.entry === null ? undefined : this.overviews.get(this.entry);
    if (kept) kept.camera = camera;
  }

  overviewOf(entry: string | null): (OverviewMemory & { camera: Camera | null }) | null {
    return (entry === null ? undefined : this.overviews.get(entry)) ?? null;
  }

  keepFocus(run: string, focus: FocusMemory) {
    keepLatest(this.searches, run, { focus, place: this.placeOf(run) }, SEARCHES);
  }

  focusOf(run: string): FocusMemory | null {
    return this.searches.get(run)?.focus ?? null;
  }

  placeOf(run: string): Place {
    return this.searches.get(run)?.place ?? START;
  }

  keepPlace(run: string, place: Partial<Place>) {
    const kept = this.searches.get(run);
    if (kept) kept.place = { ...kept.place, ...place };
  }
}

const memories = new WeakMap<object, AtlasMemory>();

export function memoryOf(api: ApiClient): AtlasMemory {
  const known = memories.get(api);
  if (known) return known;
  const made = new AtlasMemory();
  memories.set(api, made);
  return made;
}
