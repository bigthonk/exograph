// Plays the journey, outside React like the atlas engine: it borrows the map's camera,
// flies it from step to step, draws each leg, and gives the camera back. Any move of the
// person's own stops it where it is.

import { interpolate, type Camera } from '../camera';
import type { CameraPort } from './types';

/**
 * How long a step rests before the next one when the journey plays by itself. Each step
 * is announced, and the page announces at most once every two seconds (design spec 11).
 */
export const REST_MS = 2600;

/** What the player needs to know of a step: where to look, or null to stay. */
export type Aim = (step: number) => Camera | null;

export interface Progress {
  step: number;
  playing: boolean;
  /** The person moved the map since the last step was chosen. */
  moved: boolean;
  /** On the way back to where the person was. */
  closing: boolean;
}

/** What changes with each frame, kept apart so that only the drawing follows it. */
export interface Shot {
  camera: Camera;
  /** How much of the current step is drawn, 0 to 1. */
  drawn: number;
}

interface Script {
  steps: number;
  aim: Aim;
}

export interface Durations {
  fly: number;
  draw: number;
}

function sameCamera(a: Camera, b: Camera): boolean {
  return a.x === b.x && a.y === b.y && a.zoom === b.zoom;
}

const START: Progress = { step: 0, playing: false, moved: false, closing: false };

export class JourneyPlayer {
  private readonly port: CameraPort;
  private readonly durations: () => Durations;
  /** Motion is turned off: every move is a jump. */
  private reduced = false;
  private script: Script = { steps: 1, aim: () => null };
  private progress = START;
  private shot: Shot;
  private readonly listeners = new Set<() => void>();
  /** Where the map was before the journey. Null while there is nothing to give back. */
  private previous: Camera | null = null;
  private unsubscribe: (() => void) | null = null;
  private sending = false;
  private frame = 0;
  private flight: { from: Camera; to: Camera; start: number; ms: number } | null = null;
  private drawing: { start: number; ms: number } | null = null;
  private restSince: number | null = null;
  private done: (() => void) | null = null;

  constructor(port: CameraPort, durations: () => Durations) {
    this.port = port;
    this.durations = durations;
    this.shot = { camera: port.read(), drawn: 1 };
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  getProgress = () => this.progress;
  getShot = () => this.shot;

  /** Borrows the camera and starts at the overview. Returns the call that gives it back. */
  open(playing: boolean): () => void {
    const previous = this.port.read();
    this.previous = previous;
    this.shot = { camera: previous, drawn: 1 };
    this.unsubscribe = this.port.subscribe((camera) => {
      if (!this.sending) this.interrupted(camera);
    });
    this.progress = START;
    this.go(0);
    this.set({ playing });
    this.schedule();
    return () => {
      this.release();
    };
  }

  /** New steps, or the same ones looked at otherwise. `step` is where the journey now is. */
  update(script: Script, step: number) {
    this.script = script;
    const next = Math.min(Math.max(0, step), script.steps - 1);
    if (next !== this.progress.step) this.set({ step: next });
  }

  /**
   * The steps, the map or its size changed: the camera goes to where the step in view is
   * now, never on to where it was. A person who moved the map keeps their view.
   */
  reframe() {
    if (!this.previous || this.progress.moved || this.progress.closing) return;
    const to = this.script.aim(this.progress.step);
    if (!to) this.flight = null;
    else if (!this.flight) {
      if (!sameCamera(to, this.shot.camera)) this.send(to, this.shot.drawn);
    } else if (!sameCamera(to, this.flight.to)) this.fly(to, this.flight.ms);
  }

  /** The person chose a step: the journey goes there and waits. */
  choose(step: number) {
    if (this.progress.closing) return;
    this.set({ playing: false });
    this.go(step);
  }

  play() {
    if (this.progress.closing) return;
    const { step, moved } = this.progress;
    this.set({ playing: true });
    // From the last step it starts over. After a pan it first returns to its step.
    if (step >= this.script.steps - 1) this.go(0);
    else if (moved) this.go(step);
    this.restSince = null;
    this.schedule();
  }

  pause() {
    if (this.progress.playing) this.set({ playing: false });
  }

  /** Turned off, whatever is moving arrives, and nothing starts by itself. */
  reduceMotion(reduced: boolean) {
    this.reduced = reduced;
    if (!reduced) return;
    this.pause();
    if (this.progress.closing) this.finish();
    else {
      if (this.flight) this.send(this.flight.to, 1);
      else if (this.drawing) this.send(this.shot.camera, 1);
      this.flight = null;
      this.drawing = null;
    }
  }

  /** Flies back to where the person was, then calls `done`. Asked again, it is there at once. */
  close(done: () => void) {
    if (this.progress.closing) {
      this.finish();
      return;
    }
    this.done = done;
    this.set({ playing: false, closing: true });
    this.drawing = null;
    const { fly } = this.times();
    if (!this.previous || fly <= 0) this.finish();
    else this.fly(this.previous, fly);
  }

  private times(): Durations {
    return this.reduced ? { fly: 0, draw: 0 } : this.durations();
  }

  private set(change: Partial<Progress>) {
    const { progress } = this;
    // A drag reports every frame. Only what is new in it is told on.
    if (Object.entries(change).every(([key, value]) => progress[key as keyof Progress] === value))
      return;
    this.progress = { ...this.progress, ...change };
    this.emit();
  }

  private emit() {
    for (const listener of this.listeners) listener();
  }

  private send(camera: Camera, drawn: number) {
    const moves = camera !== this.shot.camera;
    this.shot = { camera, drawn };
    if (moves) {
      this.sending = true;
      try {
        this.port.move(camera);
      } finally {
        this.sending = false;
      }
    }
    this.emit();
  }

  private go(step: number) {
    const next = Math.min(Math.max(0, step), this.script.steps - 1);
    const forward = next > this.progress.step;
    const { fly, draw } = this.times();
    this.set({ step: next, moved: false });
    this.restSince = null;
    // Going back shows what was drawn before. Only a step forward is drawn afresh.
    this.drawing = forward && draw > 0 ? { start: -1, ms: draw } : null;
    const to = this.script.aim(next);
    this.flight = null;
    if (to && fly > 0) this.fly(to, fly);
    this.send(to && fly <= 0 ? to : this.shot.camera, this.drawing ? 0 : 1);
    this.schedule();
  }

  private fly(to: Camera, ms: number) {
    this.flight = { from: this.shot.camera, to, start: performance.now(), ms };
    this.schedule();
  }

  private interrupted(camera: Camera) {
    this.flight = null;
    this.drawing = null;
    this.shot = { camera, drawn: 1 };
    if (this.progress.closing) {
      // The person took hold of the map on the way back. It is theirs from here.
      this.previous = null;
      this.finish();
    } else {
      this.set({ playing: false, moved: true });
      this.emit();
    }
  }

  private finish() {
    this.release();
    const { done } = this;
    this.done = null;
    done?.();
  }

  /** Gives the camera back, once, and lets go of the map. */
  private release() {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
    this.flight = null;
    this.drawing = null;
    const { previous } = this;
    this.previous = null;
    if (previous) this.send(previous, this.shot.drawn);
    this.unsubscribe?.();
    this.unsubscribe = null;
  }

  private schedule() {
    if (this.frame === 0 && this.previous) {
      this.frame = requestAnimationFrame(() => {
        this.frame = 0;
        this.tick(performance.now());
      });
    }
  }

  private tick(now: number) {
    const { flight, drawing } = this;
    if (flight) {
      const t = Math.min(1, (now - flight.start) / flight.ms);
      if (t >= 1) this.flight = null;
      this.send(t >= 1 ? flight.to : interpolate(flight.from, flight.to, t), this.shot.drawn);
      if (t >= 1 && this.progress.closing) {
        this.finish();
        return;
      }
    } else if (drawing) {
      if (drawing.start < 0) drawing.start = now;
      const t = Math.min(1, (now - drawing.start) / drawing.ms);
      if (t >= 1) this.drawing = null;
      this.send(this.shot.camera, t);
    } else if (this.progress.playing) {
      // A tab in the background draws no frames, so there the journey does not go on. Back in
      // view, it takes at most one step at once.
      this.restSince ??= now;
      if (now - this.restSince >= REST_MS) {
        if (this.progress.step >= this.script.steps - 1) this.set({ playing: false });
        else this.go(this.progress.step + 1);
      }
    }
    if (this.flight || this.drawing || this.progress.playing) this.schedule();
  }
}
