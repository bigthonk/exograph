import { act, renderHook } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';

import { useKeptRow } from './useKeptRow';

const keyOf = (item: string) => item;

function useList(first: readonly string[]) {
  const [items, setItems] = useState(first);
  const [index, choose] = useKeptRow(items, keyOf);
  return { items, index, choose, setItems };
}

function list(first: readonly string[], chosen?: number) {
  const hook = renderHook(() => useList(first));
  if (chosen !== undefined) {
    act(() => {
      hook.result.current.choose(chosen);
    });
  }
  return hook;
}

describe('useKeptRow', () => {
  it('moves the row the person chose with its item when rows join or leave above it', () => {
    const { result } = list(['a', 'b', 'c'], 1);
    expect(result.current.index).toBe(1);
    act(() => {
      result.current.setItems(['new', 'a', 'b', 'c']);
    });
    expect(result.current.index).toBe(2);
    act(() => {
      result.current.setItems(['b', 'c']);
    });
    expect(result.current.index).toBe(0);
  });

  it('leaves the index where it was when its item is gone, or the list is the same', () => {
    const { result } = list(['a', 'b', 'c'], 1);
    act(() => {
      result.current.setItems(['a', 'c', 'd']);
    });
    expect(result.current.index).toBe(1);
    act(() => {
      result.current.setItems(['a', 'c', 'd', 'e']);
    });
    expect(result.current.index).toBe(1);
  });

  it('remembers the first row, whatever joins above it, until the person chose one', () => {
    const { result } = list(['a', 'b', 'c']);
    act(() => {
      result.current.setItems(['new', 'a', 'b', 'c']);
    });
    expect(result.current.index).toBe(0);
    // The first row, once chosen, is kept like any other.
    act(() => {
      result.current.choose(0);
    });
    act(() => {
      result.current.setItems(['newer', 'new', 'a', 'b', 'c']);
    });
    expect(result.current.index).toBe(1);
  });
});
