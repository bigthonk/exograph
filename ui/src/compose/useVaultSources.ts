// The source picker lists only the target vault's `sources/` (design spec 8.4). They come
// from `GET /api/graph?vault=<id>`, whose first page names the vault's sources; that is a
// browse call, outside the write session. Without an answer the person types a title.

import { useEffect, useState } from 'react';

import { useApi } from '../app/session-context';

export interface VaultSource {
  path: string;
  title: string;
}

/** Answers already fetched, by vault, for the life of the tab. */
const cache = new Map<string, VaultSource[]>();

/** Forgets fetched sources (tests). */
export function forgetVaultSources() {
  cache.clear();
}

export function useVaultSources(vault: string): VaultSource[] {
  const api = useApi();
  const [fetched, setFetched] = useState<{ vault: string; sources: VaultSource[] } | null>(null);

  useEffect(() => {
    if (vault === '' || cache.has(vault)) return;
    const controller = new AbortController();
    api.get('graph', { vault }, { signal: controller.signal }).then(
      (graph) => {
        const sources = (graph.vaults.find((v) => v.id === vault)?.sources ?? []).map((s) => ({
          path: s.path,
          title: s.title,
        }));
        cache.set(vault, sources);
        if (!controller.signal.aborted) setFetched({ vault, sources });
      },
      () => {
        // No list: the field still takes a typed title, and the server checks it.
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, vault]);

  return cache.get(vault) ?? (fetched?.vault === vault ? fetched.sources : []);
}
