// What the atlas paints for one live event (design spec 8.6, the Tool and Atlas table),
// and the places a trace step focuses. Pure: no React, no atlas engine.

import type { LiveEvent, Place } from '../../live/types';
import type { AtlasPulse, FiringPlace } from '../firing';

/** A note (vault and path), a code repository, or a whole vault, as the atlas finds it. */
export function firingPlace(place: Place): FiringPlace | null {
  if (place.vault !== undefined && place.note !== undefined) {
    return { vault: place.vault, note: place.note };
  }
  if (place.repo !== undefined) return { repo: place.repo };
  if (place.vault !== undefined) return { vault: place.vault };
  return null;
}

function key(place: FiringPlace): string {
  return `${place.repo ?? ''}\u0000${place.vault ?? ''}\u0000${place.note ?? ''}`;
}

function distinct(places: Iterable<FiringPlace | null>): FiringPlace[] {
  const seen = new Set<string>();
  const out: FiringPlace[] = [];
  for (const place of places) {
    if (!place) continue;
    const k = key(place);
    if (seen.has(k)) continue;
    seen.add(k);
    out.push(place);
  }
  return out;
}

/** The note a write landed in. */
function written(event: LiveEvent): FiringPlace | null {
  return event.write ? { vault: event.write.vault, note: event.write.note } : null;
}

/**
 * The caller's own vault, where a refusal is marked: `agent:x` reads from `agent/x`.
 * The first identity of the chain is the caller.
 */
function callerPlace(event: LiveEvent): FiringPlace | null {
  const caller = event.chain?.[0];
  if (!caller) return null;
  const at = caller.indexOf(':');
  if (at <= 0 || at === caller.length - 1) return null;
  return { vault: `${caller.slice(0, at)}/${caller.slice(at + 1)}` };
}

/** Every place an event names, for the trace drawer's click-to-focus: subject first. */
export function eventPlaces(event: LiveEvent): FiringPlace[] {
  return distinct([
    written(event),
    event.subject ? firingPlace(event.subject) : null,
    ...(event.touched ?? []).map(firingPlace),
  ]);
}

/** Paints nothing for an event that names no place the atlas could find. */
function pulse(kind: AtlasPulse['kind'], places: FiringPlace[], from?: FiringPlace | null) {
  if (places.length === 0) return null;
  const out: AtlasPulse = { kind, places };
  if (from) out.from = from;
  return out;
}

/**
 * The pulse for one event (spec 8.6): `search` pulses its hits; `read`, `map`, `symbol`
 * and `history` make the note or reef glow; `links` runs from the subject to each target;
 * `note_append` grows the new line in its note, with a trail back to the subject; a
 * refused call marks the caller. Other failures, and events with no place, paint nothing.
 */
export function pulseFor(event: LiveEvent): AtlasPulse | null {
  const subject = event.subject ? firingPlace(event.subject) : null;
  const touched = distinct((event.touched ?? []).map(firingPlace));
  if (!event.ok) {
    if (event.error?.code !== 'refused') return null;
    return pulse('refused', distinct([callerPlace(event) ?? subject]));
  }
  switch (event.tool) {
    case 'search':
      return pulse('hit', touched);
    case 'links':
      return pulse('traverse', touched, subject);
    case 'note_append':
      // Spec 8.6 runs the trails to the evidence nodes of `links kind: ["evidence"]`
      // called as the viewer. Until the atlas asks for those, the trail runs to the
      // subject the write started from.
      return pulse('write', distinct([written(event)]), subject);
    default:
      // read, map, symbol, history, and any tool the table does not name: a glow.
      return pulse('read', touched.length > 0 ? touched : distinct([subject]));
  }
}

/** The history state a trace step opens the atlas with, from another view. */
export const TRACE_STEP_STATE = { traceStep: true } as const;

/** Whether the current history entry was opened by a trace step (`TRACE_STEP_STATE`). */
export function isTraceStepState(state: unknown): boolean {
  return (
    typeof state === 'object' &&
    state !== null &&
    (state as { traceStep?: unknown }).traceStep === true
  );
}
