// The comparison's part of the atlas's address: `compare` holds both sides of the pair,
// and `source` the source whose text is open. Only these two are written: every other
// parameter stays as it is, the ones the atlas does not read too
// (design/second-mind/SELECTION.md, section 1), so the vault, the folder, the note, the
// line and the day are kept, and Back or a reload shows the same comparison.

import { useCallback, useMemo } from 'react';
import { useLocation, useNavigate } from 'react-router';

import { readAtlasLocation, type AtlasLocation } from '../atlas/url';

export interface ComparisonAddress {
  /** What the address selects and compares. */
  at: AtlasLocation;
  /**
   * The selection contract's `decision`: the id of the first line of the decision in
   * view. The atlas does not read it; the comparison starts from it when it is there.
   */
  decision: string | null;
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
      const next = new URLSearchParams(search);
      for (const key of ['compare', 'source'] as const) {
        const value = patch[key];
        if (value === undefined) continue;
        if (value === null) next.delete(key);
        else next.set(key, value);
      }
      if (next.toString() === new URLSearchParams(search).toString()) return;
      void navigate({ pathname, search: next.toString() }, { replace: how === 'replace' });
    },
    [search, navigate, pathname],
  );
  const decision = useMemo(() => new URLSearchParams(search).get('decision'), [search]);
  return { at, decision, set };
}
