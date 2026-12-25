// Every request of one load goes through here: at most a fixed number in all and four at a
// time, none once the load is superseded, and none after the server asked for time.

import { ApiError, MAX_RETRY_AFTER } from '../../api/client';
import type { Gap } from './types';

export const MAX_IN_FLIGHT = 4;

/** An answer, or why there is none. `error` is there when the server refused. */
export type Answer<T> = { ok: true; value: T } | { ok: false; gap: Gap; error?: ApiError };

export function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

/** No request before `until` (`Date.now()`): the server asked for time. */
export interface Rest {
  until: number;
}

export class Requests {
  sent = 0;
  /** How long the server asked to wait, in seconds, when it did. */
  retryAfter: number | undefined;
  /** Requests kept back for a last question (`ask` with `last`). */
  private reserve = 0;
  private stopped: Gap | null = null;
  private running = 0;
  private readonly waiting: Array<() => void> = [];

  constructor(
    readonly max: number,
    readonly signal: AbortSignal,
    /** Shared by the loads of a reader, since a superseded one can still be told to wait. */
    private readonly rest: Rest = { until: 0 },
  ) {}

  get left(): number {
    return this.stopped ? 0 : Math.max(0, this.max - this.sent);
  }

  /** Keeps `count` more requests back for `last` questions. */
  keepBack(count: number) {
    this.reserve += count;
  }

  /** Nothing more is asked in this load. */
  stop(gap: Gap, retryAfter?: number) {
    this.stopped ??= gap;
    if (retryAfter !== undefined) this.retryAfter = Math.max(this.retryAfter ?? 0, retryAfter);
  }

  /**
   * Sends one request, if one may still be sent. Throws only when the load is over: it was
   * superseded, or the viewer is signed out (401).
   */
  async ask<T>(
    send: (options: { signal: AbortSignal }) => Promise<T>,
    last = false,
  ): Promise<Answer<T>> {
    if (this.running < MAX_IN_FLIGHT) this.running += 1;
    // A request that ends hands its place to the next in line.
    else await new Promise<void>((resolve) => this.waiting.push(resolve));
    try {
      this.signal.throwIfAborted();
      const wait = Math.ceil((this.rest.until - Date.now()) / 1000);
      if (wait > 0) this.stop('busy', wait);
      if (this.stopped) return { ok: false, gap: this.stopped };
      if (this.sent >= this.max - (last ? 0 : this.reserve)) return { ok: false, gap: 'budget' };
      this.sent += 1;
      const value = await send({ signal: this.signal });
      // A late answer to a superseded load is dropped, even from a source that ignores
      // the signal.
      this.signal.throwIfAborted();
      return { ok: true, value };
    } catch (error) {
      const busy = error instanceof ApiError && (error.status === 429 || error.status === 503);
      const rest = busy ? Math.min(error.retryAfter ?? 0, MAX_RETRY_AFTER) : 0;
      if (rest > 0) this.rest.until = Math.max(this.rest.until, Date.now() + rest * 1000);
      this.signal.throwIfAborted();
      if (isAbort(error)) throw error;
      if (!(error instanceof ApiError)) return { ok: false, gap: 'failed' };
      if (error.unauthorized) throw error;
      if (busy) {
        this.stop('busy', rest);
        return { ok: false, gap: 'busy', error };
      }
      // With no server to answer, the rest of the ceiling would only be spent on failures.
      if (error.code === 'network') this.stop('failed');
      return { ok: false, gap: 'failed', error };
    } finally {
      const next = this.waiting.shift();
      if (next) next();
      else this.running -= 1;
    }
  }
}
