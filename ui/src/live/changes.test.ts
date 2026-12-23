import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  LOOK_READING_MS,
  READING_GAP_MS,
  WRITE_READINGS_MS,
  publishMemoryChange,
  quietFailure,
  subscribeMemoryReadings,
} from './changes';

let visibility: DocumentVisibilityState = 'visible';
let stops: Array<() => void> = [];
/** The clock of each test starts an hour after the one before, past its last reading. */
let clock = Date.UTC(2027, 5, 3);

/** Listens for readings and gives when each came, in ms since the test started. */
function listen(): number[] {
  const started = Date.now();
  const at: number[] = [];
  stops.push(
    subscribeMemoryReadings(() => {
      at.push(Date.now() - started);
    }),
  );
  return at;
}

function show(state: DocumentVisibilityState) {
  visibility = state;
  document.dispatchEvent(new Event('visibilitychange'));
}

beforeEach(() => {
  vi.useFakeTimers();
  clock += 3_600_000;
  vi.setSystemTime(clock);
  visibility = 'visible';
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
});

afterEach(() => {
  for (const stop of stops) stop();
  stops = [];
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('readings after a change of the memory', () => {
  it('reads four times after a write, the last when the wait for the index ends', () => {
    const at = listen();
    publishMemoryChange('write');
    expect(at).toEqual([]);
    vi.advanceTimersByTime(60_000);
    expect(at).toEqual([...WRITE_READINGS_MS]);
    expect(at[at.length - 1]).toBe(15_000);
  });

  it('reads once after a reason to look again', () => {
    const at = listen();
    publishMemoryChange('look');
    vi.advanceTimersByTime(60_000);
    expect(at).toEqual([LOOK_READING_MS]);
  });

  it('starts the readings over at a later write, without the earlier one’s', () => {
    const at = listen();
    publishMemoryChange('write');
    vi.advanceTimersByTime(3000);
    expect(at).toEqual([250, 2000]);
    publishMemoryChange('write');
    vi.advanceTimersByTime(60_000);
    expect(at).toEqual([250, 2000, 3250, 5000, 9000, 18_000]);
  });

  it('never reads twice within a second, however many writes land', () => {
    const at = listen();
    for (let i = 0; i < 40; i += 1) {
      publishMemoryChange('write');
      publishMemoryChange('look');
      vi.advanceTimersByTime(100);
    }
    vi.advanceTimersByTime(60_000);
    expect(at.length).toBeGreaterThan(4);
    for (let i = 1; i < at.length; i += 1) {
      expect((at[i] ?? 0) - (at[i - 1] ?? 0)).toBeGreaterThanOrEqual(READING_GAP_MS);
    }
    // The last write still gets its last reading.
    expect(at[at.length - 1]).toBe(3900 + 15_000);
  });

  it('keeps a write’s readings when a reason to look comes in between', () => {
    const at = listen();
    publishMemoryChange('write');
    vi.advanceTimersByTime(3000);
    publishMemoryChange('look');
    vi.advanceTimersByTime(60_000);
    expect(at).toEqual([250, 2000, 3250, 6000, 15_000]);
  });

  it('looks again when the window gets the focus', () => {
    const at = listen();
    window.dispatchEvent(new Event('focus'));
    vi.advanceTimersByTime(60_000);
    expect(at).toEqual([LOOK_READING_MS]);
  });

  it('reads nothing while the page is hidden, and once when it shows again', () => {
    const at = listen();
    show('hidden');
    publishMemoryChange('write');
    vi.advanceTimersByTime(20_000);
    expect(at).toEqual([]);
    show('visible');
    vi.advanceTimersByTime(60_000);
    expect(at).toEqual([20_000 + LOOK_READING_MS]);
  });

  it('tells every listener, and none that stopped listening', () => {
    const first = listen();
    const second: number[] = [];
    const stop = subscribeMemoryReadings(() => {
      second.push(1);
    });
    publishMemoryChange('look');
    vi.advanceTimersByTime(1000);
    expect(first).toHaveLength(1);
    expect(second).toHaveLength(1);
    stop();
    publishMemoryChange('look');
    vi.advanceTimersByTime(5000);
    expect(first).toHaveLength(2);
    expect(second).toHaveLength(1);
  });

  it('drops the readings due once nothing listens, and hears no focus then', () => {
    const at: number[] = [];
    const stop = subscribeMemoryReadings(() => {
      at.push(1);
    });
    publishMemoryChange('write');
    stop();
    vi.advanceTimersByTime(60_000);
    expect(at).toEqual([]);
    expect(vi.getTimerCount()).toBe(0);
    // A later listener does not inherit them, nor a change published to no one.
    publishMemoryChange('write');
    window.dispatchEvent(new Event('focus'));
    const later = listen();
    vi.advanceTimersByTime(60_000);
    expect(later).toEqual([]);
  });

  it('reads nothing before the time a reading’s failure asked for', () => {
    const at = listen();
    publishMemoryChange('write');
    vi.advanceTimersByTime(300);
    expect(at).toEqual([LOOK_READING_MS]);
    // That reading was refused: Retry-After 60 seconds.
    quietFailure({ retryAfter: 60 });
    vi.advanceTimersByTime(59_000);
    expect(at).toEqual([LOOK_READING_MS]);
    // The readings that were due meanwhile are one reading, when the time is up.
    vi.advanceTimersByTime(60_000);
    expect(at).toEqual([LOOK_READING_MS, 60_300]);
  });

  it('keeps the longer of two such times', () => {
    const at = listen();
    quietFailure({ retryAfter: 30 });
    quietFailure({ retryAfter: 10 });
    publishMemoryChange('look');
    vi.advanceTimersByTime(29_000);
    expect(at).toEqual([]);
    vi.advanceTimersByTime(2000);
    expect(at).toEqual([30_000]);
  });

  it('does not rest for a failure that asks for no time', () => {
    const at = listen();
    quietFailure(new Error('busy'));
    quietFailure({ retryAfter: 0 });
    quietFailure(undefined);
    publishMemoryChange('look');
    vi.advanceTimersByTime(1000);
    expect(at).toEqual([LOOK_READING_MS]);
  });

  // Last: its clock runs past the hour the next test would start at.
  it('rests an hour at most', () => {
    const at = listen();
    quietFailure({ retryAfter: 86_400 });
    publishMemoryChange('look');
    vi.advanceTimersByTime(3_599_000);
    expect(at).toEqual([]);
    vi.advanceTimersByTime(2000);
    expect(at).toEqual([3_600_000]);
  });
});
