// Idle motion yields to every call before the trace applies its filters. No
// payload crosses this boundary. Status and replay belong to live/state.ts.
const listeners = new Set<() => void>();

export function subscribeActivity(notify: () => void) {
  listeners.add(notify);
  return () => {
    listeners.delete(notify);
  };
}

export function publishActivity() {
  for (const notify of listeners) notify();
}
