// Scale factor of the browser's root font size relative to the 16px default.
// Canvas and SVG maps read this so their drawn labels grow alongside rem CSS text.

import { useSyncExternalStore } from 'react';

export function readTextScale(element: Element = document.documentElement): number {
  const size = Number.parseFloat(getComputedStyle(element).fontSize);
  return size > 0 ? size / 16 : 1;
}

const listeners = new Set<() => void>();
let stop: (() => void) | undefined;
let last = 1;

function notify() {
  const next = readTextScale();
  if (next === last) return;
  last = next;
  for (const fn of listeners) fn();
}

export function subscribeTextScale(listener: () => void): () => void {
  if (typeof document > 'u') return () => {};
  listeners.add(listener);
  if (listeners.size === 1) {
    last = readTextScale();
    const probe = typeof ResizeObserver < 'u' ? document.createElement('span') : null;
    const ro = probe ? new ResizeObserver(notify) : null;
    if (probe && ro) {
      probe.ariaHidden = 'true';
      Object.assign(probe.style, { position: 'fixed', width: '10rem', visibility: 'hidden' });
      document.body.append(probe);
      ro.observe(probe);
    }
    const mo = typeof MutationObserver < 'u' ? new MutationObserver(notify) : null;
    mo?.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['style', 'class'],
    });
    stop = () => {
      ro?.disconnect();
      probe?.remove();
      mo?.disconnect();
    };
  }
  return () => {
    listeners.delete(listener);
    if (!listeners.size) {
      stop?.();
      stop = undefined;
    }
  };
}

export function useTextScale(): number {
  return useSyncExternalStore(subscribeTextScale, readTextScale, () => 1);
}
