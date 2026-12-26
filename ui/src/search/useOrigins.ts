// Looks up the recorded origins of the hits shown, while they are grouped by them. When the
// search is read again under the open page, this is part of that quiet reading (design spec
// 8.6): what was found stays until the new answers are in, and stays if they fail.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import type { ApiError } from '../api/client';
import type { Hit } from '../api/generated';
import { useApi } from '../app/session-context';
import { lineKey } from '../atlas/resonance/classify';
import { quietFailure } from '../live/changes';
import {
  FAILED,
  groupHits,
  hitLine,
  knownOrigin,
  traceHits,
  type HitGroup,
  type HitOrigin,
} from './origins';

interface Settled {
  /** What was asked for: these hits, of this listing, on this day, at this attempt. */
  hits: readonly Hit[];
  listing: string;
  day: string;
  attempt: number;
  origins: ReadonlyMap<Hit, HitOrigin>;
  /** Why some of them are `failed`. */
  error: ApiError | undefined;
}

const NONE: Settled = {
  hits: [],
  listing: '',
  day: '',
  attempt: 0,
  origins: new Map(),
  error: undefined,
};

export interface Origins {
  /** The hits by origin; null while the view is not grouped. */
  groups: readonly HitGroup[] | null;
  /** The origin of some hit is not known yet, so rows may still be folded. */
  pending: boolean;
  error: ApiError | undefined;
  retry: () => void;
}

export function useOrigins(
  hits: readonly Hit[],
  /** The search the hits are of: the same when it is read again, or read on. */
  listing: string,
  on: boolean,
  /** Today: a line on the way to an origin may hold until midnight only. */
  day: string,
): Origins {
  const api = useApi();
  const [attempt, setAttempt] = useState(0);
  const [settled, setSettled] = useState(NONE);
  const running = useRef<{ round: string; controller: AbortController } | null>(null);
  const stop = useCallback(() => {
    running.current?.controller.abort();
    running.current = null;
  }, []);

  const asked = settled.listing === listing && settled.attempt === attempt;
  // While it shows that the server failed, nothing is asked until the person tries again.
  const stopped = asked && settled.error !== undefined && settled.error.code !== 'not_found';
  const checking =
    on && hits.length > 0 && !stopped && !(asked && settled.hits === hits && settled.day === day);

  /** What was found last, by line: a search read again gives new hits. */
  const before = useMemo(
    () =>
      new Map(
        [...settled.origins].flatMap(([hit, origin]) => {
          const line = hitLine(hit);
          return line && origin.state !== 'failed' ? [[lineKey(line), origin] as const] : [];
        }),
      ),
    [settled],
  );

  useEffect(() => {
    if (!checking) {
      stop();
      return;
    }
    const round = JSON.stringify([listing, day, attempt]);
    // It is left to finish, so that it does whatever else is written meanwhile. The hits
    // that came since are looked up after it.
    if (running.current?.round === round) return;
    stop();
    const controller = new AbortController();
    running.current = { round, controller };
    // More adds to the hits there are, and those keep what was found.
    const kept = new Map(
      hits.flatMap((hit) => {
        const origin = settled.day === day ? settled.origins.get(hit) : undefined;
        return origin && (asked || origin.state !== 'failed') ? [[hit, origin] as const] : [];
      }),
    );
    void traceHits(
      api,
      hits.filter((hit) => !kept.has(hit)),
      controller.signal,
    ).then(
      ({ origins, error }) => {
        if (controller.signal.aborted) return;
        running.current = null;
        const all = new Map([...kept, ...origins]);
        if (error && error.code !== 'not_found' && settled.listing === listing) {
          for (const [hit, origin] of origins) {
            const line = hitLine(hit);
            const was = line && before.get(lineKey(line));
            if (origin.state === 'failed' && was) all.set(hit, was);
          }
        }
        const failed = [...all.values()].some(({ state }) => state === 'failed');
        if (error && !failed) quietFailure(error);
        setSettled({
          hits,
          listing,
          day,
          attempt,
          origins: all,
          error: failed ? (error ?? settled.error) : undefined,
        });
      },
      () => undefined, // Only when it was aborted.
    );
  }, [api, asked, attempt, before, checking, day, hits, listing, settled, stop]);
  useEffect(() => stop, [stop]);

  const groups = useMemo(() => {
    if (!on) return null;
    return groupHits(hits, (hit) => {
      const line = hitLine(hit);
      return (
        settled.origins.get(hit) ??
        knownOrigin(hit) ??
        (line && before.get(lineKey(line))) ??
        (stopped ? FAILED : null)
      );
    });
  }, [before, hits, on, settled, stopped]);
  const has = (wanted: HitOrigin['state'] | undefined) =>
    groups?.some(({ origin }) => origin?.state === wanted) ?? false;

  const retry = useCallback(() => {
    setAttempt((n) => n + 1);
  }, []);

  return {
    groups,
    pending: has(undefined),
    error: asked && has('failed') ? settled.error : undefined,
    retry,
  };
}
