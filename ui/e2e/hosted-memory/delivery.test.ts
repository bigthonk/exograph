import { describe, expect, it } from 'vitest';

import { type Sighting, timing, verdict } from './delivery.ts';

const all: Sighting = { answered: 1000, indexed: 1040, shown: 1300, animated: 1020 };

describe('verdict', () => {
  it('is that the write arrived only when its data and its animation were seen', () => {
    expect(verdict(all)).toBe('arrived');
  });

  it('tells a missing animation from missing data', () => {
    expect(verdict({ ...all, animated: null })).toBe('animation missing');
    expect(verdict({ ...all, shown: null })).toBe('data missing');
  });

  it('never takes an animation for data', () => {
    expect(verdict({ ...all, shown: null, animated: 1020 })).toBe('data missing');
    expect(verdict({ ...all, indexed: null, shown: null, animated: 1020 })).toBe('not indexed');
  });

  it('names the earliest loss when everything is missing', () => {
    expect(verdict({ answered: 1000, indexed: null, shown: null, animated: null })).toBe(
      'not indexed',
    );
  });
});

describe('timing', () => {
  it('measures the index and the view apart', () => {
    expect(timing(all)).toEqual({ appendToIndex: 40, indexToView: 260 });
  });

  it('keeps a view that was read between two askings of the index below zero', () => {
    expect(timing({ ...all, shown: 1030 }).indexToView).toBe(-10);
  });

  it('gives no number for a write that did not arrive', () => {
    expect(() => timing({ ...all, shown: null })).toThrow('data missing');
    expect(() => timing({ ...all, indexed: null })).toThrow('not indexed');
  });
});
