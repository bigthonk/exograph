import { useEffect, useLayoutEffect, useRef } from 'react';

import { useKeyboard } from './context';
import { isCharacterKey } from './keys';

/**
 * Binds printable keys (`j`, `+`, `[` ...) for as long as the calling view is mounted.
 * They fire only by the rules of design spec section 6: character key shortcuts are on,
 * no dialog is open, nothing is being typed into, and no Cmd, Ctrl or Alt is held. A
 * key the frame already took (the second key of a `g` chord) does not reach them.
 */
export function useCharacterKeys(
  bindings: Readonly<Record<string, (event: KeyboardEvent) => void>>,
) {
  const { characterKeys, overlayOpen } = useKeyboard();
  const current = useRef(bindings);
  // In the commit that shows a state, so no key acts on the state before it.
  useLayoutEffect(() => {
    current.current = bindings;
  });
  useEffect(() => {
    if (!characterKeys || overlayOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || !isCharacterKey(event)) return;
      const run = current.current[event.key];
      if (!run) return;
      event.preventDefault();
      run(event);
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
    };
  }, [characterKeys, overlayOpen]);
}
