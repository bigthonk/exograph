// The answer the map of a search shows. Each search gets a reader of its own and each
// reading a signal of its own: when the search changes, the reading of the one before is
// called off and its answer dropped, however late it comes.

import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError } from '../../api/client';
import { useApi } from '../../app/session-context';
import { publishMemoryChange, quietFailure } from '../../live/changes';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import type { SearchState } from '../../search/grammar';
import { memoryOf } from './memory';
import {
  FocusReader,
  HITS_STEP,
  MORE_STEP,
  isAbort,
  stopIfAborted,
  withoutCounts,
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
 * again included (`runOf`): gone back to, it is read as far as it was opened.
 */
export function useFocusedSearch(
  state: SearchState,
  day: string | null,
  run: string,
): FocusedSearch {
  const api = useApi();
  const request = JSON.stringify([state, day]);
  const [kept] = useState(() => memoryOf(api).focusOf(run));
  const [shown, setShown] = useState<Shown | null>(null);
  const [growing, setGrowing] = useState(false);
  const running = useRef<AbortController | null>(null);

  // What is shown, for the next reading. Written before that one can start.
  const latest = useRef<FocusAnswer | null>(null);
  // The memory changed while a reading was on its way, which may have missed it.
  const missed = useRef(false);

  const read = useCallback(
    async (wanted: Wanted, how: 'first' | 'more' | 'quiet', signal: AbortSignal) => {
      // By what is asked and not by the object that says it: choosing a note changes the
      // address and with it that object, and must not read the search again.
      const [asked, on] = JSON.parse(request) as [SearchState, string | null];
      const before = latest.current;
      const reader = new FocusReader(api, asked, on, before?.taken ?? kept?.taken);
      let answer: FocusAnswer | null = null;
      let error: ApiError | null = null;
      try {
        answer = await reader.load(wanted, signal);
      } catch (cause) {
        if (isAbort(cause)) throw cause;
        error = cause instanceof ApiError ? cause : new ApiError(0, 'network', String(cause));
      }
      stopIfAborted(signal);
      if (how === 'quiet') quietFailure(error ?? answer?.failed?.error);
      // An answer stays when there is no next one; and in the background, when it was
      // whole and the next is not. But only while every note it names can still be read.
      const stays =
        before !== null &&
        (answer === null || (how === 'quiet' && before.whole && !answer.whole)) &&
        !(await reader.lost(before, signal, quietFailure));
      stopIfAborted(signal);
      if (stays) {
        const held = withoutCounts({ ...before, vaults: answer?.vaults ?? before.vaults });
        latest.current = held;
        setShown((was) => was && { ...was, answer: held, error: how === 'more' ? error : null });
        return;
      }
      latest.current = answer;
      setShown({ answer, error, wanted });
      if (answer) memoryOf(api).keepFocus(run, { wanted, taken: answer.taken });
    },
    [api, request, run, kept],
  );

  /**
   * Reads `wanted`, calling off the reading before. A `quiet` reading, of a memory that
   * changed, says nothing of a failure while there is an answer to leave up.
   */
  const start = useCallback(
    async (wanted: Wanted, how: 'first' | 'more' | 'quiet') => {
      running.current?.abort();
      const controller = new AbortController();
      running.current = controller;
      setGrowing(how === 'more');
      try {
        await read(wanted, how, controller.signal);
      } catch (cause) {
        if (!isAbort(cause)) throw cause;
      }
      if (running.current !== controller) return;
      running.current = null;
      setGrowing(false);
      // On the schedule every view keeps, which holds to a wait the server asked for.
      const again = missed.current;
      missed.current = false;
      if (again) publishMemoryChange('look');
    },
    [read],
  );

  // Back from a note: read again, as far as it was opened.
  const wantedRef = useRef<Wanted>(FIRST);
  useEffect(() => {
    wantedRef.current = kept?.wanted ?? FIRST;
    void start(wantedRef.current, 'first');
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

  // A write made elsewhere: read again, what is shown staying until then.
  useMemoryRefresh(() => {
    if (running.current !== null) missed.current = true;
    else if (shown?.answer) void start(wantedRef.current, 'quiet');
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
