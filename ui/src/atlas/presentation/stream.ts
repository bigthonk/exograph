// Only lifecycle signals from the frame's stream. Calls and their replay flags still
// travel exclusively on the filtered live bus. Never retain an event or a viewer here.
import type { StreamStatus } from '../../live/types';

function signal<T>(initial: T) {
  let value = initial;
  const listeners = new Set<() => void>();
  return {
    get: () => value,
    publish(next: T) {
      value = next;
      for (const notify of listeners) notify();
    },
    subscribe: (notify: () => void) => {
      listeners.add(notify);
      return () => {
        listeners.delete(notify);
      };
    },
  };
}

export const connection = signal<Exclude<StreamStatus, 'idle'>>('connecting');
export const replay = signal(false);
export const activity = signal(undefined);
