// Percentiles for the benchmark's report. Nearest rank: the value at position
// ceil(q * n) of the sorted samples, so a percentile is always a value that was
// measured, and with fewer than 20 samples p95 is the largest of them.

export interface Summary {
  /** Samples. */
  n: number;
  p50: number;
  p95: number;
  min: number;
  max: number;
}

/** The `q` quantile (0 < q <= 1) of samples sorted ascending, by nearest rank. */
export function percentile(sorted: readonly number[], q: number): number {
  if (sorted.length === 0) return Number.NaN;
  const rank = Math.min(sorted.length, Math.max(1, Math.ceil(q * sorted.length)));
  return sorted[rank - 1] ?? Number.NaN;
}

/** The summary of some samples; null when there are none. Values that are not finite are refused. */
export function summarize(values: readonly number[]): Summary | null {
  if (values.length === 0) return null;
  for (const value of values) {
    if (!Number.isFinite(value)) throw new Error(`a sample is not a number: ${String(value)}`);
  }
  const sorted = [...values].sort((a, b) => a - b);
  return {
    n: sorted.length,
    p50: percentile(sorted, 0.5),
    p95: percentile(sorted, 0.95),
    min: sorted[0] ?? Number.NaN,
    max: sorted[sorted.length - 1] ?? Number.NaN,
  };
}
