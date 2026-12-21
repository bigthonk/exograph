// Asks the open note's Inspector for its New observation composer, from outside it (the
// palette's "New observation", spec 5). The Inspector listens while a note is shown.

const listeners = new Set<() => void>();

/** The note view's listener; returns its removal. */
export function onNewObservationRequest(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Opens the shown note's New observation composer, or says why it cannot. False when no
 * note is shown, so the caller opens the composer on its own instead.
 */
export function requestNewObservation(): boolean {
  if (listeners.size === 0) return false;
  for (const listener of [...listeners]) listener();
  return true;
}
