// What explains a selection, drawn once the selection rests. A large panel drawn in the
// same frame holds back the mark that answers the key (spec 12: 100 ms), and one drawn
// for every line passed on the way holds back the next key's, and asks the server about
// lines nobody stopped at.

import { memo, startTransition, useEffect, useState, type ReactNode } from 'react';

/** How long a selection stays, from its paint, before it is explained. As Search waits. */
export const REST_MS = 120;

/** Its children as they were, for as long as `still`. */
const Still = memo(
  ({ children }: { still: boolean; children: ReactNode }) => children,
  (_, next) => next.still,
);
Still.displayName = 'Still';

/**
 * Its children, but when `about` changes they stay as they were until the page has
 * painted the change and it has stayed for `REST_MS`. An input comes before the drawing.
 * With nothing selected (`undefined`) nothing is held back: what was explained is gone.
 */
export function AtRest({ about, children }: { about: string | undefined; children: ReactNode }) {
  const [shown, setShown] = useState(about);
  useEffect(() => {
    if (about === shown) return;
    let timer: number | undefined;
    const frame = requestAnimationFrame(() => {
      timer = window.setTimeout(() => {
        startTransition(() => {
          setShown(about);
        });
      }, REST_MS);
    });
    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(timer);
    };
  }, [about, shown]);
  return <Still still={about !== undefined && about !== shown}>{children}</Still>;
}
