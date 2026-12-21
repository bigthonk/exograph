import { createContext, useContext } from 'react';

/** What the frame tells views about the keyboard (design spec, section 6). */
export interface KeyboardValue {
  /** "Character key shortcuts": single keys, `/`, `?` and the rest fire only when on. */
  characterKeys: boolean;
  setCharacterKeys: (on: boolean) => void;
  /** A dialog or the palette is open: the keys belong to it, not to the view behind. */
  overlayOpen: boolean;
  openKeyboardMap: () => void;
  /**
   * A view's own dialog opened: the frame's keys go quiet as for its own overlays, all
   * but Cmd+K. Returns the call that says it closed. Use it through `useOverlay`.
   */
  registerOverlay?: () => () => void;
}

export const KeyboardContext = createContext<KeyboardValue | null>(null);

export function useKeyboard(): KeyboardValue {
  const value = useContext(KeyboardContext);
  if (!value) throw new Error('useKeyboard outside the frame');
  return value;
}
