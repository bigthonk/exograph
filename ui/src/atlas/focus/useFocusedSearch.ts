// The answer the map of a search shows. Each search gets a reader of its own and each
// reading a signal of its own: when the search changes, the reading of the one before is
// called off and its answer dropped, however late it comes.

import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError } from '../../api/client';
import { useApi } from '../../app/session-context';
import { quietFailure } from '../../live/changes';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import type { SearchState } from '../../search/grammar';
import { memoryOf } from './memory';
import {
  FocusReader,
  HITS_STEP,
  MORE_STEP,
  isAbort,
  type FocusAnswer,
  type Wanted,
} from './reader';

const FIRST: Wanted = { hits: HITS_STEP, more: {} };

interface Shown {
  request: string;
  answer: FocusAnswer | null;
  error: ApiError | null;
  wanted: Wanted;
}

export interface FocusedSearch {
  answer: FocusAnswer | null;
  error: ApiError | null;
  /** Nothing to show yet. */
  loading: boolean;
  /** More is on its way, asked for by the person; what is shown stays. */
  growing: boolean;
  wanted: Wanted;
  showMoreMatches: () => void;
  showMoreOf: (match: string) => void;
  retry: () => void;
}

/** What tells one search from another: its words, its facets and its day. */
export function requestKey(state: SearchState, day: string | null): string {
  return JSON.stringify([state, day]);
}

/**
 * Mounted anew for each search (`requestKey`). `back`: it is gone back to, so what was
 * kept of it is shown at once; asked anew, it opens as a search does.
 */
export function useFocusedSearch(
  state: SearchState,
  day: string | null,
  back: boolean,
): FocusedSearch {
  const api = useApi();
  const request = requestKey(state, day);
  const [kept] = useState(() => (back ? memoryOf(api).focusOf(request) : null));
  const [shown, setShown] = useState<Shown | null>(kept && { ...kept, error: null });
  const [growing, setGrowing] = useState(false);
  const running = useRef<AbortController | null>(null);
  const current = shown?.request === request ? shown : null;

  // What is shown, for a reading to keep in place. Written before the next one can start.
  const latest = useRef<FocusAnswer | null>(kept?.answer ?? null);

  /**
   * Reads `wanted`. A `quiet` reading, of a memory that changed, leaves what is shown when
   * it fails, whole or in part; any other says so.
   */
  const run = useCallback(
    (wanted: Wanted, how: 'first' | 'more' | 'quiet') => {
      running.current?.abort();
      const controller = new AbortController();
      running.current = controller;
      if (how !== 'quiet') setGrowing(how === 'more');
      const over = () => {
        if (running.current !== controller) return false;
        running.current = null;
        setGrowing(false);
        return true;
      };
      // By what is asked and not by the object that says it: choosing a note changes the
      // address and with it that object, and must not read the search again.
      const [asked, on] = JSON.parse(request) as [SearchState, string | null];
      const reader = new FocusReader(api, asked, on, latest.current?.taken);
      reader.load(wanted, controller.signal).then(
        (answer) => {
          if (!over()) return;
          const before = latest.current;
          if (how === 'quiet' && answer.failed && before && !before.failed) {
            quietFailure(answer.failed.error);
            return;
          }
          latest.current = answer;
          setShown({ request, answer, error: null, wanted });
          memoryOf(api).keepFocus({ request, answer, wanted });
        },
        (cause: unknown) => {
          if (!over() || isAbort(cause)) return;
          if (how === 'quiet') {
            quietFailure(cause);
            return;
          }
          const error =
            cause instanceof ApiError ? cause : new ApiError(0, 'network', String(cause));
          setShown((was) =>
            was?.request === request ? { ...was, error } : { request, answer: null, error, wanted },
          );
        },
      );
    },
    [api, request],
  );

  // A search shown before (Back from a note) is there at once, and read again quietly.
  const wantedRef = useRef<Wanted>(FIRST);
  useEffect(() => {
    if (!kept) memoryOf(api).forget(request);
    wantedRef.current = kept?.wanted ?? FIRST;
    run(wantedRef.current, kept ? 'quiet' : 'first');
    return () => {
      running.current?.abort();
      running.current = null;
    };
  }, [api, request, run, kept]);

  const grow = useCallback(
    (change: (wanted: Wanted) => Wanted) => {
      if (!current?.answer) return;
      wantedRef.current = change(current.wanted);
      run(wantedRef.current, 'more');
    },
    [current, run],
  );

  // A write made elsewhere: read again, what is shown staying until then. A reading
  // already on its way is left to finish.
  useMemoryRefresh(() => {
    if (running.current === null && current?.answer) run(wantedRef.current, 'quiet');
  });

  return {
    answer: current?.answer ?? null,
    error: current?.error ?? null,
    loading: current === null || (current.answer === null && current.error === null),
    growing,
    wanted: current?.wanted ?? FIRST,
    showMoreMatches: () => {
      grow((w) => ({ ...w, hits: w.hits + HITS_STEP }));
    },
    showMoreOf: (match) => {
      grow((w) => ({ ...w, more: { ...w.more, [match]: (w.more[match] ?? 0) + MORE_STEP } }));
    },
    retry: () => {
      if (current?.answer) run(wantedRef.current, 'more');
      else {
        setShown(null);
        run(wantedRef.current, 'first');
      }
    },
  };
}
