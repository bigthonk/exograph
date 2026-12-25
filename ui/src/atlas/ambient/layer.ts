// The idle layer: a transparent canvas over the map's own, painted only while nobody is
// doing anything. The map's canvas, camera, hit tests and listeners are left alone.
//
// It is in one of three states, and holds at most one timer or one frame at a time:
//   off      nothing scheduled: hidden tab, reduced motion, printing, a selection, a live
//            trail, a date in the past, a pressed pointer, or nothing that could breathe
//   waiting  one timer, for the moment the person has been still for IDLE_MS
//   on       a frame, then a timer for the next one, in turn
// Any activity takes the picture off the canvas inside the event that brought it.

import { subscribeLiveEvents } from '../../live/bus';
import { subscribeMemoryReadings } from '../../live/changes';
import { REDUCE } from '../../theme/initial';
import { subscribeAtlas } from '../firing';
import { readPalette } from '../render';
import { clear, makeBreath, paintBreath, type Breath } from './breath';
import { marksOf, type MapInputs } from './marks';
import type { AmbientView } from './view';

/**
 * How long everything must be still first. Longer than the map's own answers to an event:
 * new notes grow for 3 s (growth.ts), a pulse shows for at most 2 s (engine.ts).
 */
export const IDLE_MS = 4000;
/** From one frame to the next: a step is then under 3 of 255 levels of grey. */
export const FRAME_MS = 80;

export interface AmbientInputs extends MapInputs {
  /**
   * A replay of a trace is running. Its steps cannot stand for it: those that only look up
   * evidence are passed over without a word (live/useLiveTrace.ts), for as long as they last.
   */
  replaying: boolean;
  /** Where the map is now; asked before each frame, so it must be cheap. Null: no map yet. */
  view: () => AmbientView | null;
}

/** Whether nothing may move: the resolved choice on <html>, else the system's (tokens.css). */
function motionReduced(): boolean {
  const { motion } = document.documentElement.dataset;
  return motion === undefined ? window.matchMedia(REDUCE).matches : motion === 'reduce';
}

/** Whether the map shows a choice or a day in the past, which stays as it is while shown. */
function held(inputs: AmbientInputs): boolean {
  return (
    inputs.replaying ||
    inputs.selected !== null ||
    inputs.neighbourhood !== null ||
    inputs.asOf !== null ||
    // The citations of a chosen source.
    inputs.extraEdges.length > 0
  );
}

/** Whether the page now shows something else, and not only rendered again. */
function changed(a: AmbientInputs, b: AmbientInputs): boolean {
  return (
    a.replaying !== b.replaying ||
    a.scene !== b.scene ||
    a.selected !== b.selected ||
    a.focusedVault !== b.focusedVault ||
    a.neighbourhood !== b.neighbourhood ||
    a.filters !== b.filters ||
    a.asOf !== b.asOf ||
    a.treeFocus !== b.treeFocus ||
    a.extraEdges.length !== b.extraEdges.length ||
    (a.openGroup ?? null) !== (b.openGroup ?? null) ||
    // The names the map writes, which marks keep clear of.
    a.repoName !== b.repoName ||
    // What arrives about the repositories, which the map draws around them.
    a.projectMatches !== b.projectMatches ||
    a.previewItems !== b.previewItems
  );
}

function sameView(breath: Breath, view: AmbientView): boolean {
  const { camera: a, viewport: size } = breath;
  const { camera: b } = view;
  return (
    a.x === b.x &&
    a.y === b.y &&
    a.zoom === b.zoom &&
    size.width === view.viewport.width &&
    size.height === view.viewport.height &&
    breath.dpr === (window.devicePixelRatio || 1)
  );
}

/** Sizes the canvas as the map's own (engine.ts, resize). Null when it cannot be drawn on. */
export function fitCanvas(canvas: HTMLCanvasElement, { viewport }: AmbientView) {
  const dpr = window.devicePixelRatio || 1;
  const width = Math.max(1, Math.round(viewport.width * dpr));
  const height = Math.max(1, Math.round(viewport.height * dpr));
  if (canvas.width !== width) canvas.width = width;
  if (canvas.height !== height) canvas.height = height;
  canvas.style.width = `${String(viewport.width)}px`;
  canvas.style.height = `${String(viewport.height)}px`;
  return canvas.getContext('2d');
}

/** The breath of the map as it stands; null when nothing on it can breathe. */
export function breathOf(inputs: MapInputs, view: AmbientView): Breath | null {
  const marks = marksOf(inputs, view.camera, view.viewport);
  if (marks.length === 0) return null;
  return makeBreath(marks, {
    camera: view.camera,
    viewport: view.viewport,
    dpr: window.devicePixelRatio || 1,
    ground: readPalette().land,
  });
}

export class AmbientLayer {
  private timer = 0;
  private frame = 0;
  private last = performance.now();
  private on: { ctx: CanvasRenderingContext2D; breath: Breath; start: number | null } | null = null;
  private printing = false;
  private trails = false;
  private disposed = false;
  private readonly pressed = new Set<number>();
  /**
   * The pointers whose last press began on something the map highlights. The engine keeps
   * the highlight through the press and after it, whatever the cursor says, until that
   * pointer moves without a button down or leaves.
   */
  private readonly highlighting = new Set<number>();
  /** The keys held down, by their place on the keyboard: not every one repeats. */
  private readonly keys = new Set<string>();
  private readonly cleanups: Array<() => void> = [];

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private inputs: AmbientInputs,
  ) {
    this.listen();
    this.arm();
  }

  /** The page's latest inputs. A render that changes nothing on the map is no activity. */
  update(inputs: AmbientInputs) {
    const before = this.inputs;
    this.inputs = inputs;
    if (changed(before, inputs)) this.poke();
  }

  /** Something happened: the map is still at once, and stays so until it has been quiet. */
  poke() {
    this.last = performance.now();
    if (this.on || !this.allowed()) this.stop();
    this.arm();
  }

  /** For good: a listener called once more after it was taken off finds nothing to start. */
  dispose() {
    this.disposed = true;
    for (const cleanup of this.cleanups) cleanup();
    this.cleanups.length = 0;
    this.stop();
  }

  private allowed(): boolean {
    return (
      !this.disposed &&
      document.visibilityState === 'visible' &&
      !this.printing &&
      !this.trails &&
      this.pressed.size === 0 &&
      this.keys.size === 0 &&
      this.highlighting.size === 0 &&
      !held(this.inputs) &&
      !motionReduced()
    );
  }

  private stop() {
    clearTimeout(this.timer);
    cancelAnimationFrame(this.frame);
    this.timer = 0;
    this.frame = 0;
    if (this.on) clear(this.on.ctx);
    this.on = null;
  }

  /** Waits for quiet. Activity while waiting moves `last` only, so a burst costs no timers. */
  private arm() {
    if (this.timer !== 0 || !this.allowed()) return;
    const rest = Math.max(0, Math.ceil(this.last + IDLE_MS - performance.now()));
    this.timer = window.setTimeout(() => {
      this.timer = 0;
      if (performance.now() - this.last < IDLE_MS) this.arm();
      else this.start();
    }, rest);
  }

  private start() {
    if (!this.allowed()) return;
    const view = this.inputs.view();
    // With no map, something hovered or nothing to breathe there is nothing to wait for:
    // whatever ends that is an activity, which arms the timer again.
    if (!view || view.hovered) return;
    const breath = breathOf(this.inputs, view);
    const ctx = breath && fitCanvas(this.canvas, view);
    if (!ctx) return;
    this.on = { ctx, breath, start: null };
    this.next();
  }

  private next() {
    this.frame = requestAnimationFrame((now) => {
      this.frame = 0;
      this.paint(now);
    });
  }

  private paint(now: number) {
    const { on } = this;
    if (!on) return;
    const view = this.inputs.view();
    // Each of these is announced as it happens (the camera by the page: AmbientHandle).
    // Asked again here, a change that nobody announced lasts one frame at most.
    if (!this.allowed() || !view || view.hovered || !sameView(on.breath, view)) {
      this.poke();
      return;
    }
    on.start ??= now;
    paintBreath(on.ctx, on.breath, now - on.start);
    this.timer = window.setTimeout(() => {
      this.timer = 0;
      this.next();
    }, FRAME_MS);
  }

  private listen() {
    const poke = () => {
      this.poke();
    };
    const pointer = (event: Event) => {
      const { type, pointerId, buttons } = event as PointerEvent;
      const down = type === 'pointerdown';
      if (down || (type === 'pointermove' && buttons !== 0)) {
        // Heard before the engine hears it, so the cursor is still the last move's. Of a
        // press that began before the layer was there, nobody knows on what: it may be so.
        const known = this.pressed.has(pointerId);
        if (!known && (!down || this.inputs.view()?.hovered)) this.highlighting.add(pointerId);
        this.pressed.add(pointerId);
      } else if (type === 'pointerout') {
        this.highlighting.delete(pointerId);
      } else {
        // A release outside the window is never heard, but the next move has no button down.
        this.pressed.delete(pointerId);
        if (type === 'pointermove') this.highlighting.delete(pointerId);
      }
      this.poke();
    };
    const key = (event: Event) => {
      const { type, code } = event as KeyboardEvent;
      if (type === 'keyup') {
        this.keys.delete(code);
        // A Mac says nothing of a key released while Command is down, but for modifiers.
        if (code.startsWith('Meta'))
          for (const other of this.keys)
            if (!/^(Meta|Shift|Control|Alt)/.test(other)) this.keys.delete(other);
        // It also reports Caps Lock as held for as long as it is on.
      } else if (code && code !== 'CapsLock') this.keys.add(code);
      this.poke();
    };
    const add = (target: EventTarget, types: readonly string[], listener: EventListener) => {
      // Heard on the way down, before the page; passive, so the page's own listeners get
      // every event as if this one were not there.
      const options = { capture: true, passive: true };
      for (const type of types) target.addEventListener(type, listener, options);
      this.cleanups.push(() => {
        for (const type of types) target.removeEventListener(type, listener, options);
      });
    };
    add(
      window,
      ['pointerdown', 'pointermove', 'pointerup', 'pointercancel', 'pointerout'],
      pointer,
    );
    add(window, ['keydown', 'keyup'], key);
    // `focus` for the window's own: coming back to it by the keyboard may bring nothing else.
    add(window, ['wheel', 'scroll', 'focusin', 'focus', 'resize'], poke);
    add(window, ['blur'], ({ target }) => {
      // On the way down, the window also hears an element that loses the focus.
      if (target instanceof Node) return;
      this.pressed.clear();
      this.keys.clear();
      this.poke();
    });
    add(document, ['visibilitychange'], poke);
    add(window, ['beforeprint', 'afterprint'], ({ type }) => {
      this.printing = type === 'beforeprint';
      this.poke();
    });
    add(window.matchMedia(REDUCE), ['change'], poke);
    const root = new MutationObserver(poke);
    root.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme', 'data-motion'],
    });
    // Evidence may arrive seconds after the write. Wait for TrailOverlay's
    // actual marks to leave the map, without observing each frame's animation.
    const map = this.canvas.parentElement;
    if (map) {
      const check = () => {
        const showing = !!map.querySelector('svg g[data-kind][data-shape]');
        if (showing === this.trails) return;
        this.trails = showing;
        this.poke();
      };
      const marks = new MutationObserver(check);
      marks.observe(map, { childList: true, subtree: true });
      this.cleanups.push(() => marks.disconnect());
      check();
    }
    // The map can get another size, and with it another view, while the window keeps its own.
    if (typeof ResizeObserver !== 'undefined' && this.canvas.parentElement) {
      const box = new ResizeObserver(poke);
      box.observe(this.canvas.parentElement);
      this.cleanups.push(() => {
        box.disconnect();
      });
    }
    this.cleanups.push(
      () => {
        root.disconnect();
      },
      // Calls the trace drawer lets through (the page tells of every one: AmbientHandle),
      // the moments the views read a changed memory again, and what other views ask of the
      // map. All pass on what the page receives anyway; none asks the server for anything.
      subscribeLiveEvents(poke),
      subscribeMemoryReadings(poke),
      subscribeAtlas(poke),
    );
  }
}
