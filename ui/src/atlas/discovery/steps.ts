// The steps of the journey and where the camera looks at each. Pure.

import { fitBounds, type Camera, type Viewport } from '../camera';
import type { Bounds } from '../layout';
import { placeOf, stopsOf, type Leg, type Route } from './route';
import type { JourneyMapInput, JourneyPlace } from './types';

/** The map as the person sees it: its size, less what the panel covers. */
export interface View extends Viewport {
  inset: { right: number; bottom: number };
}

export type Step =
  { id: 'overview' } | { id: 'ideas' } | { id: string; leg: Leg; index: number } | { id: 'route' };

/** The overview, the two ideas, each leg, and the whole route if it has several legs. */
export function stepsOf(route: Route | null): Step[] {
  if (!route) return [{ id: 'overview' }];
  return [
    { id: 'overview' },
    { id: 'ideas' },
    ...route.legs.map((leg, index) => ({ id: `leg:${leg.id}`, leg, index })),
    ...(route.legs.length > 1 ? [{ id: 'route' as const }] : []),
  ];
}

/** Room for the names beside the outermost places. */
const MARGIN = 72;
const MAX_ZOOM = 1.6;

/** The camera that shows `bounds` in the part of the map the panel leaves free. */
export function frame(bounds: Bounds, view: View, margin?: number, maxZoom?: number): Camera {
  const { inset } = view;
  const room = {
    width: Math.max(1, view.width - inset.right),
    height: Math.max(1, view.height - inset.bottom),
  };
  const { x, y, zoom } = fitBounds(bounds, room, margin, maxZoom);
  return { x: x + inset.right / 2 / zoom, y: y + inset.bottom / 2 / zoom, zoom };
}

function boundsAround(places: readonly JourneyPlace[], map: JourneyMapInput): Bounds | null {
  const points = places.flatMap((place) => map.locate(place) ?? []);
  if (points.length === 0) return null;
  return {
    minX: Math.min(...points.map((p) => p.x - p.r)),
    minY: Math.min(...points.map((p) => p.y - p.r)),
    maxX: Math.max(...points.map((p) => p.x + p.r)),
    maxY: Math.max(...points.map((p) => p.y + p.r)),
  };
}

/** Where the camera goes for a step, or null to stay: nothing of the step is on the map. */
export function aim(step: Step, route: Route, map: JourneyMapInput, view: View): Camera | null {
  if (step.id === 'overview') return frame(map.bounds, view);
  const places =
    'leg' in step
      ? [step.leg.from, step.leg.to]
      : step.id === 'ideas'
        ? [placeOf(route.from), placeOf(route.to)]
        : stopsOf(route);
  const bounds = boundsAround(places, map);
  return bounds && frame(bounds, view, MARGIN, MAX_ZOOM);
}
