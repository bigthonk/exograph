// Looks up the recorded origins of the hits shown, while they are grouped by them.
//
// - What the person asked for (a search, More, Try again) and the server refused is shown as
//   an error. Nothing more is asked until the person tries again.
// - What follows a search read again under the open page is quiet (design spec 8.6): what was
//   found stays until the new answers are in. If they fail it stays as well, no error is
//   shown, and the next reading asks again.

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import type { ApiError } from '../api/client';
import type { Hit } from '../api/generated';
import { useApi } from '../app/session-context';
import { lineKey } from '../atlas/resonance/classify';
import { publishMemoryChange, quietFailure } from '../live/changes';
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
  /** What was asked for: these hits, of this listing, at this attempt. */
  hits: readonly Hit[];
  listing: string;
  attempt: number;
  /** What is shown for them. */
  origins: ReadonlyMap<Hit, HitOrigin>;
  /**
   * The hits that were not asked about, or in vain, after a refusal. What was found for
   * their lines before is shown for them meanwhile: that is not what was found now, and
   * with the next attempt they are asked about again.
   */
  failed: ReadonlySet<Hit>;
  /** What the person is told of. */
  error: ApiError | undefined;
}

const NONE: Settled = {
  hits: [],
  listing: '',
  attempt: 0,
  origins: new Map(),
  failed: new Set(),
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

/** Whether `hits` are the ones before with more after them, and not read again. */
function goesOn(before: readonly Hit[], hits: readonly Hit[]): boolean {
  return before[0] === hits[0];
}

export function useOrigins(
  hits: readonly Hit[],
  /** The search the hits are of: the same when it is read again, or read on. */
  listing: string,
  on: boolean,
  /** Today. */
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

  // What was found is for the listing it is under, and for as long as that is grouped.
  if (settled !== NONE && !(on && settled.listing === listing)) setSettled(NONE);
  const newest = useRef(hits);
  useLayoutEffect(() => {
    newest.current = hits;
  }, [hits]);

  const asked = settled.listing === listing && settled.attempt === attempt;
  const stopped = asked && settled.error !== undefined;
  const checking = on && hits.length > 0 && !stopped && !(asked && settled.hits === hits);

  /** What was found last, by line: a search read again gives new hits. */
  const before = useMemo(
    () =>
      new Map(
        [...settled.origins].flatMap(([hit, origin]) => {
          const line = hitLine(hit);
          return line ? [[lineKey(line), origin] as const] : [];
        }),
      ),
    [settled],
  );

  useEffect(() => {
    if (!checking) {
      stop();
      return;
    }
    const round = JSON.stringify([listing, attempt]);
    // It is left to finish, so that it does whatever else is written meanwhile. The hits
    // that came since are looked up after it.
    if (running.current?.round === round) return;
    stop();
    const controller = new AbortController();
    running.current = { round, controller };
    const quiet = asked && !goesOn(settled.hits, hits);
    // More adds to the hits there are, and those keep what was found for them: not what
    // is shown in place of a lookup that failed.
    const kept = new Map(
      hits.flatMap((hit) => {
        const origin = settled.origins.get(hit);
        const found = origin && origin.state !== 'failed' && !settled.failed.has(hit);
        return found ? [[hit, origin] as const] : [];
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
        const failed = new Set<Hit>();
        const now = {
          hits,
          listing,
          attempt,
          origins: new Map([...kept, ...origins]),
          failed,
          error,
        };
        if (error) {
          // The hits that came since are not asked about either.
          now.hits = newest.current;
          for (const hit of now.hits) {
            const line = hitLine(hit);
            const origin = now.origins.get(hit) ?? knownOrigin(hit) ?? FAILED;
            const was = line && before.get(lineKey(line));
            if (origin.state === 'failed') failed.add(hit);
            now.origins.set(hit, origin.state === 'failed' && was ? was : origin);
          }
          // Unless the person asked for them meanwhile.
          if (quiet && (now.hits === hits || !goesOn(hits, now.hits))) {
            quietFailure(error);
            now.error = undefined;
          }
        }
        setSettled(now);
      },
      () => undefined, // Only when it was aborted.
    );
  }, [api, asked, attempt, before, checking, hits, listing, settled, stop]);
  useEffect(() => stop, [stop]);

  // A line on the way to an origin may have held until midnight only: a reason to look again,
  // with the search, when readings are due.
  const lookedOn = useRef(day);
  useEffect(() => {
    if (on && lookedOn.current !== day) publishMemoryChange('look');
    lookedOn.current = day;
  }, [day, on]);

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

  const retry = useCallback(() => {
    setAttempt((n) => n + 1);
  }, []);

  return {
    groups,
    pending: groups?.some(({ origin }) => origin === null) ?? false,
    error: asked ? settled.error : undefined,
    retry,
  };
}
