import { useCallback, useState } from 'react';
import { useLocation, useMatches } from 'react-router';

import { FEATURES } from './features';
import { selectionAfter } from './selection';

/**
 * Where the frame's ways to a view lead: the sidebar, the tab bar, the `g` chords and
 * the palette. Given a view's path, its address with what is selected, when the view
 * shows a selection; from the view itself, the bare path, which clears its address. The
 * selection outlives a visit to a view that has none, such as Status. Any other address
 * comes back as it is.
 */
export function useViewHref(): (to: string) => string {
  const { search } = useLocation();
  // The view the router opened, at its own path: a page below it, such as the Atlas's
  // synthetic fixture, shows something else and has no part in the selection.
  const open = useMatches().at(-1);
  const current = FEATURES.find((feature) => feature.id === open?.id && !open.params['*']);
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
