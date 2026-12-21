// Pure helpers for the keyboard rules of design spec section 6, tested on their own.

/** True when a key press would type into something: then printable shortcuts stay quiet. */
export function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  if (target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) return true;
  if (target instanceof HTMLInputElement) {
    return !['button', 'checkbox', 'radio', 'reset', 'submit', 'range', 'color', 'file'].includes(
      target.type,
    );
  }
  return false;
}

/** Cmd+K on Apple platforms, Ctrl+K elsewhere; either is accepted everywhere. */
export function isPaletteChord(event: KeyboardEvent): boolean {
  return (
    event.key.toLowerCase() === 'k' &&
    (event.metaKey || event.ctrlKey) &&
    !event.altKey &&
    !event.shiftKey
  );
}

/** A printable shortcut may fire: no Cmd, Ctrl or Alt held, and nothing being typed into. */
export function isCharacterKey(event: KeyboardEvent): boolean {
  return !event.metaKey && !event.ctrlKey && !event.altKey && !isTyping(event.target);
}

/** How long `g` waits for its second key. */
export const CHORD_MS = 800;

/** The attribute a view puts on its main search field, which `/` then focuses. */
export const SEARCH_FIELD = 'data-search-field';
