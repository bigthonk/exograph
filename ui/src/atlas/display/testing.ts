// What the display's tests share: canvases that remember what is on them, a page that can
// be hidden or lose the focus, and a private source the test drives.

import { vi } from 'vitest';

import type { DisplayFrame, DisplaySink, PrivateSource } from './types';

interface Paper {
  /** The circles on the canvas now: a full fill or clear takes the old ones away. */
  arcs: Array<{ x: number; y: number; r: number }>;
  /** The curves on it now: where each bends. */
  curves: Array<{ x: number; y: number }>;
  /** How often it was painted afresh. */
  paints: number;
}

/** Every canvas draws on paper the test can read. */
export function paperCanvases() {
  const papers = new Map<HTMLCanvasElement, Paper>();
  const paper = (canvas: HTMLCanvasElement) => {
    let found = papers.get(canvas);
    if (!found) papers.set(canvas, (found = { arcs: [], curves: [], paints: 0 }));
    return found;
  };
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(function (
    this: HTMLCanvasElement,
  ) {
    const on = paper(this);
    const fresh = () => {
      on.arcs = [];
      on.curves = [];
      on.paints += 1;
    };
    const nothing = () => undefined;
    return {
      setTransform: nothing,
      beginPath: nothing,
      moveTo: nothing,
      stroke: nothing,
      fill: nothing,
      fillRect: fresh,
      clearRect: fresh,
      arc: (x: number, y: number, r: number) => on.arcs.push({ x, y, r }),
      quadraticCurveTo: (x: number, y: number) => on.curves.push({ x, y }),
    } as unknown as CanvasRenderingContext2D;
  });
  return { paper };
}

/** The page's visibility and focus, as the browser would report them. */
export function fakePage() {
  let visibility: DocumentVisibilityState = 'visible';
  let focused = true;
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  vi.spyOn(document, 'hasFocus').mockImplementation(() => focused);
  return {
    hide: () => {
      visibility = 'hidden';
      document.dispatchEvent(new Event('visibilitychange'));
    },
    show: () => {
      visibility = 'visible';
      document.dispatchEvent(new Event('visibilitychange'));
    },
    blur: () => {
      focused = false;
      window.dispatchEvent(new Event('blur'));
    },
    focus: () => {
      focused = true;
      window.dispatchEvent(new Event('focus'));
    },
  };
}

export const SIZE = { width: 1600, height: 900 };

/** jsdom lays nothing out: every element has this size. */
export function fakeSize() {
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(SIZE.width);
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(SIZE.height);
}

/** Five notes in a row, the first four linked. The ids stand for text that must not leak. */
export const FRAME: DisplayFrame = {
  nodes: [0, 1, 2, 3, 4].map((i) => ({ id: `secret-${i}`, x: i * 100, y: 0, r: 10 })),
  links: [0, 1, 2].map((i) => ({ from: `secret-${i}`, to: `secret-${i + 1}` })),
};

export function drivenSource(viewer = 'person:alex') {
  const opened: Array<{ sink: DisplaySink; signal: AbortSignal }> = [];
  const source: PrivateSource = {
    viewer,
    open: vi.fn((sink: DisplaySink, signal: AbortSignal) => {
      opened.push({ sink, signal });
    }),
  };
  return {
    source,
    opened,
    get last() {
      const last = opened[opened.length - 1];
      if (!last) throw new Error('the source was not opened');
      return last;
    },
  };
}
