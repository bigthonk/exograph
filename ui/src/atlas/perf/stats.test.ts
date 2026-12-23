// The report's percentiles: nearest rank, so every figure is a sample that was measured.

import { describe, expect, it } from 'vitest';

import { percentile, summarize } from './stats';

describe('percentiles', () => {
  it('takes the sample at the nearest rank', () => {
    const sorted = Array.from({ length: 100 }, (_, i) => i + 1);
    expect(percentile(sorted, 0.5)).toBe(50);
    expect(percentile(sorted, 0.95)).toBe(95);
    expect(percentile(sorted, 1)).toBe(100);
    expect(percentile([7], 0.5)).toBe(7);
    expect(percentile([1, 2], 0.5)).toBe(1);
    expect(Number.isNaN(percentile([], 0.5))).toBe(true);
  });

  it('summarises unsorted samples, and with fewer than 20 the p95 is the slowest', () => {
    expect(summarize([30, 10, 20, 50, 40])).toEqual({ n: 5, p50: 30, p95: 50, min: 10, max: 50 });
    const twenty = Array.from({ length: 20 }, (_, i) => 20 - i);
    expect(summarize(twenty)?.p95).toBe(19);
    expect(summarize([])).toBeNull();
  });

  it('refuses a sample that is not a number', () => {
    expect(() => summarize([1, Number.NaN])).toThrow('not a number');
    expect(() => summarize([Number.POSITIVE_INFINITY])).toThrow('not a number');
  });
});
