import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Camera } from '../camera';
import { cameraStore } from './example/camera-store';
import { JourneyPlayer, REST_MS } from './player';

const BEFORE: Camera = { x: 5, y: 6, zoom: 2 };
/** Each step looks at its own number. */
const target = (step: number): Camera => ({ x: step * 100, y: 0, zoom: 1 });
const FLY = 320;
const DRAW = 480;

function setUp({ moving = true, steps = 4 } = {}) {
  const store = cameraStore(BEFORE);
  const player = new JourneyPlayer(store, () =>
    moving ? { fly: FLY, draw: DRAW } : { fly: 0, draw: 0 },
  );
  player.update({ steps, aim: target }, 0);
  return { store, player };
}
const run = (ms: number) => {
  vi.advanceTimersByTime(ms);
};
/** Time for a flight, a drawing and the frames between. */
const ARRIVE = FLY + DRAW + 100;

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

describe('playing', () => {
  it('starts at the overview, visits every step and stops at the last', () => {
    const { store, player } = setUp();
    player.open(true);
    expect(store.read()).toBe(BEFORE);
    run(FLY / 2);
    expect(store.read()).not.toEqual(target(0));
    run(FLY / 2 + 50);
    expect(store.read()).toEqual(target(0));
    const seen: number[] = [];
    player.subscribe(() => {
      const { step } = player.getProgress();
      if (seen.at(-1) !== step) seen.push(step);
    });
    run(4 * (REST_MS + ARRIVE));
    expect(seen).toEqual([1, 2, 3]);
    expect(store.read()).toEqual(target(3));
    expect(player.getProgress().playing).toBe(false);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('draws a step after the camera has arrived', () => {
    const { player, store } = setUp();
    player.open(false);
    run(ARRIVE);
    player.choose(1);
    expect(player.getShot().drawn).toBe(0);
    run(FLY + 20);
    expect(store.read()).toEqual(target(1));
    expect(player.getShot().drawn).toBeLessThan(0.2);
    run(DRAW / 2);
    expect(player.getShot().drawn).toBeGreaterThan(0.3);
    expect(player.getShot().drawn).toBeLessThan(0.8);
    run(DRAW);
    expect(player.getShot().drawn).toBe(1);
  });

  it('waits when a step is chosen, and goes on from there', () => {
    const { store, player } = setUp();
    player.open(true);
    run(ARRIVE);
    player.choose(2);
    run(10 * REST_MS);
    expect(player.getProgress()).toMatchObject({ step: 2, playing: false });
    expect(store.read()).toEqual(target(2));
    player.play();
    run(REST_MS + ARRIVE);
    expect(player.getProgress().step).toBe(3);
    // From the last step it starts over.
    run(REST_MS + ARRIVE);
    player.play();
    expect(player.getProgress()).toMatchObject({ step: 0, playing: true });
  });
});

describe('interrupted by the person', () => {
  it('stops where they move the map, in a flight or at rest', () => {
    for (const wait of [FLY / 2, ARRIVE]) {
      const { store, player } = setUp();
      player.open(true);
      run(wait);
      const mine = { x: 77, y: 7, zoom: 3 };
      store.drag(mine);
      expect(player.getProgress()).toMatchObject({ playing: false, moved: true });
      expect(player.getShot()).toEqual({ camera: mine, drawn: 1 });
      run(5 * REST_MS);
      expect(store.read()).toBe(mine);
      // Play first returns to the step they left.
      player.play();
      run(ARRIVE);
      expect(store.read()).toEqual(target(0));
      expect(player.getProgress().moved).toBe(false);
    }
  });

  it('keeps their view when the map changes size', () => {
    const { store, player } = setUp();
    player.open(false);
    run(ARRIVE);
    const mine = { x: 77, y: 7, zoom: 3 };
    store.drag(mine);
    player.reframe();
    expect(store.read()).toBe(mine);
  });
});

it('tells of a drag once, however many frames it has', () => {
  const { store, player } = setUp();
  player.open(true);
  run(ARRIVE);
  store.drag({ x: 1, y: 1, zoom: 1 });
  const { ...first } = player.getProgress();
  const same = player.getProgress();
  const drawing = vi.fn();
  player.subscribe(drawing);
  for (let x = 2; x < 20; x++) store.drag({ x, y: 1, zoom: 1 });
  expect(player.getProgress()).toBe(same);
  expect(same).toEqual(first);
  expect(drawing).toHaveBeenCalledTimes(18);
  expect(player.getShot().camera.x).toBe(19);
});

describe('giving the camera back', () => {
  it('flies back to where it was, then says so', () => {
    const { store, player } = setUp();
    player.open(true);
    run(ARRIVE);
    store.drag({ x: 1, y: 1, zoom: 1 });
    const done = vi.fn();
    player.close(done);
    run(FLY / 2);
    expect(done).not.toHaveBeenCalled();
    player.choose(2);
    player.play();
    run(FLY);
    expect(done).toHaveBeenCalledTimes(1);
    expect(store.read()).toEqual(BEFORE);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('is there at once when asked twice', () => {
    const { store, player } = setUp();
    player.open(true);
    run(ARRIVE);
    const done = vi.fn();
    player.close(done);
    run(FLY / 4);
    player.close(done);
    expect(done).toHaveBeenCalledTimes(1);
    expect(store.read()).toEqual(BEFORE);
    run(1000);
    expect(done).toHaveBeenCalledTimes(1);
  });

  it('leaves the map to a person who takes hold of it on the way back', () => {
    const { store, player } = setUp();
    const leave = player.open(true);
    run(ARRIVE);
    const done = vi.fn();
    player.close(done);
    run(FLY / 4);
    const mine = { x: 77, y: 7, zoom: 3 };
    store.drag(mine);
    expect(done).toHaveBeenCalledTimes(1);
    leave();
    run(1000);
    expect(store.read()).toBe(mine);
  });

  it('gives it back when taken away without a goodbye, and not twice', () => {
    const { store, player } = setUp();
    const leave = player.open(true);
    run(FLY / 2);
    leave();
    expect(store.read()).toEqual(BEFORE);
    const later = { x: 9, y: 9, zoom: 1 };
    store.drag(later);
    leave();
    run(1000);
    expect(store.read()).toBe(later);
    expect(player.getProgress().moved).toBe(false);
  });
});

describe('without motion', () => {
  it('jumps, there and back', () => {
    const { store, player } = setUp({ moving: false });
    player.open(false);
    expect(store.read()).toEqual(target(0));
    player.choose(1);
    expect(store.read()).toEqual(target(1));
    expect(player.getShot().drawn).toBe(1);
    const done = vi.fn();
    player.close(done);
    expect(done).toHaveBeenCalledTimes(1);
    expect(store.read()).toEqual(BEFORE);
  });

  it('arrives at once when motion is turned off on the way', () => {
    const { store, player } = setUp();
    player.open(true);
    run(FLY / 2);
    player.reduceMotion(true);
    expect(store.read()).toEqual(target(0));
    run(5 * REST_MS);
    expect(player.getProgress()).toMatchObject({ step: 0, playing: false });
    // From here on every move is a jump, whatever the style sheet says.
    player.choose(1);
    expect(store.read()).toEqual(target(1));
    expect(player.getShot().drawn).toBe(1);
  });
});

describe('when the steps change on the way', () => {
  const moved = { x: -500, y: 0, zoom: 1 };

  it('does not fly on to where a step was', () => {
    const { store, player } = setUp();
    player.open(false);
    run(ARRIVE);
    player.choose(2);
    run(FLY / 2);
    const xs: number[] = [];
    store.watch(() => xs.push(store.read().x));
    player.update({ steps: 4, aim: () => moved }, 2);
    player.reframe();
    run(ARRIVE);
    expect(store.read()).toEqual(moved);
    expect(Math.max(...xs)).toBeLessThan(target(2).x);
  });

  it('stops a flight to what is no longer on the map', () => {
    const { store, player } = setUp();
    player.open(false);
    run(ARRIVE);
    player.choose(2);
    run(FLY / 2);
    const here = store.read();
    player.update({ steps: 4, aim: () => null }, 2);
    player.reframe();
    run(ARRIVE);
    expect(store.read()).toEqual(here);
  });

  it('frames the step again at rest, and moves nothing when it is where it was', () => {
    const { store, player } = setUp();
    player.open(false);
    run(ARRIVE);
    const changed = vi.fn();
    store.watch(changed);
    player.reframe();
    expect(changed).not.toHaveBeenCalled();
    player.update({ steps: 4, aim: () => moved }, 0);
    player.reframe();
    expect(store.read()).toEqual(moved);
  });
});
