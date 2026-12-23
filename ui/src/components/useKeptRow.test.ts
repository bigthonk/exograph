import { act, renderHook } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';

import { useKeptRow } from './useKeptRow';

const keyOf = (item: string) => item;

function useList(first: readonly string[], start: number) {
  const [items, setItems] = useState(first);
  const [index, setIndex] = useState(start);
  useKeptRow(items, keyOf, index, setIndex);
  return { items, index, setItems };
}

describe('useKeptRow', () => {
  it('moves the remembered index with its item when rows join or leave above it', () => {
    const { result } = renderHook(() => useList(['a', 'b', 'c'], 1));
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
    const { result } = renderHook(() => useList(['a', 'b', 'c'], 1));
    act(() => {
      result.current.setItems(['a', 'c', 'd']);
    });
    expect(result.current.index).toBe(1);
    act(() => {
      result.current.setItems(['a', 'c', 'd', 'e']);
    });
    expect(result.current.index).toBe(1);
  });
});
