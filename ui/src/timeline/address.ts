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
  /**
   * Which citation the open source was opened from, kept with this history entry (its
   * state, not its address), so that Back and Forward know it as well.
   */
  from: string | null;
  /**
   * Writes `compare` and `source`, and nothing else. A history entry unless `replace`,
   * which keeps the entry's citation; a new entry has the citation given, or none.
   */
  set: (
    patch: Partial<Pick<AtlasLocation, 'compare' | 'source'>>,
    how?: 'push' | 'replace',
    citation?: string,
  ) => void;
  /**
   * Gives this history entry its citation, with the address as it is: an entry the Atlas
   * wrote (a change of day) has none of its own.
   */
  mark: (citation: string) => void;
}

interface EntryState {
  citation?: string;
}

function citationOf(state: unknown): string | null {
  const citation = (state as EntryState | null)?.citation;
  return typeof citation === 'string' ? citation : null;
}

export function useComparisonAddress(): ComparisonAddress {
  const location = useLocation();
  const { pathname, search } = location;
  const navigate = useNavigate();
  const at = useMemo(() => readAtlasLocation(new URLSearchParams(search)), [search]);
  const from = citationOf(location.state);
  const set = useCallback<ComparisonAddress['set']>(
    (patch, how = 'push', citation) => {
      const next = new URLSearchParams(search);
      for (const key of ['compare', 'source'] as const) {
        const value = patch[key];
        if (value === undefined) continue;
        if (value === null) next.delete(key);
        else next.set(key, value);
      }
      if (next.toString() === new URLSearchParams(search).toString()) return;
      const kept = how === 'replace' ? (from ?? undefined) : citation;
      const entry: EntryState | null = kept === undefined ? null : { citation: kept };
      void navigate(
        { pathname, search: next.toString() },
        { replace: how === 'replace', state: entry },
      );
    },
    [search, navigate, pathname, from],
  );
  const mark = useCallback<ComparisonAddress['mark']>(
    (citation) => {
      const entry: EntryState = { citation };
      void navigate({ pathname, search }, { replace: true, state: entry });
    },
    [navigate, pathname, search],
  );
  // An empty value names no decision, as for the other parameters of the selection.
  const decision = useMemo(() => new URLSearchParams(search).get('decision') || null, [search]);
  return { at, decision, from, set, mark };
}
