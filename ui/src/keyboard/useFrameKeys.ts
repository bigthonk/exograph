import { useEffect, useRef } from 'react';

import { CHORD_MS, isCharacterKey, isPaletteChord } from './keys';

export interface FrameKeys {
  /** Character key shortcuts are on. */
  characterKeys: boolean;
  /** A dialog is open: only Cmd+K still works; the dialog has the rest. */
  overlayOpen: boolean;
  /** Cmd+K or Ctrl+K: open or close the palette, wherever focus is. */
  onPalette: () => void;
  /** `/`: the palette, or the search field when the view has one. */
  onSlash: () => void;
  /** `?`: the keyboard map. */
  onHelp: () => void;
  /** `g` then a key: where that key goes. */
  chords: Readonly<Record<string, () => void>>;
}

/**
 * The keys of the frame (design spec, section 6). It listens in the capture phase, so a
 * key it takes, such as the second key of a `g` chord, is marked handled before a
 * view's own bindings see it.
 */
export function useFrameKeys(keys: FrameKeys) {
  const current = useRef(keys);
  useEffect(() => {
    current.current = keys;
  });
  useEffect(() => {
    let chordSince: number | null = null;
    const onKey = (event: KeyboardEvent) => {
      const k = current.current;
      if (isPaletteChord(event)) {
        event.preventDefault();
        chordSince = null;
        if (!document.getElementById('root')?.inert) k.onPalette();
        return;
      }
      if (k.overlayOpen || !k.characterKeys || event.defaultPrevented || !isCharacterKey(event)) {
        chordSince = null;
        return;
      }
      if (chordSince !== null) {
        const inTime = event.timeStamp - chordSince <= CHORD_MS;
        chordSince = null;
        const go = inTime ? k.chords[event.key] : undefined;
        if (go) {
          event.preventDefault();
          go();
          return;
        }
      }
      switch (event.key) {
        case 'g':
          event.preventDefault();
          chordSince = event.timeStamp;
          break;
        case '/':
          event.preventDefault();
          k.onSlash();
          break;
        case '?':
          event.preventDefault();
          k.onHelp();
          break;
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('keydown', onKey, true);
    };
  }, []);
}
