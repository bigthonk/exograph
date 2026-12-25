// The player's clock: a position between 0 and a duration that moves while it plays.
// It knows nothing of what is played, and React reads it with useSyncExternalStore.

export const SPEEDS = [0.5, 1, 2] as const;
export type Speed = (typeof SPEEDS)[number];

export interface ClockState {
  ms: number;
  playing: boolean;
  speed: Speed;
}

/** Where the clock gets its frames; a test hands in its own. */
export interface Ticker {
  now: () => number;
  request: (tick: () => void) => number;
  cancel: (id: number) => void;
}

const browser: Ticker = {
  now: () => performance.now(),
  request: (tick) => requestAnimationFrame(tick),
  cancel: (id) => {
    cancelAnimationFrame(id);
  },
};

/**
 * The most one frame moves the clock. A hidden tab gets no frames: the recap waits there
 * and goes on from the same moment, instead of leaping to where it would have been.
 */
const LONGEST_FRAME_MS = 100;

export class RecapClock {
  private state: ClockState;
  private frame: number | null = null;
  private last = 0;
  private readonly listeners = new Set<() => void>();
  readonly duration: number;
  private readonly ticker: Ticker;

  constructor(duration: number, ms = 0, ticker: Ticker = browser) {
    this.duration = duration;
    this.ticker = ticker;
    this.state = { ms, playing: false, speed: 1 };
  }

  readonly getSnapshot = (): ClockState => this.state;

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  /** Plays on from here, or from the beginning once the end is reached. */
  play() {
    if (this.state.playing || this.duration === 0) return;
    this.set({ playing: true, ms: this.state.ms >= this.duration ? 0 : this.state.ms });
    this.last = this.ticker.now();
    this.frame = this.ticker.request(this.tick);
  }

  pause() {
    this.halt();
    if (this.state.playing) this.set({ playing: false });
  }

  /** Goes to a moment, playing or not; the end stops it. */
  seek(ms: number) {
    this.last = this.ticker.now();
    this.move(ms);
  }

  private move(ms: number) {
    const to = Math.min(this.duration, Math.max(0, ms));
    const ended = to === this.duration;
    if (ended) this.halt();
    this.set({ ms: to, playing: this.state.playing && !ended });
  }

  private halt() {
    if (this.frame !== null) this.ticker.cancel(this.frame);
    this.frame = null;
  }

  restart() {
    this.seek(0);
    this.play();
  }

  setSpeed(speed: Speed) {
    this.set({ speed });
  }

  private readonly tick = () => {
    const now = this.ticker.now();
    const passed = Math.min(LONGEST_FRAME_MS, Math.max(0, now - this.last));
    this.last = now;
    this.frame = this.ticker.request(this.tick);
    this.move(this.state.ms + passed * this.state.speed);
  };

  private set(change: Partial<ClockState>) {
    this.state = { ...this.state, ...change };
    for (const listener of this.listeners) listener();
  }
}
