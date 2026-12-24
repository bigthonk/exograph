import { describe, expect, it } from 'vitest';

import type { Lines, SymbolInfo } from '../api/generated';
import { IN_SIGHT, linesAround, MOST_LINES } from './around';

function at(name: string, lines: Lines): SymbolInfo {
  const loc = { repo: 'r', path: 'a.rs', commit: 'c'.repeat(40), lines, symbol: name };
  return { loc, kind: 'fn', name };
}

describe('linesAround', () => {
  it('is all of the innermost definition the match is in', () => {
    const outline = [
      at('pricing', [1, 90]),
      at('Discount', [10, 30]),
      at('Discount.apply', [14, 18]),
      at('Discount.other', [20, 22]),
    ];
    for (const line of [14, 16, 18]) {
      expect(linesAround([line, line], outline)).toEqual({
        lines: [14, 18],
        definition: { name: 'Discount.apply', lines: [14, 18] },
      });
    }
    expect(linesAround([19, 19], outline).definition?.name).toBe('Discount');
  });

  it('tells apart two definitions of one name by their lines', () => {
    const outline = [at('new', [3, 5]), at('new', [9, 12])];
    expect(linesAround([10, 10], outline).lines).toEqual([9, 12]);
  });

  it('is what a field or a constant on one line stands in, or the lines near it', () => {
    const field = at('Discount.percent', [5, 5]);
    expect(linesAround([5, 5], [at('Discount', [4, 6]), field]).lines).toEqual([4, 6]);
    expect(linesAround([25, 25], [at('LIMIT', [25, 25])])).toEqual({
      lines: [15, 35],
      definition: null,
    });
  });

  it('is the lines near a match outside every definition, from the first line on', () => {
    expect(linesAround([3, 3], [at('later', [8, 9])])).toEqual({
      lines: [1, 13],
      definition: null,
    });
  });

  it('is a definition of the most lines whole, and a part of one with a line more', () => {
    expect(linesAround([24, 24], [at('f', [1, MOST_LINES])]).lines).toEqual([1, MOST_LINES]);
    expect(linesAround([24, 24], [at('f', [1, MOST_LINES + 1])]).lines).toEqual([1, MOST_LINES]);
  });

  it('starts near a match far down a definition, short or long, and never leaves it', () => {
    expect(linesAround([25, 25], [at('f', [1, MOST_LINES])]).lines).toEqual([15, MOST_LINES]);
    const long = at('long', [100, 300]);
    expect(linesAround([123, 123], [long]).lines).toEqual([100, 135]);
    expect(linesAround([124, 124], [long]).lines).toEqual([114, 149]);
    expect(linesAround([300, 300], [long]).lines).toEqual([290, 300]);
    for (let line = 100; line <= 300; line += 1) {
      const [first, last] = linesAround([line, line], [long]).lines;
      expect(first).toBeGreaterThanOrEqual(100);
      expect(last).toBeLessThanOrEqual(300);
      expect(last - first).toBeLessThan(MOST_LINES);
      expect(line - first).toBeLessThan(IN_SIGHT);
      expect(line).toBeGreaterThanOrEqual(first);
      expect(line).toBeLessThanOrEqual(last);
    }
  });
});
