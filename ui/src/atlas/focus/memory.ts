// What the atlas remembers while the person is elsewhere, for as long as this session's
// client lives: the overview as it was when a search took its place, so Clear puts it
// back, and the results as they were when a note was opened, so Back does.

import type { ApiClient } from '../../api/client';
import type { Camera } from '../camera';
import type { Filters } from '../model';
import type { FocusAnswer, FocusReader, Wanted } from './reader';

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
  reader: FocusReader;
  answer: FocusAnswer;
  wanted: Wanted;
}

/** Where the map and the list of the results were. */
export interface Place {
  /** Null while the map is fitted. */
  zoom: number | null;
  left: number;
  top: number;
  list: number;
}

const START: Place = { zoom: null, left: 0, top: 0, list: 0 };

export class AtlasMemory {
  overview: OverviewMemory | null = null;
  /** Null until someone or something moved it: the overview is then fitted afresh. */
  camera: Camera | null = null;
  focus: FocusMemory | null = null;
  private place: Place = START;

  keepOverview(overview: OverviewMemory) {
    this.overview = overview;
  }

  keepCamera(camera: Camera | null) {
    this.camera = camera;
  }

  keepFocus(focus: FocusMemory) {
    if (this.focus?.request !== focus.request) this.place = START;
    this.focus = focus;
  }

  /** What was kept of `request`, if it is the last one shown. */
  focusOf(request: string): FocusMemory | null {
    return this.focus?.request === request ? this.focus : null;
  }

  placeOf(request: string): Place {
    return this.focusOf(request) ? this.place : START;
  }

  keepPlace(request: string, place: Partial<Place>) {
    if (this.focusOf(request)) this.place = { ...this.place, ...place };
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
