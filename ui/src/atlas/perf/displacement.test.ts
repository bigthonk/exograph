// How far notes moved between two layouts.

import { describe, expect, it } from 'vitest';

import { displacement, type Place } from './displacement';

const at = (x: number, y: number, r = 4): Place => ({ x, y, r });

describe('displacement', () => {
  it('counts the notes that moved, and how far', () => {
    const before = new Map([
      ['a', at(0, 0)],
      ['b', at(10, 0)],
      ['c', at(20, 0)],
      ['gone', at(30, 0)],
    ]);
    const after = new Map([
      ['a', at(0, 0)],
      ['b', at(13, 4)],
      ['c', at(20, 2)],
      ['new', at(40, 0)],
    ]);
    expect(displacement(before, after)).toEqual({
      compared: 3,
      moved: 2,
      movedOffPlace: 1,
      median: 2,
      p95: 5,
      max: 5,
      added: 1,
      removed: 1,
    });
  });

  it('does not count a move within the tolerance', () => {
    const before = new Map([['a', at(0, 0)]]);
    expect(displacement(before, new Map([['a', at(0.3, 0)]])).moved).toBe(0);
    expect(displacement(before, new Map([['a', at(0.3, 0)]]), 0.1).moved).toBe(1);
  });

  it('answers for nothing in common', () => {
    expect(displacement(new Map(), new Map([['a', at(1, 1)]]))).toMatchObject({
      compared: 0,
      moved: 0,
      median: 0,
      p95: 0,
      max: 0,
      added: 1,
    });
  });
});
