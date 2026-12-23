// The comparison's part of the atlas's address: `compare` holds both sides of the pair,
// and `source` the source whose text is open. Both are written with the rest of the
// address as the atlas writes it (src/atlas/url.ts), so the vault, the folder, the note,
// the line and the day stay as they are, and Back or a reload shows the same comparison.

import { useCallback, useMemo } from 'react';
import { useLocation, useNavigate } from 'react-router';

import { atlasSearch, readAtlasLocation, type AtlasLocation } from '../atlas/url';

export interface ComparisonAddress {
  /** What the address selects and compares. */
  at: AtlasLocation;
  /** Writes `compare` and `source`, and nothing else. A history entry unless `replace`. */
  set: (
    patch: Partial<Pick<AtlasLocation, 'compare' | 'source'>>,
    how?: 'push' | 'replace',
  ) => void;
}

export function useComparisonAddress(): ComparisonAddress {
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  const at = useMemo(() => readAtlasLocation(new URLSearchParams(search)), [search]);
  const set = useCallback<ComparisonAddress['set']>(
    (patch, how = 'push') => {
      const next = atlasSearch({ ...at, ...patch });
      if (next === atlasSearch(at)) return;
      void navigate({ pathname, search: next }, { replace: how === 'replace' });
    },
    [at, navigate, pathname],
  );
  return { at, set };
}
