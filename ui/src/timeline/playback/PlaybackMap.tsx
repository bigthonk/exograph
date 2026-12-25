// The map of one moment, painted (./paint) in the page's ink. The view is of the whole range from the first day to the last, so it never moves.

import { useLayoutEffect, useRef, useState } from 'react';

import type { Bounds } from '../../atlas/layout';
import { readInk } from '../../recap/player/draw';
import { overviewOf, paint } from './paint';
import type { Picture } from './stage';

export function PlaybackMap({
  picture,
  bounds,
  label,
}: {
  picture: Picture;
  bounds: Bounds;
  label: string;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  // Counts changes of theme: the canvas reads its two colours from the page.
  const [theme, setTheme] = useState(0);

  useLayoutEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const measure = () => {
      setSize({ width: canvas.clientWidth, height: canvas.clientHeight });
    };
    measure();
    // jsdom, where the tests run, has none.
    const resized = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    resized?.observe(canvas);
    const themed = new MutationObserver(() => {
      setTheme((n) => n + 1);
    });
    themed.observe(document.documentElement, { attributeFilter: ['data-theme'] });
    return () => {
      resized?.disconnect();
      themed.disconnect();
    };
  }, []);

  useLayoutEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx || size.width === 0 || size.height === 0) return;
    const dpr = window.devicePixelRatio || 1;
    const width = Math.round(size.width * dpr);
    const height = Math.round(size.height * dpr);
    // Setting a size, even the same one, throws the drawing away.
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    paint(ctx, picture, overviewOf(bounds, size), size, dpr, readInk(canvas));
  }, [picture, bounds, size, theme]);

  return (
    <canvas
      ref={ref}
      role="img"
      aria-label={label}
      className="block h-[max(11rem,calc(100cqh-17.5rem))] w-full"
    />
  );
}
