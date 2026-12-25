// HTTP/1.1 browsers can share just six connections across all tabs of an origin.
// Leave one for ordinary requests. Four visible pages can listen continuously,
// and any others take turns on the fifth connection, resuming from their own
// cursor each time. Only the lock names are shared, never credentials or events.
const CONTINUOUS = 4;
const TURN_MS = 2000;

type Outcome = 'retry' | 'stop' | 'yield';
export type Listen = (signal: AbortSignal, opened: () => void) => Promise<Outcome>;

/** Release the lock and the fetch together, including when hidden while waiting. */
export async function streamSlot(signal: AbortSignal, listen: Listen): Promise<Outcome> {
  const turn = new AbortController();
  const stop = () => {
    turn.abort();
  };
  let timer: number | undefined;
  // Start the clock after the headers. Slow connections must get a chance
  // to read, and a refused request must still report its reason.
  const bounded = (ms: number) =>
    listen(turn.signal, () => {
      timer = window.setTimeout(stop, ms);
    });

  signal.addEventListener('abort', stop);
  document.addEventListener('visibilitychange', stop);
  try {
    if (document.visibilityState === 'hidden') {
      await new Promise<void>((resolve) => {
        turn.signal.addEventListener(
          'abort',
          () => {
            resolve();
          },
          { once: true },
        );
      });
      return 'yield';
    }

    try {
      if ('locks' in navigator) {
        for (let i = 0; i < CONTINUOUS; i++) {
          if (turn.signal.aborted) return 'yield';
          const result = await navigator.locks.request(
            `exograph-events-${i}`,
            { ifAvailable: true },
            (lock) => (lock ? listen(turn.signal, () => undefined) : null),
          );
          if (result !== null) return result;
        }
        return await navigator.locks.request('exograph-events-turn', { signal: turn.signal }, () =>
          bounded(TURN_MS),
        );
      }
    } catch (error) {
      if (turn.signal.aborted) return 'yield';
      if (!(error instanceof DOMException && error.name === 'SecurityError')) throw error;
    }
    // Web Locks need a secure context and can be disabled by browser settings.
    // Without coordination every connection must yield periodically.
    return await bounded(6000);
  } finally {
    window.clearTimeout(timer);
    signal.removeEventListener('abort', stop);
    document.removeEventListener('visibilitychange', stop);
    stop();
  }
}
