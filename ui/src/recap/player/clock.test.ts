import { describe, expect, it } from 'vitest';

import { RecapClock } from './clock';

/** A ticker driven by hand: `pass` lets time go by and gives one frame. */
function byHand() {
  let now = 1_000;
  let waiting: (() => void) | null = null;
  return {
    ticker: {
      now: () => now,
      request: (tick: () => void) => {
        waiting = tick;
        return 1;
      },
      cancel: () => {
        waiting = null;
      },
    },
    pass: (ms: number) => {
      now += ms;
      const tick = waiting;
      waiting = null;
      tick?.();
    },
    /** Time that passes between two frames. */
    wait: (ms: number) => {
      now += ms;
    },
    idle: () => waiting === null,
  };
}

function clockOf(duration: number, ms = 0) {
  const hand = byHand();
  return { ...hand, clock: new RecapClock(duration, ms, hand.ticker) };
}

describe('the clock', () => {
  it('waits to be played, moves with the time passed, and holds while paused', () => {
    const { clock, pass, idle } = clockOf(1_000);
    expect(clock.getSnapshot()).toEqual({ ms: 0, playing: false, speed: 1 });
    clock.play();
    pass(16);
    pass(20);
    expect(clock.getSnapshot().ms).toBe(36);
    clock.pause();
    expect(idle()).toBe(true);
    pass(500);
    expect(clock.getSnapshot()).toMatchObject({ ms: 36, playing: false });
    clock.play();
    pass(10);
    expect(clock.getSnapshot().ms).toBe(46);
  });

  it('plays at the speed chosen, also when chosen on the way', () => {
    const { clock, pass } = clockOf(1_000);
    clock.play();
    clock.setSpeed(2);
    pass(50);
    expect(clock.getSnapshot().ms).toBe(100);
    clock.setSpeed(0.5);
    pass(50);
    expect(clock.getSnapshot().ms).toBe(125);
  });

  it('stops at the end, and plays again from the beginning', () => {
    const { clock, pass, idle } = clockOf(100, 90);
    clock.play();
    pass(50);
    expect(clock.getSnapshot()).toMatchObject({ ms: 100, playing: false });
    expect(idle()).toBe(true);
    clock.play();
    expect(clock.getSnapshot()).toMatchObject({ ms: 0, playing: true });
  });

  it('seeks both ways within the recap, and goes on from there', () => {
    const { clock, pass } = clockOf(1_000);
    clock.play();
    clock.seek(700);
    clock.seek(200);
    pass(10);
    expect(clock.getSnapshot()).toMatchObject({ ms: 210, playing: true });
    clock.seek(-5);
    expect(clock.getSnapshot().ms).toBe(0);
    clock.seek(5_000);
    expect(clock.getSnapshot()).toMatchObject({ ms: 1_000, playing: false });
    clock.restart();
    expect(clock.getSnapshot()).toMatchObject({ ms: 0, playing: true });
  });

  it('counts from the moment of a seek, not from the frame before it', () => {
    const { clock, pass, wait } = clockOf(1_000);
    clock.play();
    wait(60);
    clock.restart();
    pass(10);
    expect(clock.getSnapshot().ms).toBe(10);
  });

  it('does not leap over the time a hidden tab gave it no frames', () => {
    const { clock, pass } = clockOf(15_000);
    clock.play();
    pass(60_000);
    expect(clock.getSnapshot().ms).toBe(100);
  });

  it('says once that it has ended', () => {
    const { clock, pass } = clockOf(100, 90);
    clock.play();
    const heard: unknown[] = [];
    clock.subscribe(() => heard.push(clock.getSnapshot()));
    pass(20);
    expect(heard).toEqual([{ ms: 100, playing: false, speed: 1 }]);
  });

  it('has nothing to play in an empty recap', () => {
    const { clock, idle } = clockOf(0);
    clock.play();
    expect(idle()).toBe(true);
    expect(clock.getSnapshot().playing).toBe(false);
  });

  it('tells its listeners until they leave', () => {
    const { clock } = clockOf(100);
    let heard = 0;
    const leave = clock.subscribe(() => (heard += 1));
    clock.seek(10);
    leave();
    clock.seek(20);
    expect(heard).toBe(1);
  });
});
