// What the trails take in and what they draw (issue #676). Pure types and small keys.

import type { AtlasPulse, FiringPlace } from '../firing';

/** Where a step came from: a call as it finished, or the trace drawer's Replay of one. */
export type TrailSource = 'live' | 'replay';

/** One recorded call, or the evidence of a write, as the trails show it. */
export interface TrailStep {
  /** Its own on this page: a step replayed twice is two steps. */
  id: string;
  source: TrailSource;
  /** When it reached the page, in the clock's milliseconds. */
  at: number;
  /** The tool called. Evidence carries the write's. */
  tool: string;
  /** Who called, as the trace drawer names them. */
  actor: string;
  /** When the call finished (RFC 3339). */
  time: string;
  /** What it shows, cut to what the viewer may read by the server. */
  pulse: AtlasPulse;
  /** New lines, for a write. */
  lines?: number;
}

/**
 * Where a place is on the map now, in CSS pixels of the overlay's box. `missing`: the
 * viewer may read it, and the map does not show it (not loaded, filtered out, another
 * day). `refused`: the viewer may not read it now, so it is neither named nor placed.
 */
export type Projection =
  { state: 'shown'; x: number; y: number; r: number } | { state: 'missing' } | { state: 'refused' };

export type Project = (place: FiringPlace) => Projection;

/** Whether the map holds a link between two places, in either direction. */
export type Linked = (a: FiringPlace, b: FiringPlace) => boolean;

/** The time, and a call on the next frame. Tests hand over one they move by hand. */
export interface TrailClock {
  now: () => number;
  /** Runs `run` once, on the next frame, unless the returned call comes first. */
  onFrame: (run: () => void) => () => void;
}

export const browserClock: TrailClock = {
  now: () => performance.now(),
  onFrame: (run) => {
    const frame = requestAnimationFrame(run);
    return () => {
      cancelAnimationFrame(frame);
    };
  },
};

export function placeKey(place: FiringPlace): string {
  return `${place.repo ?? ''}\u0000${place.vault ?? ''}\u0000${place.note ?? ''}`;
}

/** The part of the map a place is in, as the atlas engine counts its pulses. */
export function regionOf(place: FiringPlace): string {
  return place.repo !== undefined ? `repo:${place.repo}` : `vault:${place.vault ?? ''}`;
}
