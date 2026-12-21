// `as_of` on the Inspector (design spec 2, 8.1, 9): a day or an RFC 3339 time. Anything
// else is refused, and the last good date (or Now) stays shown.

import { useState } from 'react';

import { isAsOf } from './ticks';

export interface AsOf {
  /** The date shown: the address's when it is good, else the last good one, else Now. */
  asOf: string | undefined;
  /** The address's value when it is not a date. */
  bad: string | undefined;
}

export function useAsOf(param: string | undefined): AsOf {
  const ok = param === undefined || isAsOf(param);
  const [lastGood, setLastGood] = useState(ok ? param : undefined);
  if (ok && param !== lastGood) setLastGood(param);
  return { asOf: ok ? param : lastGood, bad: ok ? undefined : param };
}
