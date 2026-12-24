import { expect, it, vi } from 'vitest';

import { startWalk } from './atlas-walk.ts';

it('counts a delayed input even when its frame and a later key are delivered first', () => {
  const page = Object.assign(new EventTarget(), { __exographAtlasPerf: { frames: [], crisp: [] } });
  const entries = [
    { startTime: 5, duration: 200 }, // already under way at setup
    { startTime: 15, duration: 60 }, // entirely before input
    { startTime: 100, duration: 85 }, // delays the pointer, reported before dispatch
    { startTime: 190, duration: 70 }, // a slow key handler
  ];
  const pending: typeof entries = [];
  const now = vi.spyOn(performance, 'now').mockReturnValue(10);
  vi.stubGlobal('window', page);
  vi.stubGlobal(
    'PerformanceObserver',
    class {
      static supportedEntryTypes = ['long-animation-frame'];
      takeRecords() {
        return pending.splice(0);
      }
      readonly observe: () => void;
      constructor(report: (list: { getEntries: () => typeof entries }) => void) {
        this.observe = () => {
          report({ getEntries: () => entries });
        };
      }
    },
  );
  try {
    const read = startWalk();
    now.mockReturnValue(300);
    page.dispatchEvent(Object.defineProperty(new Event('keydown'), 'timeStamp', { value: 190 }));
    expect(read().long).toEqual([70]);
    page.dispatchEvent(
      Object.defineProperty(new Event('pointermove'), 'timeStamp', { value: 120 }),
    );
    expect(read().long).toEqual([85, 70]);
    page.dispatchEvent(Object.defineProperty(new Event('keydown'), 'timeStamp', { value: 300 }));
    expect(read().long).toEqual([85, 70]);
    pending.push({ startTime: 300, duration: 60 });
    expect(read().long).toEqual([85, 70, 60]);
  } finally {
    vi.unstubAllGlobals();
    now.mockRestore();
  }
});
