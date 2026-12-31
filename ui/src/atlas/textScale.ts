// Scale factor of the browser's root font size relative to the 16px default.
// Canvas and SVG maps read this so their drawn labels grow alongside rem CSS text.

import { useEffect, useState } from 'react';

export const BASE_FONT_PX = 16;

export function readTextScale(element: Element = document.documentElement): number {
  const size = Number.parseFloat(getComputedStyle(element).fontSize);
  return Number.isFinite(size) && size > 0 ? size / BASE_FONT_PX : 1;
}

export function useTextScale(): number {
  const [scale, setScale] = useState(() => (typeof document === 'undefined' ? 1 : readTextScale()));
  useEffect(() => {
    const update = () => {
      setScale(readTextScale());
    };
    update();
    const observer = new MutationObserver(update);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['style'] });
    return () => {
      observer.disconnect();
    };
  }, []);
  return scale;
}
