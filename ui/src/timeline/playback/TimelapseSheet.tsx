// The scrubber's button for the timelapse, and the sheet it opens. The sheet itself is here
// and not in the code that is loaded for it: the page under it rests, and Escape and Close
// work, from the moment it opens.

import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';

import { Button } from '../../components/Button';
import { LoadingState } from '../../components/states';
import { useOverlay } from '../../keyboard/useOverlay';
import type { TimelapseSwitch } from './useTimelapse';

const Timelapse = lazy(() => import('./Timelapse').then((m) => ({ default: m.Timelapse })));

export function TimelapseToggle({ timelapse: { open, start } }: { timelapse: TimelapseSwitch }) {
  const button = useRef<HTMLButtonElement>(null);
  // The sheet closed and took the focus with it: it goes back to what opened the sheet.
  const was = useRef(open);
  useEffect(() => {
    const lost = document.activeElement === null || document.activeElement === document.body;
    if (was.current && !open && lost) button.current?.focus();
    was.current = open;
  }, [open]);
  return (
    <Button ref={button} className="h-8" aria-expanded={open} onClick={start}>
      Timelapse
    </Button>
  );
}

export interface TimelapseSheetProps {
  /** The dates of the map, oldest first. */
  ticks: readonly string[];
  /** The scrubber's own way to a day. */
  onDay: (day: string) => void;
  onClose: () => void;
}

/**
 * The sheet covers what stands above the scrubber, and the scrubber's own rows, which are made
 * inert where they are drawn. The rest of the page rests too: its zoom and pan would move the
 * map under the sheet. The height is null until measured.
 */
function useCover() {
  const ref = useRef<HTMLElement>(null);
  const [height, setHeight] = useState<number | null>(null);
  useLayoutEffect(() => {
    const bar = ref.current?.parentElement;
    const above = bar?.previousElementSibling;
    if (!bar || !(above instanceof HTMLElement)) return;
    const rested = around(bar);
    for (const element of rested) element.setAttribute('inert', '');
    const measure = () => {
      setHeight(above.clientHeight + bar.clientHeight || null);
    };
    measure();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    observer?.observe(above);
    observer?.observe(bar);
    return () => {
      observer?.disconnect();
      for (const element of rested) element.removeAttribute('inert');
    };
  }, []);
  return { ref, height };
}

/** Everything of the page (its `main`) that `element` is not in, but for the page's title. */
function around(element: HTMLElement): Element[] {
  const found: Element[] = [];
  const add = (other: Element) => {
    if (other.tagName === 'H1' || other.hasAttribute('inert')) return;
    if (other.querySelector('h1')) [...other.children].forEach(add);
    else found.push(other);
  };
  let at = element;
  while (at.parentElement && at.tagName !== 'MAIN' && at.parentElement !== document.body) {
    for (const other of at.parentElement.children) if (other !== at) add(other);
    at = at.parentElement;
  }
  return found;
}

export function TimelapseSheet({ ticks, onDay, onClose }: TimelapseSheetProps) {
  const heading = useId();
  const top = useRef<HTMLHeadingElement>(null);
  const { ref, height } = useCover();
  const onTop = useCallback(() => {
    top.current?.focus();
  }, []);
  useEffect(onTop, [onTop]);

  // The map's own keys rest: a zoom or a pan under the sheet would lose the reader's place.
  useOverlay(true);
  const evidence = useRef<(() => void) | null>(null);
  const onEvidence = useCallback((close: (() => void) | null) => {
    evidence.current = close;
  }, []);
  useEffect(() => {
    // A dialog over the sheet, such as the palette, has marked the key as its own by now.
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      if (evidence.current) evidence.current();
      else onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, [onClose]);

  return (
    <section
      ref={ref}
      aria-labelledby={heading}
      style={height === null ? undefined : { height }}
      // A size container, so that the map can take the height there is.
      className="absolute inset-x-0 bottom-0 z-30 flex h-[60vh] flex-col gap-3 overflow-y-auto border-t border-line bg-surface-2 p-4 text-sm wrap-anywhere text-fg [container-type:size]"
    >
      <div className="flex items-center gap-4">
        <h2 id={heading} ref={top} tabIndex={-1} className="text-lg font-semibold text-fg">
          Timelapse
        </h2>
        <Button className="ml-auto h-8 text-sm" aria-label="Close the timelapse" onClick={onClose}>
          Close
        </Button>
      </div>
      <Suspense fallback={<LoadingState label="Opening the timelapse" lines={4} />}>
        <Timelapse ticks={ticks} onDay={onDay} onEvidence={onEvidence} onTop={onTop} />
      </Suspense>
    </section>
  );
}
