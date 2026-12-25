import { useLayoutEffect, useState } from 'react';

import { trace, visible } from './geometry';
import { useTheme } from '../../theme/theme-context';
import type { Viewport } from '../camera';
import type { ProjectedNote } from './types';

type Point = ProjectedNote['point'];

interface TrailProps {
  source: Point;
  destination: Point | null;
  viewport: Viewport;
}

function Ring({ point, radius, stroke }: { point: Point; radius: number; stroke: string }) {
  return (
    <g>
      <circle cx={point.x} cy={point.y} r={radius} stroke="var(--surface)" strokeWidth="6" />
      <circle cx={point.x} cy={point.y} r={radius} stroke={stroke} />
    </g>
  );
}

function Flight({ source, destination }: { source: Point; destination: Point }) {
  const { reducedMotion } = useTheme();
  const [progress, setProgress] = useState(reducedMotion ? 1 : 0);
  // A change to reduced motion finishes this flight, even if toggled back.
  if (reducedMotion && progress < 1) setProgress(1);
  const running = progress < 1;
  useLayoutEffect(() => {
    if (!running) return;
    const start = performance.now();
    const tick = (now: number) => {
      const t = Math.max(0, Math.min(1, (now - start - 320) / 960));
      setProgress(t * t * (3 - 2 * t));
      if (t < 1) frame = requestAnimationFrame(tick);
    };
    let frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [running]);

  const tip = trace(source, destination, progress);
  return (
    <g>
      <path d={tip.d} fill="none" stroke="var(--surface)" strokeWidth="5" />
      <path d={tip.d} fill="none" stroke="var(--edge-evidence)" strokeWidth="2.5" />
      {progress === 1 && <Ring point={tip} radius={11} stroke="var(--edge-evidence)" />}
      <circle
        data-traveller=""
        cx={tip.x}
        cy={tip.y}
        r="5"
        fill="var(--edge-evidence)"
        stroke="var(--surface)"
        strokeWidth="2"
      />
    </g>
  );
}

export function Trail({ source, destination, viewport }: TrailProps) {
  const showSource = visible(source, viewport);
  const showDestination = destination && visible(destination, viewport);
  if (!showSource && !showDestination) return null;
  // Keep small, distinct marks even for notes at the same projected position.
  const crowded =
    destination && Math.hypot(source.x - destination.x, source.y - destination.y) < 28;
  return (
    <svg
      aria-hidden="true"
      width={viewport.width}
      height={viewport.height}
      className="pointer-events-none absolute top-0 left-0 overflow-hidden"
      fill="none"
      strokeWidth="3"
    >
      {destination && !crowded && <Flight source={source} destination={destination} />}
      {showSource && <Ring point={source} radius={13} stroke="var(--firing)" />}
      {destination && showDestination && (
        <rect
          data-destination=""
          x="-5"
          y="-5"
          width="10"
          height="10"
          transform={`translate(${destination.x} ${destination.y}) rotate(45)`}
          fill="var(--edge-evidence)"
          stroke="var(--surface)"
          strokeWidth="2"
        />
      )}
    </svg>
  );
}
