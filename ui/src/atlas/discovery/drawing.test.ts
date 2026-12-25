import { describe, expect, it } from 'vitest';

import { worldToScreen } from '../camera';
import { linked, long, map, mixed, access } from './example/testing';
import { arrowhead, curveBetween, placeNames } from './geometry';
import { placeOf, planRoute, stopsOf } from './route';
import { aim, stepsOf, type View } from './steps';
import type { JourneyPlace } from './types';

const VIEWS: View[] = [
  { width: 1200, height: 700, inset: { right: 332, bottom: 0 } },
  { width: 360, height: 640, inset: { right: 0, bottom: 332 } },
];

describe('the steps', () => {
  it('are the overview, the two ideas, each leg and the whole route', () => {
    const route = planRoute(mixed, access);
    expect(stepsOf(route).map((s) => ('leg' in s ? s.leg.status : s.id))).toEqual([
      'overview',
      'ideas',
      'established',
      'unconfirmed',
      'gap',
      'route',
    ]);
    expect(stepsOf(null).map((s) => s.id)).toEqual(['overview']);
  });

  it('show all they are about in the part of the map the panel leaves free', () => {
    for (const suggestion of [mixed, linked, long]) {
      const route = planRoute(suggestion, access);
      if (!route) throw new Error('no route');
      for (const view of VIEWS) {
        for (const step of stepsOf(route)) {
          const places: JourneyPlace[] =
            'leg' in step
              ? [step.leg.from, step.leg.to]
              : step.id === 'ideas'
                ? [placeOf(route.from), placeOf(route.to)]
                : step.id === 'route'
                  ? stopsOf(route)
                  : [];
          const camera = aim(step, route, map, view);
          if (!camera) throw new Error('nowhere to look');
          for (const place of places) {
            const point = map.locate(place);
            if (!point) throw new Error(`${place.title} is not on the map`);
            const { x, y } = worldToScreen(camera, view, point.x, point.y);
            expect(x).toBeGreaterThan(0);
            expect(y).toBeGreaterThan(0);
            expect(x).toBeLessThan(view.width - view.inset.right);
            expect(y).toBeLessThan(view.height - view.inset.bottom);
          }
        }
      }
    }
  });

  it('stay where they are when nothing of them is on the map', () => {
    const route = planRoute(mixed, access);
    if (!route) throw new Error('no route');
    const nowhere = { ...map, locate: () => null };
    const [overview, ideas] = stepsOf(route);
    if (!overview || !ideas) throw new Error('no steps');
    const view = VIEWS[0] ?? { width: 1, height: 1, inset: { right: 0, bottom: 0 } };
    expect(aim(overview, route, nowhere, view)).not.toBeNull();
    expect(aim(ideas, route, nowhere, view)).toBeNull();
  });
});

describe('the shapes', () => {
  const a = { x: 0, y: 0, r: 10 };

  it('run from rim to rim, with the arrow pointing at the place', () => {
    const curve = curveBetween(a, { x: 200, y: 0, r: 20 });
    expect(Math.hypot(curve.start.x, curve.start.y)).toBeCloseTo(14);
    expect(Math.hypot(curve.end.x - 200, curve.end.y)).toBeCloseTo(24);
    expect(Math.cos(curve.end.angle)).toBeGreaterThan(0.9);
    expect(Math.cos(curve.start.angle)).toBeLessThan(-0.9);
    expect(arrowhead({ x: 5, y: 5, angle: 0 })).toMatch(/^M5 5 L/);
  });

  it('loop where two places are drawn at one point, so the step is still seen', () => {
    const curve = curveBetween(a, { ...a });
    expect(curve.d).toContain('C');
    expect(curve.mid.y).toBeLessThan(-20);
    expect(curve.start.x).not.toBe(curve.end.x);
  });

  it('keep names off each other and off the marks', () => {
    const view = { width: 800, height: 600 };
    const name = (x: number, y: number) => ({
      title: 'Queue limits',
      point: { x, y, r: 5 },
      needed: false,
    });
    const near = [0, 1, 2, 3, 4].map((i) => name(300 + i, 300));
    const spots = placeNames([...near, name(700, 300)], [], view);
    expect(spots).toEqual([
      { x: 300, y: 313 },
      { x: 301, y: 263 },
      { x: 235, y: 288 },
      { x: 370, y: 288 },
      null,
      { x: 700, y: 313 },
    ]);
    // A needed name is always given, and a mark is kept clear of.
    expect(
      placeNames(
        near.map((n) => ({ ...n, needed: true })),
        [],
        view,
      ),
    ).not.toContain(null);
    expect(placeNames([name(300, 300)], [{ x: 300, y: 320, r: 5 }], view)[0]?.y).toBe(263);
    // At the edge of the map, or of what the panel leaves of it, a name stays inside.
    expect(placeNames([name(2, 300)], [], view)[0]?.x).toBe(54);
    expect(placeNames([name(300, 595)], [], view)[0]?.y).toBe(558);
    expect(
      placeNames([{ ...name(300, 5), needed: true }], [], { width: 800, height: 30 })[0],
    ).toEqual({
      x: 300,
      y: 6,
    });
  });
});
