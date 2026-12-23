// One reading of a project for the page: loadProject, its loading and error states, and
// cancellation when the project changes or the page goes away. While a reading of the
// same project runs again, the previous one stays on the page.

import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError } from '../api/client';
import { useApi } from '../app/session-context';
import { BUDGET, loadProject, type Loaded } from './load';
import { scopeKey, type Scope } from './scope';

export interface ProjectQuery {
  /** The latest reading of this project; undefined until the first one arrives. */
  loaded: Loaded | undefined;
  /** Why the project could not be read at all. */
  error: ApiError | undefined;
  loading: boolean;
  /** Reads the project again. */
  reload: () => void;
  /** Reads it again without the limit on the number of notes. */
  readAll: () => void;
}

/** How the latest reading asked for ended. */
interface Settled {
  request: string;
  error: ApiError | undefined;
}

/**
 * Reads `scope`, and again when it changes; never when it is null. `first` names the
 * notes to read before any other (those with a pin), as they are when a reading starts:
 * pinning a line does not start another.
 */
export function useProject(scope: Scope | null, first: readonly string[]): ProjectQuery {
  const api = useApi();
  const key = scope ? scopeKey(scope) : null;
  const [generation, setGeneration] = useState(0);
  // The projects whose notes are all to be read, whatever their number.
  const [whole, setWhole] = useState<string | null>(null);
  const all = key !== null && whole === key;
  const request = key === null ? null : `${key}\n${String(generation)}\n${String(all)}`;
  const [settled, setSettled] = useState<Settled | null>(null);
  // The last reading that arrived: it stays while another runs, and when another fails.
  const [good, setGood] = useState<{ key: string; loaded: Loaded } | null>(null);
  const firstNow = useRef(first);
  useEffect(() => {
    firstNow.current = first;
  });

  useEffect(() => {
    if (key === null || request === null) return;
    const [vault, folder] = JSON.parse(key) as [string, string | null];
    const controller = new AbortController();
    loadProject(
      api,
      { vault, folder },
      {
        first: firstNow.current,
        signal: controller.signal,
        budget: { notes: all ? Number.MAX_SAFE_INTEGER : BUDGET.notes },
      },
    ).then(
      (loaded) => {
        if (controller.signal.aborted) return;
        setGood({ key, loaded });
        setSettled({ request, error: undefined });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        const failure =
          error instanceof ApiError
            ? error
            : new ApiError(0, 'internal', error instanceof Error ? error.message : String(error));
        setSettled({ request, error: failure });
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, key, request, all]);

  const reload = useCallback(() => {
    setGeneration((g) => g + 1);
  }, []);
  const readAll = useCallback(() => {
    setWhole(key);
  }, [key]);

  if (request === null) {
    return { loaded: undefined, error: undefined, loading: false, reload, readAll };
  }
  const current = settled?.request === request ? settled : null;
  return {
    loaded: good?.key === key ? good.loaded : undefined,
    error: current?.error,
    loading: current === null,
    reload,
    readAll,
  };
}
