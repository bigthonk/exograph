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

export type ListingState = 'loading' | 'listed' | 'failed';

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

export function useVaultListing(
  vault: string,
): VaultListing & { state: ListingState; retry: () => void } {
  const api = useApi();
  const [fetched, setFetched] = useState<{ vault: string; listing: VaultListing } | null>(null);
  const [tries, setTries] = useState(0);
  const [failed, setFailed] = useState<string | null>(null);
  const asked = JSON.stringify([vault, tries]);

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
        // No list: the composer's field still takes a typed title, which the server checks.
        if (!controller.signal.aborted) setFailed(asked);
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, vault, asked]);

  const listing = cache.get(vault) ?? (fetched?.vault === vault ? fetched.listing : undefined);
  return {
    ...(listing ?? NOTHING),
    state: listing ? 'listed' : failed === asked ? 'failed' : 'loading',
    retry: () => {
      setTries((n) => n + 1);
    },
  };
}
