import { act, renderHook } from '@testing-library/react';
import { useLayoutEffect } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import { LOOK_READING_MS, publishMemoryChange, quietFailure } from './changes';
import { useMemoryRefresh, type ViewReading } from './useMemoryRefresh';

/** Each test starts two hours after the one before: past any reading or rest it left. */
let clock = Date.parse('2026-12-20T00:00:00Z');

beforeEach(() => {
  clock += 7_200_000;
  vi.useFakeTimers();
  vi.setSystemTime(clock);
});

afterEach(() => {
  vi.useRealTimers();
});

interface Props {
  hold: boolean;
  reading?: ViewReading;
}

function view(first: Props) {
  const refresh = vi.fn();
  const hook = renderHook(({ hold, reading }: Props) => useMemoryRefresh(refresh, hold, reading), {
    initialProps: first,
  });
  return { refresh, ...hook };
}

function pass(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

describe('a view that reads again when the memory changed', () => {
  it('reads at each reading, and nothing under a hold', () => {
    const { refresh, result, rerender } = view({ hold: false });
    publishMemoryChange('look');
    pass(LOOK_READING_MS);
    expect(refresh).toHaveBeenCalledTimes(1);
    rerender({ hold: true });
    pass(5000);
    publishMemoryChange('look');
    pass(LOOK_READING_MS);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(result.current.waiting).toBe(true);
  });

  it('reads once when the hold ends, if a reading was left out', () => {
    const { refresh, result, rerender } = view({ hold: true });
    publishMemoryChange('look');
    pass(LOOK_READING_MS);
    pass(5000);
    rerender({ hold: false });
    expect(result.current.waiting).toBe(false);
    pass(LOOK_READING_MS);
    expect(refresh).toHaveBeenCalledTimes(1);
    pass(60_000);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('reads nothing when a hold ends that left no reading out', () => {
    const { refresh, rerender } = view({ hold: true });
    pass(5000);
    rerender({ hold: false });
    pass(60_000);
    expect(refresh).not.toHaveBeenCalled();
  });

  it('keeps the reading after a hold to the time the server asked for', () => {
    const { refresh, rerender } = view({ hold: true });
    publishMemoryChange('look');
    pass(LOOK_READING_MS);
    // Another reading of the page was refused meanwhile, for a minute.
    quietFailure(new ApiError(429, 'refused', 'Later.', undefined, undefined, 60));
    pass(2000);
    rerender({ hold: false });
    pass(50_000);
    expect(refresh).not.toHaveBeenCalled();
    pass(10_000);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('keeps the reading after a hold a second from the one before', () => {
    const other = view({ hold: false });
    const { refresh, rerender } = view({ hold: true });
    publishMemoryChange('look');
    pass(LOOK_READING_MS);
    expect(other.refresh).toHaveBeenCalledTimes(1);
    rerender({ hold: false });
    pass(LOOK_READING_MS);
    expect(refresh).not.toHaveBeenCalled();
    pass(1000);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('calls off the reading on its way as a hold begins, and reads when it ends', () => {
    const callOff = vi.fn();
    const { refresh, result, rerender } = view({
      hold: false,
      reading: { onItsWay: true, callOff, landed: 0 },
    });
    rerender({ hold: true, reading: { onItsWay: true, callOff, landed: 0 } });
    expect(callOff).toHaveBeenCalledTimes(1);
    expect(result.current.waiting).toBe(true);
    rerender({ hold: true, reading: { onItsWay: false, callOff, landed: 0 } });
    expect(callOff).toHaveBeenCalledTimes(1);
    expect(result.current.waiting).toBe(true);
    rerender({ hold: false, reading: { onItsWay: false, callOff, landed: 0 } });
    pass(LOOK_READING_MS);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('calls it off with the commit, before anything else can land under the hold', () => {
    const callOff = vi.fn();
    const refresh = vi.fn();
    const seen: number[] = [];
    const { rerender } = renderHook(
      ({ hold }: { hold: boolean }) => {
        useMemoryRefresh(refresh, hold, { onItsWay: true, callOff, landed: 0 });
        // What a layout effect after the hook's finds: an effect run later than the
        // commit would not have called it off yet.
        useLayoutEffect(() => {
          if (hold) seen.push(callOff.mock.calls.length);
        }, [hold]);
      },
      { initialProps: { hold: false } },
    );
    rerender({ hold: true });
    expect(seen).toEqual([1]);
  });

  it('calls off a reading that began in the same commit as the hold', () => {
    const callOff = vi.fn();
    const { refresh, result, rerender } = view({
      hold: false,
      reading: { onItsWay: false, callOff, landed: 0 },
    });
    rerender({ hold: true, reading: { onItsWay: true, callOff, landed: 0 } });
    expect(callOff).toHaveBeenCalledTimes(1);
    expect(result.current.waiting).toBe(true);
    // A reading that landed in the commit that ends the hold was the one left out.
    rerender({ hold: false, reading: { onItsWay: false, callOff, landed: 1 } });
    pass(60_000);
    expect(refresh).not.toHaveBeenCalled();
  });

  it('calls nothing off when no reading is on its way', () => {
    const callOff = vi.fn();
    const { result, rerender } = view({
      hold: false,
      reading: { onItsWay: false, callOff, landed: 0 },
    });
    rerender({ hold: true, reading: { onItsWay: false, callOff, landed: 0 } });
    expect(callOff).not.toHaveBeenCalled();
    expect(result.current.waiting).toBe(false);
  });

  it('waits until a reading has landed, not until one was asked for', () => {
    const callOff = vi.fn();
    const { refresh, result, rerender } = view({
      hold: true,
      reading: { onItsWay: false, callOff, landed: 3 },
    });
    publishMemoryChange('look');
    pass(LOOK_READING_MS);
    expect(result.current.waiting).toBe(true);
    // The person asks; the reading fails, so none has landed.
    act(() => {
      result.current.readNow();
    });
    expect(refresh).toHaveBeenCalledTimes(1);
    rerender({ hold: true, reading: { onItsWay: true, callOff, landed: 3 } });
    rerender({ hold: true, reading: { onItsWay: false, callOff, landed: 3 } });
    expect(result.current.waiting).toBe(true);
    // They ask again, and it lands.
    act(() => {
      result.current.readNow();
    });
    rerender({ hold: true, reading: { onItsWay: false, callOff, landed: 4 } });
    expect(result.current.waiting).toBe(false);
    // The hold ends: that reading was made already.
    rerender({ hold: false, reading: { onItsWay: false, callOff, landed: 4 } });
    pass(60_000);
    expect(refresh).toHaveBeenCalledTimes(2);
  });
});
