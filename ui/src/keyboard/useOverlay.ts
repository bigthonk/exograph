import { useEffect } from 'react';

import { useKeyboard } from './context';

/**
 * Tells the frame a dialog of the calling view is open, for as long as `open` is true:
 * `g` chords, `/`, `?` and every view's character keys stay quiet, and only Cmd+K still
 * works (design spec, section 6). The dialog keeps its own keys.
 */
export function useOverlay(open: boolean) {
  const { registerOverlay } = useKeyboard();
  useEffect(() => {
    if (!open || !registerOverlay) return;
    return registerOverlay();
  }, [open, registerOverlay]);
}
