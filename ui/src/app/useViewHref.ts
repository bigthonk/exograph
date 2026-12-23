import { useCallback, useState } from 'react';
import { useLocation } from 'react-router';

import type { Feature } from './feature';
import { FEATURES } from './features';
import { selectionAfter } from './selection';

/** The view an address is, such as `/atlas`; not one of the pages below it. */
function viewAt(pathname: string): Feature | undefined {
  const path = pathname.replace(/\/+$/, '');
  return FEATURES.find((feature) => feature.path === path);
}

/**
 * Where the frame's ways to a view lead: the sidebar, the tab bar, the `g` chords and
 * the palette. Given a view's path, its address with what is selected, when the view
 * shows a selection; from the view itself, the bare path, which starts it over. The
 * selection outlives a visit to a view that has none, such as Status. Any other address
 * comes back as it is.
 */
export function useViewHref(): (to: string) => string {
  const { pathname, search } = useLocation();
  const current = viewAt(pathname);
  const [kept, setKept] = useState('');
  const selection = current?.selects
    ? selectionAfter(kept, search, current.selects(new URLSearchParams(search)))
    : kept;
  if (selection !== kept) setKept(selection);
  return useCallback(
    (to) => {
      const view = FEATURES.find((feature) => feature.path === to);
      return view?.selects && view !== current && selection ? `${to}?${selection}` : to;
    },
    [current, selection],
  );
}
