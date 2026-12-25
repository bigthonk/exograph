// The steps the overlay and its text show, from the frame's one live stream
// (live/bus.ts). It takes the place of useLiveFiring where the overlay is mounted: with
// both, every call would be painted twice, past the limit of pulses in a region.
//
// The one call it can make is the evidence lookup useLiveFiring makes (live/evidence.ts):
// `links` for the new lines of a live write, as the viewer, kept for its replay.
// The stream publishes no such lookup, live or replayed (live/useLiveTrace.ts), so none is
// a step here.

import { useCallback, useEffect, useRef, useState } from 'react';

import type { ApiClient } from '../../api/client';
import { readToken } from '../../api/token';
import { subscribeLiveEvents } from '../../live/bus';
import { evidenceFor } from '../live/evidence';
import { trailPulse, trailStep } from './step';
import { browserClock, type TrailClock, type TrailSource, type TrailStep } from './types';

/** The newest steps kept, for the text; the marks of a step are gone after seconds. */
export const MAX_STEPS = 24;

export interface Trails {
  /** Oldest first. */
  steps: readonly TrailStep[];
  /**
   * Takes the steps of one source away, or all of them, and stops the evidence lookups
   * still on their way for them. Steps of the other source stay.
   */
  clear: (source?: TrailSource) => void;
}

const NONE: readonly TrailStep[] = [];

export function useTrails(
  on: boolean,
  api: Pick<ApiClient, 'call'> | null = null,
  clock: TrailClock = browserClock,
): Trails {
  const [steps, setSteps] = useState<readonly TrailStep[]>(NONE);
  const count = useRef(0);
  /** What `clear` stops: the lookups for the writes of each source. */
  const lookups = useRef(new Map<TrailSource, AbortController>());

  const clear = useCallback((source?: TrailSource) => {
    for (const each of source ? [source] : (['live', 'replay'] as const)) {
      lookups.current.get(each)?.abort();
      lookups.current.delete(each);
    }
    setSteps((now) => (source ? now.filter((step) => step.source !== source) : NONE));
  }, []);

  useEffect(() => {
    if (!on) return;
    // The token names the viewer: no viewer is shown the steps of another.
    let viewer = readToken() ?? '';
    const sameViewer = () => {
      const now = readToken() ?? '';
      if (now === viewer) return true;
      viewer = now;
      clear();
      return false;
    };
    const add = (step: (id: string) => TrailStep) => {
      count.current += 1;
      const next = step(String(count.current));
      setSteps((now) => [...now, next].slice(-MAX_STEPS));
    };
    const stop = subscribeLiveEvents((event, { replayed }) => {
      const source: TrailSource = replayed ? 'replay' : 'live';
      sameViewer();
      const pulse = trailPulse(event);
      if (pulse) add((id) => trailStep(id, source, clock.now(), event, pulse));
      if (!event.write) return;
      const lookup = lookups.current.get(source) ?? new AbortController();
      lookups.current.set(source, lookup);
      const { signal } = lookup;
      void evidenceFor(event, api, { replayed, signal, viewer }).then((evidence) => {
        if (!evidence || signal.aborted || !sameViewer()) return;
        add((id) => trailStep(id, source, clock.now(), event, evidence));
      });
    });
    return () => {
      stop();
      clear();
    };
  }, [on, api, clock, clear]);

  return { steps, clear };
}
