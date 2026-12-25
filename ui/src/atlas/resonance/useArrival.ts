import { useEffect, useState } from 'react';

import { arrivals, isNews, lineKey, type Origin, type Resonance } from './classify';

/** One ring of ink, how long after it the next one starts, and how many there are. */
export const RING = { ms: 900, gap: 150, count: 3 } as const;
/** How long the ink moves, to the end of its last ring. */
export const INK_MS = RING.ms + RING.gap * (RING.count - 1);

export interface Arrival {
  /** Counts the times the ink was set off; 0 before the first. A key that restarts it. */
  id: number;
  /** The origins that set it off last, as the classification shown now has them. */
  origins: readonly Origin[];
  /** Within `INK_MS` of that. */
  playing: boolean;
}

/** What came last, by the ids of its origins: what they are called is asked of the present. */
interface Came {
  id: number;
  ids: ReadonlySet<string>;
  playing: boolean;
}

const NONE: Came = { id: 0, ids: new Set(), playing: false };

/** What came and still reinforces the claim. A past day has no news. */
function present({ ids }: Came, { reinforced, asOf, origins }: Resonance): readonly Origin[] {
  return reinforced && asOf === undefined
    ? origins.filter((origin) => origin.ids.some((id) => ids.has(id)))
    : [];
}

/**
 * When a claim is newly reinforced. The first classification loaded is what later ones are
 * compared with, so opening a view plays nothing. Pass `before` where the view opens
 * because of the news. Origins that come while the ink moves join it and do not restart it.
 */
export function useArrival(resonance: Resonance, before?: Resonance): Arrival {
  const [state, setState] = useState<{
    given: Resonance | undefined;
    base: Resonance | undefined;
    came: Came;
  }>({ given: undefined, base: before && isNews(before) ? before : undefined, came: NONE });

  let { came } = state;
  if (state.given !== resonance) {
    let { base } = state;
    if (base && lineKey(base.claim) !== lineKey(resonance.claim)) base = undefined;
    // What was taken back, or is no longer shared, is forgotten.
    if (!base || present(came, resonance).length === 0) came = { ...NONE, id: came.id };
    if (isNews(resonance)) {
      const fresh = base ? arrivals(base, resonance).flatMap(({ ids }) => ids) : [];
      if (fresh.length > 0) {
        came = came.playing
          ? { ...came, ids: new Set([...came.ids, ...fresh]) }
          : { id: came.id + 1, ids: new Set(fresh), playing: true };
      }
      base = resonance;
    }
    setState({ given: resonance, base, came });
  }

  const { id, playing } = came;
  useEffect(() => {
    if (!playing) return;
    const timer = window.setTimeout(() => {
      setState((s) => (s.came.id === id ? { ...s, came: { ...s.came, playing: false } } : s));
    }, INK_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [id, playing]);

  return { id, playing, origins: present(came, resonance) };
}
