// HTTP/1.1 browsers can share just six connections across all tabs of an origin.
// Leave one for ordinary requests, even when several windows are visible.
// Only lock names are shared, never credentials or events.
const STREAMS = 5;

export type Outcome = 'retry' | 'stop' | 'yield' | 'poll';

/** A visible tab either holds a lock for one fetch or reads a finite trace page. */
export async function streamSlot(
  signal: AbortSignal,
  listen: (signal: AbortSignal) => Promise<Outcome>,
  readPage: (signal: AbortSignal) => Promise<Outcome>,
  history: boolean,
): Promise<Outcome> {
  const turn = new AbortController();
  const stop = () => {
    turn.abort();
  };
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
    if (history) return await readPage(turn.signal);
    try {
      if ('locks' in navigator) {
        for (let i = 0; i < STREAMS; i++) {
          if (turn.signal.aborted) return 'yield';
          const result = await navigator.locks.request(
            `exograph-events-${i}`,
            { ifAvailable: true },
            (lock) => (lock ? listen(turn.signal) : null),
          );
          if (result !== null) return result;
        }
      }
    } catch {
      // A browser can expose Web Locks but refuse a request.
      if (turn.signal.aborted) return 'yield';
    }
    return await readPage(turn.signal);
  } catch {
    return turn.signal.aborted ? 'yield' : 'retry';
  } finally {
    signal.removeEventListener('abort', stop);
    document.removeEventListener('visibilitychange', stop);
    stop();
  }
}
