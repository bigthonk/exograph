import { useCallback, useEffect, useRef, useState } from 'react';

import { subscribeMemoryReadings } from './changes';

/** A reading of the view that may be on its way, and how to call it off. */
export interface ReadingOnItsWay {
  is: boolean;
  callOff: () => void;
}

/**
 * Calls `refresh` each time the memory changed, or may have (changes.ts): the view reads
 * what it shows again. While `hold` is true nothing is read, so that a draft the person
 * is working on is not cleared under them, and a reading `onItsWay` when the hold begins
 * is called off. One reading follows when the hold ends, if one was left out or called
 * off. `waiting` says one was, so the view can say that what it shows may be out of
 * date, and `readNow` makes that reading at once, hold or not.
 */
export function useMemoryRefresh(
  refresh: () => void,
  hold = false,
  onItsWay?: ReadingOnItsWay,
): { waiting: boolean; readNow: () => void } {
  const latest = useRef({ refresh, onItsWay });
  useEffect(() => {
    latest.current = { refresh, onItsWay };
  });
  // Each stretch of holding, or of not holding, has a number: a reading left out
  // belongs to the hold it came under, and is forgotten with it.
  const [stretch, setStretch] = useState({ hold, n: 0 });
  const [leftOutIn, setLeftOutIn] = useState<number | null>(null);
  if (stretch.hold !== hold) {
    setStretch({ hold, n: stretch.n + 1 });
    // The reading on its way as a hold begins is called off below, and counts.
    if (hold && onItsWay?.is) setLeftOutIn(stretch.n + 1);
  }
  const now = useRef({ hold, n: stretch.n, leftOut: false });
  useEffect(() => {
    const state = now.current;
    state.hold = hold;
    state.n = stretch.n;
    if (hold) {
      const reading = latest.current.onItsWay;
      if (reading?.is) {
        reading.callOff();
        state.leftOut = true;
      }
      return;
    }
    if (!state.leftOut) return;
    state.leftOut = false;
    latest.current.refresh();
  }, [hold, stretch.n]);
  useEffect(
    () =>
      subscribeMemoryReadings(() => {
        const state = now.current;
        if (!state.hold) {
          latest.current.refresh();
          return;
        }
        state.leftOut = true;
        setLeftOutIn(state.n);
      }),
    [],
  );
  const readNow = useCallback(() => {
    now.current.leftOut = false;
    setLeftOutIn(null);
    latest.current.refresh();
  }, []);
  return { waiting: hold && leftOutIn === stretch.n, readNow };
}
