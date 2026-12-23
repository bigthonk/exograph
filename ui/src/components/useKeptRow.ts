import { useCallback, useState } from 'react';

/**
 * The remembered row of a list, and the call that remembers another (the person moved to
 * it). When the list changes under it (a write made elsewhere, read while the page is
 * open), a row the person moved to stays on its item: the index moves with the item when
 * a row joins or leaves above it, and stays where it was when the item is gone. Until
 * the person has moved to a row, the first one is the remembered one, whatever joins
 * above it. `items` must be the same array for as long as the list is the same.
 */
export function useKeptRow<T>(
  items: readonly T[],
  keyOf: (item: T) => string,
): [number, (index: number) => void] {
  const [row, setRow] = useState({ index: 0, chosen: false });
  const [seen, setSeen] = useState(items);
  let { index } = row;
  if (seen !== items) {
    setSeen(items);
    const was = row.chosen ? seen[index] : undefined;
    if (was !== undefined) {
      const key = keyOf(was);
      const at = items.findIndex((item) => keyOf(item) === key);
      if (at >= 0 && at !== index) {
        index = at;
        setRow({ index: at, chosen: true });
      }
    }
  }
  const choose = useCallback((next: number) => {
    setRow((r) => (r.chosen && r.index === next ? r : { index: next, chosen: true }));
  }, []);
  return [index, choose];
}
