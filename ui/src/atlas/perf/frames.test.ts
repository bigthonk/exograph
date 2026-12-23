// Which frame ends a timing (issue 423): the benchmark's numbers rest on these.

import { describe, expect, it } from 'vitest';

import {
  afterSlow,
  drewSince,
  firstWithDiscs,
  paintedFrom,
  ranWithin,
  toNext,
  type FrameRecord,
} from './frames';

function frame(began: number, patch: Partial<FrameRecord> = {}): FrameRecord {
  return {
    began,
    end: began + 2,
    painted: true,
    script: 1,
    discs: 0,
    drawn: 1,
    next: began + 16,
    ...patch,
  };
}
const moved = (began: number, patch: Partial<FrameRecord> = {}) =>
  frame(began, { painted: false, script: null, ...patch });

describe('the frame that ends a timing', () => {
  it('is the first painted one that ended at or after the moment, not a moved copy', () => {
    const frames = [frame(0), moved(16), moved(32), frame(48), frame(64)];
    expect(paintedFrom(frames, 0)?.began).toBe(0);
    // Ended at 2: a moment at 2 is drawn by it, a moment after it is not.
    expect(paintedFrom(frames, 2)?.began).toBe(0);
    expect(paintedFrom(frames, 2.1)?.began).toBe(48);
    // The copies at 16 and 32 drew nothing new.
    expect(paintedFrom(frames, 20)?.began).toBe(48);
    expect(paintedFrom(frames, 67)).toBeNull();
    expect(paintedFrom(frames, null)).toBeNull();
    expect(paintedFrom(frames, undefined)).toBeNull();
    expect(paintedFrom([], 0)).toBeNull();
  });

  it('is the first that painted a disc, for the first notes', () => {
    // Holding notes is not enough: a frame below the discs' zoom paints none.
    const frames = [frame(0), frame(16), frame(32, { discs: 393 }), frame(48, { discs: 2000 })];
    expect(firstWithDiscs(frames)).toMatchObject({ began: 32, discs: 393 });
    expect(firstWithDiscs(frames.slice(0, 2))).toBeNull();
  });

  it('is the first painted one that drew what the input handed over, after its last answer', () => {
    const frames = [
      frame(0, { drawn: 3 }),
      // Drew the new update, but only as a moved copy.
      moved(16, { drawn: 4 }),
      // Painted it, before the last answer arrived.
      frame(32, { drawn: 4 }),
      frame(48, { drawn: 5 }),
    ];
    expect(drewSince(frames, 3, 0)?.began).toBe(32);
    expect(drewSince(frames, 3, 40)?.began).toBe(48);
    // Nothing new was handed over: no frame is the switch's own.
    expect(drewSince(frames, 5, 0)).toBeNull();
  });
});

describe('the frames of a drive', () => {
  it('are those that began in it and whose next frame ran', () => {
    const frames = [frame(0), frame(16), frame(32), frame(48, { next: null }), frame(64)];
    expect(ranWithin(frames, 16, 48).map((f) => f.began)).toEqual([16, 32]);
    expect(ranWithin(frames, 100, 200)).toEqual([]);
  });

  it('cost from their start to the next frame, the drawing included', () => {
    expect(toNext(frame(100, { end: 101.5, next: 150 }))).toBe(50);
  });

  it('says what followed each frame slow enough to be kept', () => {
    const frames = [
      // Quick: the engine keeps no picture.
      frame(0, { script: 2 }),
      // Kept and moved in the next frame.
      frame(16, { script: 9 }),
      moved(32),
      // Kept, then dropped by an update from the page.
      frame(48, { script: 12, drawn: 1 }),
      frame(64, { script: 2, drawn: 2 }),
      // Kept, and painted afresh with no update between (the camera at rest, say).
      frame(80, { script: 10, drawn: 2 }),
      frame(96, { script: 3, drawn: 2 }),
      // The last frame: nothing followed.
      frame(112, { script: 8.1, drawn: 2 }),
    ];
    expect(afterSlow(frames, 8)).toEqual({ slow: 4, reused: 1, afterUpdate: 1, other: 2 });
    // Exactly the threshold is not over it.
    expect(afterSlow([frame(0, { script: 8 }), moved(16)], 8).slow).toBe(0);
    expect(afterSlow([], 8)).toEqual({ slow: 0, reused: 0, afterUpdate: 0, other: 0 });
  });
});
