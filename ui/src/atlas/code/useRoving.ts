// One tab stop for a list or a grid of buttons: the arrow keys move inside it, Home and
// End go to its ends (design spec 6 and 7). Up and Down follow the rows as they are laid
// out, so the keys match what is seen at any width.

import { useState, type FocusEvent, type KeyboardEvent, type RefObject } from 'react';

const ITEM = '[data-roving]';

export function useRoving(box: RefObject<HTMLElement | null>, count: number) {
  const [active, setActive] = useState(0);
  const items = () => [...(box.current?.querySelectorAll<HTMLElement>(ITEM) ?? [])];
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const all = items();
    const at = all.findIndex((item) => item === document.activeElement);
    if (at < 0) return;
    const top = all[0]?.offsetTop;
    const columns = Math.max(1, all.filter((item) => item.offsetTop === top).length);
    // In a single row, Up and Down go to the neighbours, as Left and Right do.
    const row = columns === all.length ? 1 : columns;
    const to = {
      ArrowRight: at + 1,
      ArrowLeft: at - 1,
      ArrowDown: at + row,
      ArrowUp: at - row,
      Home: 0,
      End: all.length - 1,
    }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    all[to]?.focus();
  };
  const onFocus = (event: FocusEvent) => {
    const at = items().findIndex((item) => item === event.target);
    if (at >= 0) setActive(at);
  };
  // A list that got shorter keeps a tab stop.
  const stop = Math.min(active, Math.max(0, count - 1));
  return {
    list: { onKeyDown, onFocus },
    /** The props of the item at `index`. */
    item: (index: number) => ({ 'data-roving': '', tabIndex: index === stop ? 0 : -1 }),
  };
}
