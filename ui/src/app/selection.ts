// What is selected, as it goes from one view to another: the note a person chose, the
// decision, line and source in it, and the day they look at. It lives in the address
// under the same names in every view that shows it, so Back restores it, and the frame's
// links hand it on: the note open on the Atlas is the note the Inspector opens
// (docs/ui/DESIGN.md, section 2). A view's own parameters, such as `folder` or `live`,
// stay with the view.

/** The address parameters that are the selection, in the order they are written. */
export const SELECTION_PARAMS = ['vault', 'note', 'decision', 'line', 'source', 'as_of'] as const;

/**
 * The selection after a view that shows it is at `search`, as a query string without
 * its `?`. `chosen` is false where the view has nothing to say about what is selected
 * (the Inspector with no note): then only the day follows the address, and the rest of
 * `kept` stays.
 */
export function selectionAfter(kept: string, search: string, chosen: boolean): string {
  const here = new URLSearchParams(search);
  const from = chosen ? here : new URLSearchParams(kept);
  const next = new URLSearchParams();
  for (const name of SELECTION_PARAMS) {
    const value = (name === 'as_of' ? here : from).get(name);
    if (value) next.set(name, value);
  }
  return next.toString();
}
