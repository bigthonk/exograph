import { useLayoutEffect, useRef, useState } from 'react';

import { liveBackendServed } from '../live/source';

/** The closed trace drawer (src/live): a bar with its border, fixed over the view's end. */
const TRACE_BAR = 41;

/**
 * Keeps a box as tall as the window allows below its top, less the view's padding and the
 * trace bar, so the end of the box is not under that bar. `above` names what the text over the box
 * depends on: when it changes, that text may wrap otherwise, and the box is measured again.
 */
export function useFillHeight(hidden: boolean, above: string | null = null) {
  const ref = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState<number | null>(null);
  useLayoutEffect(() => {
    if (hidden) return;
    const measure = () => {
      const el = ref.current;
      if (!el) return;
      const top = el.getBoundingClientRect().top + (el.closest('main')?.scrollTop ?? 0);
      const bottom = window.innerHeight - (liveBackendServed() ? TRACE_BAR : 0);
      const padding = window.innerWidth >= 768 ? 24 : 16;
      setHeight(Math.max(420, Math.floor(bottom - top - padding)));
    };
    measure();
    window.addEventListener('resize', measure);
    return () => {
      window.removeEventListener('resize', measure);
    };
  }, [hidden, above]);
  return { ref, height };
}
