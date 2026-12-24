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

/**
 * Mounted anew for each search. `run` tells it from every other, the same words asked
 * again included (`runOf`): gone back to, it shows at once what was kept of it.
 */
export function useFocusedSearch(
  state: SearchState,
  day: string | null,
  run: string,
): FocusedSearch {
  const api = useApi();
  const request = JSON.stringify([state, day]);
  const [kept] = useState(() => memoryOf(api).focusOf(run));
  const [shown, setShown] = useState<Shown | null>(kept && { ...kept, error: null });
  const [growing, setGrowing] = useState(false);
  const running = useRef<AbortController | null>(null);

  // What is shown, for a reading to keep in place. Written before the next one can start.
  const latest = useRef<FocusAnswer | null>(kept?.answer ?? null);

  /**
   * Reads `wanted`. A `quiet` reading, of a memory that changed, leaves a whole answer up
   * when it fails, in full or in part, as long as all that answer names can still be read;
   * any other says so.
   */
  const start = useCallback(
    async (wanted: Wanted, how: 'first' | 'more' | 'quiet') => {
      running.current?.abort();
      const controller = new AbortController();
      const { signal } = controller;
      running.current = controller;
      if (how !== 'quiet') setGrowing(how === 'more');
      const called = () => running.current !== controller;
      // By what is asked and not by the object that says it: choosing a note changes the
      // address and with it that object, and must not read the search again.
      const [asked, on] = JSON.parse(request) as [SearchState, string | null];
      const before = latest.current;
      const reader = new FocusReader(api, asked, on, before?.taken);
      let answer: FocusAnswer | null = null;
      let error: ApiError | null = null;
      try {
        try {
          answer = await reader.load(wanted, signal);
        } catch (cause) {
          if (isAbort(cause)) return;
          error = cause instanceof ApiError ? cause : new ApiError(0, 'network', String(cause));
        }
        if (called()) return;
        if (how === 'quiet') {
          const trouble = error ?? answer?.failed?.error;
          if (trouble) quietFailure(trouble);
          const less = answer === null || (before?.whole === true && !answer.whole);
          if (less && before && !(await reader.lost(before, signal))) return;
        }
      } catch (cause) {
        if (isAbort(cause)) return;
        throw cause;
      } finally {
        if (!called()) {
          running.current = null;
          setGrowing(false);
        }
      }
      // Called off, or another reading began, while the earlier answer was looked over.
      if (signal.aborted) return;
      if (answer === null) {
        if (how !== 'quiet' && before) {
          setShown((was) => was && { ...was, error });
          return;
        }
        latest.current = null;
        memoryOf(api).dropFocus(run);
        setShown({ answer: null, error, wanted });
        return;
      }
      latest.current = answer;
      setShown({ answer, error: null, wanted });
      memoryOf(api).keepFocus(run, { answer, wanted });
    },
    [api, request, run],
  );

  // A search shown before (Back from a note) is there at once, and read again quietly.
  const wantedRef = useRef<Wanted>(FIRST);
  useEffect(() => {
    wantedRef.current = kept?.wanted ?? FIRST;
    void start(wantedRef.current, kept ? 'quiet' : 'first');
    return () => {
      running.current?.abort();
      running.current = null;
    };
  }, [start, kept]);

  const grow = useCallback(
    (change: (wanted: Wanted) => Wanted) => {
      if (!shown?.answer) return;
      wantedRef.current = change(shown.wanted);
      void start(wantedRef.current, 'more');
    },
    [shown, start],
  );

  // A write made elsewhere: read again, what is shown staying until then. A reading
  // already on its way is left to finish.
  useMemoryRefresh(() => {
    if (running.current === null && shown?.answer) void start(wantedRef.current, 'quiet');
  });

  return {
    answer: shown?.answer ?? null,
    error: shown?.error ?? null,
    loading: shown === null || (shown.answer === null && shown.error === null),
    growing,
    wanted: shown?.wanted ?? FIRST,
    showMoreMatches: () => {
      grow((w) => ({ ...w, hits: w.hits + HITS_STEP }));
    },
    showMoreOf: (match) => {
      grow((w) => ({ ...w, more: { ...w.more, [match]: (w.more[match] ?? 0) + MORE_STEP } }));
    },
    retry: () => {
      if (shown?.answer) void start(wantedRef.current, 'more');
      else {
        setShown(null);
        void start(wantedRef.current, 'first');
      }
    },
  };
}
