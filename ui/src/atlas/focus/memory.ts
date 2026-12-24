// What the atlas remembers while the person is elsewhere, for as long as this session's
// client lives: the overview as it was when a search took its place, so Clear puts it
// back, and the results as they were when a note was opened, so Back does.

import type { ApiClient } from '../../api/client';
import type { Camera } from '../camera';
import type { Filters } from '../model';
import type { FocusAnswer, Wanted } from './reader';

export interface OverviewMemory {
  /** Its address, without the day. */
  search: string;
  filters: Filters;
  /** The vault its folder filter belongs to. */
  vault: string | null;
  expanded: ReadonlySet<string>;
}

export interface FocusMemory {
  /** The search and day it answers. */
  request: string;
  answer: FocusAnswer;
  wanted: Wanted;
}

/** Searches kept for Back, the latest ones. */
const KEPT = 8;

/** Where the map and the list of the results were. */
export interface Place {
  /** Null while the map is fitted. */
  zoom: number | null;
  left: number;
  top: number;
  list: number;
}

/** Where a search opens. */
export const START: Place = { zoom: null, left: 0, top: 0, list: 0 };

export class AtlasMemory {
  overview: OverviewMemory | null = null;
  /** Null until someone or something moved it: the overview is then fitted afresh. */
  camera: Camera | null = null;
  /** By search and day, the latest last. */
  private readonly searches = new Map<string, { focus: FocusMemory; place: Place }>();

  keepOverview(overview: OverviewMemory) {
    this.overview = overview;
  }

  keepCamera(camera: Camera | null) {
    this.camera = camera;
  }

  keepFocus(focus: FocusMemory) {
    const place = this.placeOf(focus.request);
    this.searches.delete(focus.request);
    this.searches.set(focus.request, { focus, place });
    for (const oldest of this.searches.keys()) {
      if (this.searches.size <= KEPT) break;
      this.searches.delete(oldest);
    }
  }

  focusOf(request: string): FocusMemory | null {
    return this.searches.get(request)?.focus ?? null;
  }

  /** Asked anew, and not gone back to: it opens as a search does. */
  forget(request: string) {
    this.searches.delete(request);
  }

  placeOf(request: string): Place {
    return this.searches.get(request)?.place ?? START;
  }

  keepPlace(request: string, place: Partial<Place>) {
    const kept = this.searches.get(request);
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
