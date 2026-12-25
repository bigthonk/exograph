// The display outside React: which picture is shown, the clock that moves it, and the one
// way out of the private view.
//
// Three rules keep it private and cheap:
//
// - The source is opened by `showPrivate` alone, which only the person's press calls.
// - Everything that hides the graph (blur, a hidden tab, the cover, the end of the session,
//   another viewer, closing) goes through `endPrivate`. It forgets the graph, repaints both
//   canvases in the same call and aborts the source. The graph comes back only by asking.
// - A frame or a timer is asked for only when something is due to change. Hidden, paused or
//   covered, there is none, and a hidden page paints nothing but that repaint.

import type { Viewport } from '../camera';
import { illustration, illustrationBeats } from './illustration';
import {
  compose,
  paintPicture,
  paintPulses,
  pixelScale,
  readInk,
  type Ink,
  type Picture,
} from './paint';
import type {
  DisplayActivity,
  DisplayFrame,
  DisplaySink,
  DisplaySound,
  PrivateSource,
} from './types';

/** Between two invented pulses of the illustration. */
export const BEAT_MS = 6000;
export const PULSE_MS = 1800;
/** With motion reduced, a call takes a still outline this long (DESIGN, section 10). */
export const STILL_MS = 2000;
/**
 * At most 20 pictures a second. Presenting a canvas as large as the screen costs far more
 * than drawing on it, and a slow ring needs no more.
 */
const FRAME_MS = 50;
/** Calls shown in any one second; the rest of a burst is dropped, not queued. */
export const PULSES_PER_SECOND = 3;
/** Notes one call may light: a search can hit very many. */
const NODES_PER_PULSE = 8;
/** How far into a call's list of notes to look for them. */
const NODES_LOOKED_AT = 200;

/** Why the private view ended, when it was not the person who closed it. */
export type Ended = 'away' | 'covered' | 'session' | 'failed';

export interface DisplayState {
  view: 'illustration' | 'private';
  covered: boolean;
  paused: boolean;
  /** Whether a private source was given, so the person can ask for their graph. */
  available: boolean;
  ended: Ended | null;
  /** The private view's connection. */
  stream: 'connecting' | 'live' | 'lost' | null;
  /** The private picture on screen: its notes drawn, all its notes, and when it came. */
  notes: { drawn: number; total: number; at: number } | null;
  sound: boolean;
}

const CLOSED: DisplayState = {
  view: 'illustration',
  covered: false,
  paused: false,
  available: false,
  ended: null,
  stream: null,
  notes: null,
  sound: false,
};

export interface Surfaces {
  box: HTMLElement;
  /** The graph, repainted when it changes. */
  still: HTMLCanvasElement;
  /** The pulses above it. */
  moving: HTMLCanvasElement;
}

/** The part of a call that `picture` can show, or null. What it lacks is never kept. */
function shownIn(
  { dots }: Picture,
  { kind, nodes, from }: DisplayActivity,
): DisplayActivity | null {
  const lit: string[] = [];
  for (let i = 0; i < Math.min(nodes.length, NODES_LOOKED_AT); i++) {
    const id = nodes[i];
    if (id !== undefined && dots.has(id) && lit.push(id) === NODES_PER_PULSE) break;
  }
  if (lit.length === 0) return null;
  return { kind, nodes: lit, ...(from !== undefined && dots.has(from) ? { from } : {}) };
}

function motionReduced(): boolean {
  const choice = document.documentElement.dataset['motion'];
  if (choice !== undefined) return choice === 'reduce';
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

export class DisplayEngine {
  private state = CLOSED;
  private readonly watchers = new Set<() => void>();
  private surfaces: Surfaces | null = null;
  private view: Viewport = { width: 0, height: 0 };
  private scale = 1;
  private ink: Ink | null = null;

  private source: PrivateSource | null = null;
  private sound: DisplaySound | null = null;
  /** The open private view. A sink that belongs to another one is dead. */
  private session: AbortController | null = null;

  /** What the lower canvas shows. */
  private picture: Picture | null = null;
  /** The newest frame and when it came. It is worked out once, when it is needed. */
  private next: { frame: DisplayFrame; at: number; picture?: Picture } | null = null;
  /** The size or the colours changed while the page was hidden. */
  private stale = false;
  private pulses: Array<{ activity: DisplayActivity; start: number }> = [];
  private recent: number[] = [];
  private beat: () => DisplayActivity = illustrationBeats();

  private frame = 0;
  /** Before the next frame is asked for. */
  private waitTimer = 0;
  private lastTick = -Infinity;
  private beatTimer = 0;

  readonly getState = () => this.state;
  readonly subscribe = (watcher: () => void) => {
    this.watchers.add(watcher);
    return () => {
      this.watchers.delete(watcher);
    };
  };

  private set(change: Partial<DisplayState>) {
    this.state = { ...this.state, ...change };
    for (const watcher of this.watchers) watcher();
  }

  // ---- opening and closing ----

  /** Starts the display on these canvases, with the illustration. Returns the way to stop. */
  attach(surfaces: Surfaces): () => void {
    this.surfaces = surfaces;
    this.picture = compose(illustration());
    this.beat = illustrationBeats();
    const away = () => {
      this.endPrivate('away');
    };
    const visibility = () => {
      if (document.visibilityState === 'hidden') this.endPrivate('away');
      else if (this.stale) this.refresh();
      this.settle();
    };
    window.addEventListener('blur', away);
    window.addEventListener('pagehide', away);
    document.addEventListener('visibilitychange', visibility);
    const looks = new MutationObserver(() => {
      this.refresh();
      this.settle();
    });
    looks.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme', 'data-motion'],
    });
    const sizes =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(() => {
            this.refresh();
          });
    sizes?.observe(surfaces.box);
    this.refresh();
    this.settle();
    return () => {
      window.removeEventListener('blur', away);
      window.removeEventListener('pagehide', away);
      document.removeEventListener('visibilitychange', visibility);
      looks.disconnect();
      sizes?.disconnect();
      this.endPrivate(null);
      this.surfaces = null;
      this.settle();
      this.picture = null;
      this.ink = null;
      // Free the pixels: a detached canvas can outlive the page's interest in it.
      for (const canvas of [surfaces.still, surfaces.moving]) canvas.width = canvas.height = 0;
      this.set({ ...CLOSED, available: this.source !== null });
    };
  }

  /** The person's graph, if they are signed in. Another viewer, or none, closes the old view. */
  setSource(source: PrivateSource | null) {
    if (source?.viewer !== this.source?.viewer) this.endPrivate('session');
    this.source = source;
    if (this.state.available !== (source !== null)) this.set({ available: source !== null });
  }

  setSound(sound: DisplaySound | null) {
    if (sound === this.sound) return;
    if (this.state.sound) this.silence();
    this.sound = sound;
  }

  // ---- what the person presses ----

  showPrivate() {
    const source = this.source;
    if (!this.surfaces || !source || this.session || this.state.covered) return;
    // Without the focus, no blur would come to hide it.
    if (document.visibilityState === 'hidden' || !document.hasFocus()) {
      this.set({ ended: 'away' });
      return;
    }
    const session = new AbortController();
    const open = () => this.session === session;
    this.session = session;
    this.show(null);
    this.set({ view: 'private', stream: 'connecting', notes: null, ended: null, paused: false });
    this.settle();
    const sink: DisplaySink = {
      frame: (frame) => {
        if (!open()) return;
        this.next = { frame, at: Date.now() };
        this.settle();
      },
      activity: (activity) => {
        if (open()) this.pulse(activity);
      },
      status: (status) => {
        if (!open()) return;
        if (status === 'denied') this.endPrivate('session');
        else if (status !== this.state.stream) this.set({ stream: status });
      },
    };
    const failed = () => {
      if (open()) this.endPrivate('failed');
    };
    try {
      void Promise.resolve(source.open(sink, session.signal)).catch(failed);
    } catch {
      failed();
    }
  }

  hidePrivate() {
    this.endPrivate(null);
  }

  /**
   * The only way out of the private view. The graph goes first, then the source, then the
   * sound, so that nothing outside can fail in time to keep it on screen.
   */
  private endPrivate(ended: Ended | null) {
    const session = this.session;
    if (!session) return;
    this.session = null;
    this.show(compose(illustration()));
    const sounding = this.state.sound;
    this.set({ view: 'illustration', stream: null, notes: null, sound: false, ended });
    this.settle();
    session.abort();
    if (sounding) this.silence();
  }

  cover() {
    if (!this.surfaces || this.state.covered) return;
    this.endPrivate('covered');
    this.set({ covered: true });
    this.settle();
  }

  uncover() {
    this.set({ covered: false });
    this.settle();
  }

  togglePause() {
    if (!this.surfaces || this.state.covered) return;
    this.set({ paused: !this.state.paused });
    this.settle();
  }

  /** Sound belongs to one private view: each starts quiet, and the illustration has none. */
  toggleSound() {
    const { sound, session } = this;
    if (this.state.sound) {
      this.silence();
      return;
    }
    if (!sound || !session) return;
    this.set({ sound: true });
    const refused = () => {
      if (this.session === session && this.sound === sound) this.silence();
    };
    try {
      void Promise.resolve(sound.start()).catch(refused);
    } catch {
      refused();
    }
  }

  private silence() {
    if (this.state.sound) this.set({ sound: false });
    try {
      this.sound?.stop();
    } catch {
      // Its own fault, and there is nothing to add: the display asks it for no more.
    }
  }

  // ---- the clock ----

  private get running(): boolean {
    return (
      this.surfaces !== null &&
      !this.state.paused &&
      !this.state.covered &&
      document.visibilityState !== 'hidden'
    );
  }

  /** Asks for what the present state needs, and gives back everything it does not. */
  private settle() {
    if (!this.running) {
      cancelAnimationFrame(this.frame);
      window.clearTimeout(this.beatTimer);
      window.clearTimeout(this.waitTimer);
      this.frame = this.beatTimer = this.waitTimer = 0;
      if (this.pulses.length > 0) {
        this.pulses = [];
        this.paintMoving();
      }
      return;
    }
    if (this.next || this.pulses.length > 0) this.wake();
    const beats = this.session === null && !motionReduced();
    if (beats && this.beatTimer === 0) {
      this.beatTimer = window.setTimeout(() => {
        this.beatTimer = 0;
        this.pulse(this.beat());
        this.settle();
      }, BEAT_MS);
    } else if (!beats) {
      window.clearTimeout(this.beatTimer);
      this.beatTimer = 0;
    }
  }

  /** One tick, `delay` from now at the earliest. It takes the place of one still waiting. */
  private wake(delay = 0) {
    if (this.frame !== 0) return;
    const wait = Math.max(delay, this.lastTick + FRAME_MS - performance.now());
    window.clearTimeout(this.waitTimer);
    this.waitTimer = 0;
    if (wait > 0) {
      this.waitTimer = window.setTimeout(() => {
        this.waitTimer = 0;
        this.ask();
      }, wait);
    } else {
      this.ask();
    }
  }

  private ask() {
    this.frame = requestAnimationFrame((now) => {
      this.frame = 0;
      this.tick(now);
    });
  }

  private tick(now: number) {
    this.lastTick = now;
    const { next, session } = this;
    if (next && session) {
      const picture = this.latest();
      this.next = null;
      this.picture = picture;
      this.pulses = this.pulses.flatMap(({ activity, start }) => {
        const left = picture && shownIn(picture, activity);
        return left ? [{ activity: left, start }] : [];
      });
      this.paintStill();
      if (picture) {
        this.set({ notes: { drawn: picture.dots.size, total: picture.total, at: next.at } });
      }
    }
    const still = motionReduced();
    const lasts = still ? STILL_MS : PULSE_MS;
    this.pulses = this.pulses.filter((p) => now - p.start < lasts);
    this.paintMoving(now);
    const first = this.pulses[0];
    // With motion reduced, nothing changes until the oldest outline is due to go.
    if (first) this.wake(still ? first.start + STILL_MS - now : 0);
  }

  /** The picture of the newest frame, drawn yet or not. */
  private latest(): Picture | null {
    if (!this.next) return this.picture;
    this.next.picture ??= compose(this.next.frame);
    return this.next.picture;
  }

  private pulse(activity: DisplayActivity) {
    if (!this.running) return;
    const now = performance.now();
    this.recent = this.recent.filter((t) => now - t < 1000);
    if (this.recent.length >= PULSES_PER_SECOND) return;
    const picture = this.latest();
    const shown = picture && shownIn(picture, activity);
    if (!shown) return;
    this.recent.push(now);
    this.pulses.push({ activity: shown, start: now });
    this.wake();
    if (!this.state.sound) return;
    try {
      this.sound?.play(shown.kind);
    } catch {
      this.silence();
    }
  }

  // ---- painting ----

  /** Puts a picture up in this very call, in place of whatever was there. */
  private show(picture: Picture | null) {
    this.picture = picture;
    this.next = null;
    this.pulses = [];
    this.paint();
  }

  /** Takes the page's present size and colours, once somebody can see them. */
  private refresh() {
    const { surfaces } = this;
    if (!surfaces) return;
    this.stale = document.visibilityState === 'hidden';
    if (this.stale) return;
    this.ink = null;
    this.view = { width: surfaces.box.clientWidth, height: surfaces.box.clientHeight };
    this.scale = pixelScale(this.view);
    for (const canvas of [surfaces.still, surfaces.moving]) {
      canvas.width = Math.floor(this.view.width * this.scale);
      canvas.height = Math.floor(this.view.height * this.scale);
    }
    this.paint();
  }

  private paint() {
    this.paintStill();
    this.paintMoving();
  }

  private paintStill() {
    const ctx = this.surfaces?.still.getContext('2d');
    if (!ctx || this.view.width === 0) return;
    this.ink ??= readInk();
    paintPicture(ctx, this.picture, this.view, this.scale, this.ink);
  }

  private paintMoving(now = performance.now()) {
    const ctx = this.surfaces?.moving.getContext('2d');
    if (!ctx || this.view.width === 0) return;
    this.ink ??= readInk();
    const still = motionReduced();
    paintPulses(
      ctx,
      this.picture,
      this.pulses.map(({ activity, start }) => ({
        activity,
        progress: still ? null : Math.min(1, Math.max(0, (now - start) / PULSE_MS)),
      })),
      this.view,
      this.scale,
      this.ink,
    );
  }
}
