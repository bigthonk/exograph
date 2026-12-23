import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { publishMemoryChange, subscribeMemoryReadings } from './changes';

/** What a view that holds its readings tells of them. */
export interface ViewReading {
  /** A reading of the view is on its way. */
  onItsWay: boolean;
  /** Calls it off: its answer is not put in place. */
  callOff: () => void;
  /** How many readings of the view have landed, for `waiting`. */
  landed?: number;
}

/**
 * Calls `refresh` each time the memory changed, or may have (changes.ts): the view reads
 * what it shows again. While `hold` is true nothing is read, so that a draft the person
 * is working on is not cleared under them, and the view's reading on its way when the
 * hold begins is called off. One reading follows when the hold ends, if one was left
 * out or called off. `waiting` says one was and none has landed since, so the view can
 * say that what it shows may be out of date; `readNow` makes that reading at once, hold
 * or not, as the person asks.
 */
export function useMemoryRefresh(
  refresh: () => void,
  hold = false,
  reading?: ViewReading,
): { waiting: boolean; readNow: () => void } {
  const landed = reading?.landed ?? 0;
  const latest = useRef({ refresh, reading, landed });
  // Before the hold's effect below, so that it sees the view as this commit has it.
  useLayoutEffect(() => {
    latest.current = { refresh, reading, landed };
  });
  // Each stretch of holding, or of not holding, has a number: a reading left out
  // belongs to the hold it came under, and is forgotten with it.
  const [stretch, setStretch] = useState({ hold, n: 0 });
  // The hold a reading was left out under, and how many had landed by then.
  const [leftOut, setLeftOut] = useState<{ n: number; landed: number } | null>(null);
  if (stretch.hold !== hold) {
    setStretch({ hold, n: stretch.n + 1 });
    // The reading on its way as a hold begins is called off below, and counts.
    if (hold && reading?.onItsWay) setLeftOut({ n: stretch.n + 1, landed });
  }
  const now = useRef<{ hold: boolean; n: number; leftOut: number | null }>({
    hold,
    n: stretch.n,
    leftOut: null,
  });
  // With the commit, not after it: no reading lands or starts between the two.
  useLayoutEffect(() => {
    const state = now.current;
    state.hold = hold;
    state.n = stretch.n;
    const view = latest.current;
    if (hold) {
      if (view.reading?.onItsWay) {
        view.reading.callOff();
        state.leftOut = view.landed;
      }
      return;
    }
    const since = state.leftOut;
    state.leftOut = null;
    // The reading that was left out, unless one has landed since. It goes through the
    // schedule like any other: not within a second of the last, not while the server
    // asked for time, not while the page is hidden.
    if (since !== null && since === view.landed) publishMemoryChange('look');
  }, [hold, stretch.n]);
  useEffect(
    () =>
      subscribeMemoryReadings(() => {
        const state = now.current;
        if (!state.hold) {
          latest.current.refresh();
          return;
        }
        state.leftOut = latest.current.landed;
        setLeftOut({ n: state.n, landed: latest.current.landed });
      }),
    [],
  );
  const readNow = useCallback(() => {
    latest.current.refresh();
  }, []);
  return {
    waiting: hold && leftOut !== null && leftOut.n === stretch.n && leftOut.landed === landed,
    readNow,
  };
}
