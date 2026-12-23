// Data from the server in components: one call, its loading and error states, and
// cancellation when the arguments change or the component goes away.

import { useCallback, useEffect, useRef, useState } from 'react';

import { quietFailure } from '../live/changes';

import { useApi } from '../app/session-context';
import type { ApiError } from './client';
import type { ToolArgs, ToolName, ToolResult } from './generated';

export interface ToolQuery<T> {
  /** The answer; while a new call is on its way, the previous answer, if any. */
  data: T | undefined;
  /** Why the latest call failed. */
  error: ApiError | undefined;
  /** Whether a call is on its way. */
  loading: boolean;
  /** Calls again with the same arguments. */
  reload: () => void;
  /**
   * Calls again without the loading state: the answer shown stays until the new one
   * arrives, and stays if that call fails. For a memory that changed under the page.
   * It asks nothing while the call is not answered yet, which brings the news itself and
   * would only start over, while an earlier refresh is on its way, or while a failure is
   * shown: trying again is `reload`.
   */
  refresh: () => void;
}

interface Settled<T> {
  /** Which call this settles: the arguments and the reload count. */
  request: string;
  data: T | undefined;
  error: ApiError | undefined;
}

/**
 * Calls `tool` with `args`, again whenever `args` change (compared as JSON), and never
 * when `args` is null. A newer call cancels an older one, so a stale answer never
 * replaces a fresh one.
 */
export function useToolQuery<K extends ToolName>(
  tool: K,
  args: ToolArgs[K] | null,
): ToolQuery<ToolResult[K]> {
  const api = useApi();
  const key = args === null ? null : JSON.stringify(args);
  const [generation, setGeneration] = useState(0);
  const request = key === null ? null : `${tool}\n${String(generation)}\n${key}`;
  const [settled, setSettled] = useState<Settled<ToolResult[K]> | null>(null);
  // Each quiet call: the same request, asked once more.
  const [again, setAgain] = useState(0);
  // The quiet call asked for and not yet made, and the one on its way.
  const quiet = useRef({ asked: false, busy: false });

  useEffect(() => {
    if (request === null || key === null) return;
    const controller = new AbortController();
    const quietly = quiet.current.asked;
    quiet.current = { asked: false, busy: quietly };
    const over = () => {
      if (quietly) quiet.current.busy = false;
    };
    api.call(tool, JSON.parse(key) as ToolArgs[K], { signal: controller.signal }).then(
      (data) => {
        if (controller.signal.aborted) return;
        over();
        setSettled({ request, data, error: undefined });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        over();
        if (quietly) quietFailure(error);
        // A request that already has its answer was asked again quietly: the answer stays.
        setSettled((prev) =>
          quietly && prev?.request === request && prev.error === undefined
            ? prev
            : { request, data: undefined, error: error as ApiError },
        );
      },
    );
    return () => {
      controller.abort();
      over();
    };
  }, [api, tool, key, request, again]);

  const reload = useCallback(() => {
    setGeneration((g) => g + 1);
  }, []);
  const answered = settled?.request === request && settled.error === undefined;
  const refresh = useCallback(() => {
    // A quiet call on its way is left to finish: starting it over at each reading would
    // keep a slow answer away for as long as writes go on landing.
    if (!answered || quiet.current.asked || quiet.current.busy) return;
    quiet.current.asked = true;
    setAgain((n) => n + 1);
  }, [answered]);

  if (request === null) {
    return { data: undefined, error: undefined, loading: false, reload, refresh };
  }
  const current = settled?.request === request ? settled : null;
  return {
    data: current ? current.data : settled?.data,
    error: current?.error,
    loading: current === null,
    reload,
    refresh,
  };
}
