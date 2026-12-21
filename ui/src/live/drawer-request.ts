// Asks the frame's trace drawer to open, from outside it (the palette's "Open trace
// drawer", spec 5). The drawer lives in LiveHost, which listens while it is mounted.

const listeners = new Set<() => void>();

/** LiveHost's listener; returns its removal. */
export function onTraceDrawerRequest(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Opens the trace drawer and moves focus into it; does nothing while no drawer is mounted. */
export function requestTraceDrawer() {
  for (const listener of [...listeners]) listener();
}
