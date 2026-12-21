// Asks the open note's Inspector for its New observation composer, from outside it (the
// palette's "New observation", spec 5). The Inspector listens while a note is shown.

const listeners = new Set<() => boolean>();

/** The note view's listener, true when it took the request; returns its removal. */
export function onNewObservationRequest(listener: () => boolean): () => void {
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
  let taken = false;
  for (const listener of [...listeners]) taken = listener() || taken;
  return taken;
}
