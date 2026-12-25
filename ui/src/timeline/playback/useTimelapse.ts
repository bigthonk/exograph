// Whether the timelapse is open. It is no part of the address: it opens over the Atlas,
// writes no history entry and changes nothing under it, so closing it leaves the reader where
// they were. Going anywhere else closes it.

import { useCallback, useState } from 'react';
import { NavigationType, useLocation, useNavigationType } from 'react-router';

export interface TimelapseSwitch {
  open: boolean;
  start: () => void;
  stop: () => void;
}

export function useTimelapse(): TimelapseSwitch {
  const { key } = useLocation();
  const kind = useNavigationType();
  /** The history entry it is open over. */
  const [over, setOver] = useState<string | null>(null);
  if (over !== null && over !== key) {
    // The Atlas corrects an address in place, a refused date for one: the entry is the same.
    // A step to another entry, forward or back, is the reader's.
    setOver(kind === NavigationType.Replace ? key : null);
  }
  const start = useCallback(() => {
    setOver(key);
  }, [key]);
  const stop = useCallback(() => {
    setOver(null);
  }, []);
  return { open: over !== null, start, stop };
}
