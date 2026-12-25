import { useEffect, useState } from 'react';

import { arrivals, isNews, lineKey, type Origin, type Resonance } from './classify';

/** One ring of ink, how long after it the next one starts, and how many there are. */
export const RING = { ms: 900, gap: 150, count: 3 } as const;
/** How long the ink moves, to the end of its last ring. */
export const INK_MS = RING.ms + RING.gap * (RING.count - 1);

export interface Arrival {
  /** Counts the times the ink was set off; 0 before the first. A key that restarts it. */
  id: number;
  /** The origins that set it off last, as long as they reinforce the claim now. */
  origins: readonly Origin[];
  /** Within `INK_MS` of that. */
  playing: boolean;
}

const NONE: Arrival = { id: 0, origins: [], playing: false };

/**
 * When a claim is newly reinforced. The first classification loaded is what later ones are
 * compared with, so opening a view plays nothing. Pass `before` where the view opens
 * because of the news. Origins that come while the ink moves join it and do not restart it.
 */
export function useArrival(resonance: Resonance, before?: Resonance): Arrival {
  const [state, setState] = useState<{
    given: Resonance | undefined;
    base: Resonance | undefined;
    arrival: Arrival;
  }>({ given: undefined, base: before && isNews(before) ? before : undefined, arrival: NONE });

  let { arrival } = state;
  if (state.given !== resonance) {
    let { base } = state;
    // A past day shows no news. What was taken back, or is no longer shared, is forgotten.
    const shown = new Set(
      resonance.reinforced && resonance.asOf === undefined
        ? resonance.origins.map(({ key }) => key)
        : [],
    );
    const origins = arrival.origins.filter(({ key }) => shown.has(key));
    arrival = { ...arrival, origins, playing: arrival.playing && origins.length > 0 };
    if (base && lineKey(base.claim) !== lineKey(resonance.claim)) {
      base = undefined;
      arrival = NONE;
    }
    if (isNews(resonance)) {
      const fresh = base ? arrivals(base, resonance) : [];
      if (fresh.length > 0) {
        arrival = arrival.playing
          ? {
              ...arrival,
              origins: [...arrival.origins, ...fresh],
            }
          : { id: arrival.id + 1, origins: fresh, playing: true };
      }
      base = resonance;
    }
    setState({ given: resonance, base, arrival });
  }

  const { id, playing } = arrival;
  useEffect(() => {
    if (!playing) return;
    const timer = window.setTimeout(() => {
      setState((s) =>
        s.arrival.id === id ? { ...s, arrival: { ...s.arrival, playing: false } } : s,
      );
    }, INK_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [id, playing]);

  return arrival;
}
