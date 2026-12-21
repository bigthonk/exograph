// Live note hits for the command palette: search, scope notes, limit 8, detailed,
// 120 ms debounce (design spec section 5).

import { useEffect, useState } from 'react';

import { ApiError } from '../api/client';
import type { Hit } from '../api/generated';
import { useApi } from '../app/session-context';
import { paletteSearchArgs } from '../search/grammar';

export const PALETTE_DEBOUNCE_MS = 120;

export interface PaletteHits {
  hits: Hit[];
  error: ApiError | undefined;
  loading: boolean;
}

interface Settled {
  key: string;
  hits: Hit[];
  error: ApiError | undefined;
}

export function usePaletteHits(query: string, enabled: boolean): PaletteHits {
  const api = useApi();
  const args = enabled ? paletteSearchArgs(query) : null;
  const key = args === null ? null : JSON.stringify(args);
  const [settled, setSettled] = useState<Settled | null>(null);

  useEffect(() => {
    if (key === null) return;
    const parsed = JSON.parse(key) as NonNullable<ReturnType<typeof paletteSearchArgs>>;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      api.call('search', parsed, { signal: controller.signal }).then(
        (answer) => {
          if (controller.signal.aborted) return;
          setSettled({ key, hits: answer.hits ?? [], error: undefined });
        },
        (cause: unknown) => {
          if (controller.signal.aborted) return;
          if (cause instanceof DOMException && cause.name === 'AbortError') return;
          setSettled({
            key,
            hits: [],
            error: cause instanceof ApiError ? cause : new ApiError(0, 'network', String(cause)),
          });
        },
      );
    }, PALETTE_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [api, key]);

  if (key === null) return { hits: [], error: undefined, loading: false };
  if (settled?.key !== key) {
    // A new query must not keep the previous query's hits under the caret.
    return { hits: [], error: undefined, loading: true };
  }
  return { hits: settled.hits, error: settled.error, loading: false };
}
