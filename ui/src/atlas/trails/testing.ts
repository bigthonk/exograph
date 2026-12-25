// A clock the tests move by hand: a frame runs only when they say so.

import { WRITE } from './example/session';
import { trailPulse, trailStep } from './step';
import type { TrailClock, TrailSource, TrailStep } from './types';
import type { LiveEvent } from '../../live/types';

export function handClock() {
  let time = 1000;
  const waiting = new Set<() => void>();
  const clock: TrailClock = {
    now: () => time,
    onFrame: (run) => {
      waiting.add(run);
      return () => {
        waiting.delete(run);
      };
    },
  };
  return {
    clock,
    /** Moves the time on, then runs what waits for the next frame. */
    pass: (ms: number) => {
      time += ms;
      const due = [...waiting];
      waiting.clear();
      for (const run of due) run();
    },
    /** How many callbacks wait for a frame: none once nothing moves. */
    waiting: () => waiting.size,
  };
}

/** The step of an event at a time. */
export function stepOf(event: LiveEvent, at = 0, id = 's', source: TrailSource = 'live') {
  const pulse = trailPulse(event);
  if (!pulse) throw new Error('the event shows nothing');
  return trailStep(id, source, at, event, pulse);
}

export function evidenceOf(places: TrailStep['pulse']['places'], at = 0): TrailStep {
  const from = { vault: WRITE.write?.vault ?? '', note: WRITE.write?.note ?? '' };
  return trailStep('e', 'live', at, WRITE, { kind: 'evidence', places, from });
}
