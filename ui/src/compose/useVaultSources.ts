// The source picker lists only the target vault's `sources/` (design spec 8.4). They come
// from `GET /api/graph?vault=<id>`, whose first page names the vault's sources; that is a
// browse call, outside the write session. Without an answer the person types a title.
// The same page names the vault's first notes, which quick capture suggests as topics.

import { useEffect, useState } from 'react';

import type { Session } from '../api/generated';
import { useApi, useReadySession } from '../app/session-context';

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

/** A later sign-in in the same tab must not inherit topic and source titles. */
let cache = new WeakMap<Session, Map<string, VaultListing>>();

/** Forgets fetched sources (tests). */
export function forgetVaultSources() {
  cache = new WeakMap();
}

export function useVaultSources(vault: string): VaultSource[] {
  return useVaultListing(vault).sources;
}

export function useVaultListing(
  vault: string,
): VaultListing & { state: ListingState; retry: () => void } {
  const api = useApi();
  const session = useReadySession();
  const [, setFetched] = useState(0);
  const [tries, setTries] = useState(0);
  const [failed, setFailed] = useState<string | null>(null);
  const asked = JSON.stringify([vault, tries]);
  const readable = session.vaults.read.includes(vault);

  useEffect(() => {
    if (!readable || cache.get(session)?.has(vault)) return;
    const controller = new AbortController();
    api.get('graph', { vault }, { signal: controller.signal }).then(
      (graph) => {
        const found = graph.vaults.find((v) => v.id === vault);
        const listing: VaultListing = {
          sources: (found?.sources ?? []).map((s) => ({ path: s.path, title: s.title })),
          titles: (found?.folders ?? []).flatMap((f) => f.notes.map((n) => n.title)),
        };
        if (controller.signal.aborted) return;
        const byVault = cache.get(session) ?? new Map<string, VaultListing>();
        cache.set(session, byVault.set(vault, listing));
        setFetched((n) => n + 1);
      },
      () => {
        // No list: the composer's field still takes a typed title, which the server checks.
        if (!controller.signal.aborted) setFailed(asked);
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, session, vault, asked, readable]);

  const listing = readable ? cache.get(session)?.get(vault) : undefined;
  return {
    ...(listing ?? NOTHING),
    state: listing ? 'listed' : !readable || failed === asked ? 'failed' : 'loading',
    retry: () => {
      setTries((n) => n + 1);
    },
  };
}
