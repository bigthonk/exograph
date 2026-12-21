// The atlas's one door for other views: live neural firing (design spec 8.6, M4) paints
// through useAtlasFiring, and the trace drawer focuses places through it. The atlas page
// listens while it is mounted; when it is not, calls are dropped, as there is nothing to
// paint. This module is small and has no dependencies, so importing it costs the shell
// nothing.

import { useMemo } from 'react';

/** A place an event touched: a note (vault and path), or a code repository. */
export interface FiringPlace {
  vault?: string;
  note?: string;
  repo?: string;
}

/**
 * What the atlas paints for one event (spec 8.6): `hit` pulses search hits, `read` makes a
 * note or reef glow, `traverse` runs along edges from `from` to each place, `write` grows
 * a line in its note, `evidence` runs a write's trails from its note (`from`) back to
 * each evidence node, and `refused` marks the caller briefly.
 */
export type PulseKind = 'hit' | 'read' | 'traverse' | 'write' | 'evidence' | 'refused';

export interface AtlasPulse {
  kind: PulseKind;
  places: readonly FiringPlace[];
  /** Where a traversal or a write's evidence trails start from. */
  from?: FiringPlace;
}

export type AtlasSignal =
  | { type: 'pulse'; pulse: AtlasPulse }
  | { type: 'focus'; places: readonly FiringPlace[] }
  | { type: 'fit' };

const listeners = new Set<(signal: AtlasSignal) => void>();

/** For the atlas page: hear pulses, focus requests and fit requests. */
export function subscribeAtlas(listener: (signal: AtlasSignal) => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function emit(signal: AtlasSignal) {
  for (const listener of listeners) listener(signal);
}

/** Asks a mounted atlas to fit every readable vault (the palette's "Fit the atlas"). */
export function requestFit() {
  emit({ type: 'fit' });
}

export interface AtlasFiring {
  /** Paints one event on the atlas, if it is open. Places outside the loaded map are skipped. */
  fire: (pulse: AtlasPulse) => void;
  /** Flies the atlas camera to these places and selects the first note among them. */
  focus: (places: readonly FiringPlace[]) => void;
  /** Whether an atlas is mounted to paint on. */
  isListening: () => boolean;
}

/**
 * The hook the live firing overlay uses (spec 8.6). Pulses are capped at 3 a second in
 * any one region of the map, and under reduced motion become a static outline for 2s.
 */
export function useAtlasFiring(): AtlasFiring {
  return useMemo(
    () => ({
      fire: (pulse) => {
        emit({ type: 'pulse', pulse });
      },
      focus: (places) => {
        emit({ type: 'focus', places });
      },
      isListening: () => listeners.size > 0,
    }),
    [],
  );
}
