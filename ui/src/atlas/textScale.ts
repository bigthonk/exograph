// Scale factor of the browser's root font size relative to the 16px default.
// Canvas and SVG maps read this so their drawn labels grow alongside rem CSS text.

import { useEffect, useState } from 'react';

export const BASE_FONT_PX = 16;

export function readTextScale(element: Element = document.documentElement): number {
  const size = Number.parseFloat(getComputedStyle(element).fontSize);
  return Number.isFinite(size) && size > 0 ? size / BASE_FONT_PX : 1;
}

const listeners = new Set<() => void>();
let teardown: (() => void) | null = null;
let lastScale = 1;

function checkScale() {
  const next = readTextScale();
  if (next === lastScale) return;
  lastScale = next;
  for (const listener of listeners) listener();
}

function startObserving(): () => void {
  lastScale = readTextScale();
  const cleanups: Array<() => void> = [];
  if (typeof ResizeObserver !== 'undefined') {
    // A hidden rem-sized probe detects browser default font-size changes even when no
    // attribute or inline style on <html> changes.
    const probe = document.createElement('span');
    probe.setAttribute('aria-hidden', 'true');
    probe.style.position = 'fixed';
    probe.style.width = '10rem';
    probe.style.height = '0';
    probe.style.visibility = 'hidden';
    probe.style.pointerEvents = 'none';
    document.body.append(probe);
    const resize = new ResizeObserver(checkScale);
    resize.observe(probe);
    cleanups.push(() => {
      resize.disconnect();
      probe.remove();
    });
  }
  if (typeof MutationObserver !== 'undefined') {
    const mutation = new MutationObserver(checkScale);
    mutation.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['style', 'class'],
    });
    cleanups.push(() => {
      mutation.disconnect();
    });
  }
  return () => {
    for (const cleanup of cleanups) cleanup();
  };
}

export function subscribeTextScale(listener: () => void): () => void {
  if (typeof document === 'undefined') return () => {};
  listeners.add(listener);
  if (listeners.size === 1) teardown = startObserving();
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) {
      teardown?.();
      teardown = null;
    }
  };
}

export function useTextScale(): number {
  const [scale, setScale] = useState(() => (typeof document === 'undefined' ? 1 : readTextScale()));
  useEffect(() => {
    const update = () => {
      setScale(readTextScale());
    };
    update();
    return subscribeTextScale(update);
  }, []);
  return scale;
}
