import { useState } from 'react';

/**
 * Keeps a remembered row on its item when the list changes under it: when a row joins
 * or leaves above it (a write made elsewhere, read while the page is open), the index
 * moves with the item. An item that is gone leaves the index where it was. `items` must
 * be the same array for as long as the list is the same.
 */
export function useKeptRow<T>(
  items: readonly T[],
  keyOf: (item: T) => string,
  index: number,
  setIndex: (index: number) => void,
) {
  const [seen, setSeen] = useState(items);
  if (seen === items) return;
  setSeen(items);
  const was = seen[index];
  if (was === undefined) return;
  const key = keyOf(was);
  const at = items.findIndex((item) => keyOf(item) === key);
  if (at >= 0 && at !== index) setIndex(at);
}
