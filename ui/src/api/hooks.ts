// Data from the server in components: one call, its loading and error states, and
// cancellation when the arguments change or the component goes away.

import { useCallback, useEffect, useState } from 'react';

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
   * would only start over, or while its failure is shown: trying again is `reload`.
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

  useEffect(() => {
    if (request === null || key === null) return;
    const controller = new AbortController();
    api.call(tool, JSON.parse(key) as ToolArgs[K], { signal: controller.signal }).then(
      (data) => {
        if (controller.signal.aborted) return;
        setSettled({ request, data, error: undefined });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        // A request that already has its answer was asked again quietly: the answer stays.
        setSettled((prev) =>
          prev?.request === request && prev.error === undefined
            ? prev
            : { request, data: undefined, error: error as ApiError },
        );
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, tool, key, request, again]);

  const reload = useCallback(() => {
    setGeneration((g) => g + 1);
  }, []);
  const answered = settled?.request === request && settled.error === undefined;
  const refresh = useCallback(() => {
    if (answered) setAgain((n) => n + 1);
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
