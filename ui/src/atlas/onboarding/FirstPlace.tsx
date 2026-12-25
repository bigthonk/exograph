import type { Overview } from '../data';
import { buildWorld } from '../model';

const MARGIN = 24;

/**
 * The vaults as the empty map lays them out, with an open dashed ring in the one a write
 * goes to. It draws no note: the ring is a place, and the caption beside it says so.
 */
export function FirstPlace({
  vaults,
  destination,
  waiting,
}: {
  vaults: Overview['vaults'];
  destination: string;
  /** A write is on its way there. */
  waiting: boolean;
}) {
  const world = buildWorld(vaults, []);
  const place = world.byId.get(destination);
  if (!place) return null;
  const { minX, minY, maxX, maxY } = world.bounds;
  const box = [minX - MARGIN, minY - MARGIN, maxX - minX + 2 * MARGIN, maxY - minY + 2 * MARGIN];
  return (
    <svg
      aria-hidden="true"
      data-testid="first-place"
      viewBox={box.join(' ')}
      className="h-32 w-full rounded-md border border-map-line bg-map"
    >
      {world.islands.map((island) => (
        <polygon
          key={island.id}
          points={island.coast.map((point) => point.join()).join(' ')}
          vectorEffect="non-scaling-stroke"
          strokeWidth={island === place ? 2 : 1}
          className={`fill-map-ground ${island === place ? 'stroke-map-ink' : 'stroke-map-line'}`}
        />
      ))}
      <circle
        cx={place.inner.cx}
        cy={place.inner.cy}
        r={26}
        vectorEffect="non-scaling-stroke"
        strokeWidth={2}
        strokeDasharray="4 3"
        className={`fill-none stroke-accent ${waiting ? 'motion-safe:animate-pulse' : ''}`}
      />
    </svg>
  );
}
