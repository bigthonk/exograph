// What explains a selection, drawn once the selection rests. A large panel drawn in the
// same frame holds back the mark that answers the key (spec 12: 100 ms), and one drawn
// for every line passed on the way holds back the next key's, and asks the server about
// lines nobody stopped at.

import {
  memo,
  startTransition,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { flushSync } from 'react-dom';

/** How long a selection stays, from its paint, before it is explained. As Search waits. */
export const REST_MS = 120;

/** The keys that only move or clear a selection. Any other key may act on what it means. */
const MOVES = new Set(['j', 'k', 'ArrowDown', 'ArrowUp', 'Home', 'End', 'Escape']);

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
 *
 * Children held back are about the selection before, so from the commit that changes it
 * they are inert: no focus, no click, nothing for a screen reader. A person who does more
 * than move does not wait: any other key, or the pointer or the focus being here, draws
 * the new children first.
 */
export function AtRest({
  about,
  onShown,
  status,
  children,
}: {
  about: string | undefined;
  /** Called whenever the settled selection changes. */
  onShown?: ((shown: string | undefined) => void) | undefined;
  /** Shown immediately. Entering the status also brings the controls below it up to date. */
  status: ReactNode;
  children: ReactNode;
}) {
  const [shown, setShown] = useState(about);
  const held = about !== undefined && about !== shown;
  const box = useRef<HTMLDivElement>(null);
  const pointed = useRef(false);

  useEffect(() => {
    onShown?.(shown);
  }, [onShown, shown]);

  const showNow = () => {
    if (!held) return;
    flushSync(() => {
      setShown(about);
    });
  };

  // Before the paint, so the focus is never lost to an inert panel, nor a click.
  useLayoutEffect(() => {
    if (held && (pointed.current || box.current?.contains(document.activeElement))) setShown(about);
  }, [held, about]);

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

  // Ahead of the key's own work: Tab then moves into the new children, not past the old.
  useLayoutEffect(() => {
    if (!held) return;
    const onKey = (event: KeyboardEvent) => {
      const plain = !event.altKey && !event.ctrlKey && !event.metaKey;
      if (plain && MOVES.has(event.key)) return;
      flushSync(() => {
        setShown(about);
      });
    };
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('keydown', onKey, true);
    };
  }, [held, about]);

  return (
    <div
      ref={box}
      onPointerEnter={() => {
        pointed.current = true;
        showNow();
      }}
      onPointerLeave={() => {
        pointed.current = false;
      }}
    >
      {status}
      <div inert={held}>
        <Still still={held}>{children}</Still>
      </div>
    </div>
  );
}
