// The source picker lists only the target vault's `sources/` (design spec 8.4). They come
// from `GET /api/graph?vault=<id>`, whose first page names the vault's sources; that is a
// browse call, outside the write session. Without an answer the person types a title.
// The same page names the vault's first notes, which quick capture suggests as topics.

import { useEffect, useState } from 'react';

import { useApi } from '../app/session-context';

export interface VaultSource {
  path: string;
  title: string;
}

export interface VaultListing {
  sources: VaultSource[];
  /** The titles of the notes on the vault's first page: suggestions, not the whole list. */
  titles: string[];
}

const NOTHING: VaultListing = { sources: [], titles: [] };

/** Answers already fetched, by vault, for the life of the tab. */
const cache = new Map<string, VaultListing>();

/** Forgets fetched sources (tests). */
export function forgetVaultSources() {
  cache.clear();
}

export function useVaultSources(vault: string): VaultSource[] {
  return useVaultListing(vault).sources;
}

export function useVaultListing(vault: string): VaultListing {
  const api = useApi();
  const [fetched, setFetched] = useState<{ vault: string; listing: VaultListing } | null>(null);

  useEffect(() => {
    if (vault === '' || cache.has(vault)) return;
    const controller = new AbortController();
    api.get('graph', { vault }, { signal: controller.signal }).then(
      (graph) => {
        const found = graph.vaults.find((v) => v.id === vault);
        const listing: VaultListing = {
          sources: (found?.sources ?? []).map((s) => ({ path: s.path, title: s.title })),
          titles: (found?.folders ?? []).flatMap((f) => f.notes.map((n) => n.title)),
        };
        cache.set(vault, listing);
        if (!controller.signal.aborted) setFetched({ vault, listing });
      },
      () => {
        // No list: the field still takes a typed title, and the server checks it.
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, vault]);

  return cache.get(vault) ?? (fetched?.vault === vault ? fetched.listing : NOTHING);
}
