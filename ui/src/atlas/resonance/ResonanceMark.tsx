// The mark of a reinforced claim: a dot, and one ring for each separate origin.

import { useTheme } from '../../theme/theme-context';
import type { Resonance } from './classify';
import './resonance.css';
import { RING, type Arrival } from './useArrival';
import { headline } from './words';

/** More origins than this look the same: the words give the number. */
const MOST_RINGS = 4;

export function ResonanceMark({
  resonance,
  arrival,
  size = 24,
  decorative = false,
}: {
  resonance: Resonance;
  /** From `useArrival`: spreads the ink while it plays. Without it the mark is still. */
  arrival?: Arrival | undefined;
  size?: number;
  /** The words stand beside it. */
  decorative?: boolean;
}) {
  const { reducedMotion } = useTheme();
  const { reinforced, origins } = resonance;
  const rings = reinforced ? Math.min(origins.length, MOST_RINGS) : 0;
  const playing = reinforced && (arrival?.playing ?? false);
  // New rings are heavier for as long as the ink moves, which also shows without motion.
  const came = new Set(playing ? arrival?.origins.map(({ key }) => key) : []);
  const fresh = origins.filter(({ key }) => came.has(key)).length;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      className="shrink-0 overflow-visible text-fg"
      fill="none"
      stroke="currentColor"
      focusable="false"
      data-rings={rings}
      {...(decorative
        ? { 'aria-hidden': true }
        : { role: 'img', 'aria-label': headline(resonance) })}
    >
      {playing && !reducedMotion ? (
        <g key={arrival?.id} data-ink="moving" pointerEvents="none">
          {Array.from({ length: RING.count }, (_, i) => (
            <circle
              key={i}
              className="resonance-ink"
              cx="12"
              cy="12"
              r="22"
              strokeWidth="0.9"
              style={{ animationDuration: `${RING.ms}ms`, animationDelay: `${RING.gap * i}ms` }}
            />
          ))}
        </g>
      ) : null}
      <circle
        cx="12"
        cy="12"
        r="1.8"
        strokeWidth="1"
        fill={origins.length > 0 ? 'currentColor' : 'none'}
      />
      {Array.from({ length: rings }, (_, i) => (
        <circle
          key={i}
          cx="12"
          cy="12"
          r={4.4 + i * 2.2}
          strokeWidth={i >= rings - fresh ? 1.4 : 0.7}
          data-fresh={i >= rings - fresh || undefined}
        />
      ))}
    </svg>
  );
}
