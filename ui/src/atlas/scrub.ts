// The scrubber's arithmetic: which tick a date sits on.

/** The slider position of a date: the last tick on or before it; Now is past the last tick. */
export function tickIndex(ticks: readonly string[], asOf: string | null): number {
  if (asOf === null) return ticks.length;
  const day = asOf.slice(0, 10);
  let at = 0;
  for (let i = 0; i < ticks.length; i++) {
    if ((ticks[i] ?? '') <= day) at = i;
  }
  return at;
}
