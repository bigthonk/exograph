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
  reader: FocusReader;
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

/** Mounted anew for each search (`requestKey`). */
export function useFocusedSearch(state: SearchState, day: string | null): FocusedSearch {
  const api = useApi();
  const request = requestKey(state, day);
  const [shown, setShown] = useState<Shown | null>(() => {
    const kept = memoryOf(api).focusOf(request);
    return kept && { ...kept, error: null };
  });
  const [growing, setGrowing] = useState(false);
  const running = useRef<AbortController | null>(null);
  const current = shown?.request === request ? shown : null;

  /**
   * Reads `wanted` with `reader`. A `quiet` reading, of a memory that changed, leaves
   * what is shown when it fails; any other says so.
   */
  const run = useCallback(
    (reader: FocusReader, wanted: Wanted, how: 'first' | 'more' | 'quiet') => {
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
      reader.load(wanted, controller.signal).then(
        (answer) => {
          if (!over()) return;
          const next = { request, reader, answer, error: null, wanted };
          setShown(next);
          memoryOf(api).keepFocus({ request, reader, answer, wanted });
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
            was?.request === request
              ? { ...was, error }
              : { request, reader, answer: null, error, wanted },
          );
        },
      );
    },
    [api, request],
  );

  // By what is asked and not by the object that says it: choosing a note changes the
  // address and with it that object, and must not read the search again.
  const fresh = useCallback(() => {
    const [asked, on] = JSON.parse(request) as [SearchState, string | null];
    return new FocusReader(api, asked, on);
  }, [api, request]);

  // A search shown before (Back from a note) is there at once, and read again quietly.
  const wantedRef = useRef<Wanted>(FIRST);
  useEffect(() => {
    const known = memoryOf(api).focusOf(request);
    wantedRef.current = known?.wanted ?? FIRST;
    run(fresh(), wantedRef.current, known ? 'quiet' : 'first');
    return () => {
      running.current?.abort();
      running.current = null;
    };
  }, [api, request, run, fresh]);

  const grow = useCallback(
    (change: (wanted: Wanted) => Wanted) => {
      if (!current?.answer) return;
      wantedRef.current = change(current.wanted);
      run(current.reader, wantedRef.current, 'more');
    },
    [current, run],
  );

  // A write made elsewhere: read again with a new reader, what is shown staying until
  // then. A reading already on its way is left to finish.
  useMemoryRefresh(() => {
    if (running.current === null && current?.answer) run(fresh(), wantedRef.current, 'quiet');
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
      if (current?.answer) run(current.reader, wantedRef.current, 'more');
      else {
        setShown(null);
        run(fresh(), wantedRef.current, 'first');
      }
    },
  };
}
