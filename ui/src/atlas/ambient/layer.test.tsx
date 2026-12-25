// When the layer paints and when it must not: after quiet only, off the canvas inside the
// event that ends the quiet, and with nothing left scheduled while it is off.

import { act, render, screen } from '@testing-library/react';
import { createRef, StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { requestFit } from '../firing';
import { publishLiveEvent } from '../../live/bus';
import { LOOK_READING_MS, publishMemoryChange, subscribeMemoryReadings } from '../../live/changes';
import type { LiveEvent } from '../../live/types';
import { recordingContext, withPath2D } from '../test-helpers';
import { NO_FILTERS } from '../model';
import { ambientScene, restingInputs } from './fixture';
import {
  AmbientCanvas,
  engineView,
  IDLE_MS,
  type AmbientHandle,
  type AmbientProps,
  type AmbientView,
} from '.';
import { AmbientLayer, FRAME_MS } from './layer';

const scene = ambientScene(['org'], 60);
const other = ambientScene(['org'], 61);
const [first] = scene.notes.keys();
if (first === undefined) throw new Error('the fixture has no note');

let view: AmbientView;
let calls: ReturnType<typeof recordingContext>['calls'];
let day = Date.UTC(2026, 0, 1);
let visibility: DocumentVisibilityState;
let fetched: ReturnType<typeof vi.fn>;

const resting = restingInputs(scene);
const props = (patch: Partial<AmbientProps> = {}): AmbientProps => ({
  ...resting,
  enabled: true,
  replaying: false,
  view: () => view,
  ...patch,
});

/** Whether the canvas has a picture on it: something was filled since it was last cleared. */
const shown = () =>
  calls.findLastIndex((c) => c.name === 'fill') >
  calls.findLastIndex((c) => c.name === 'clearRect');
const paints = () => calls.filter((c) => c.name === 'clearRect').length;
const wait = (ms: number) => {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
};

beforeEach(() => {
  vi.useFakeTimers();
  // A day of its own, so that no test waits for the last reading of another (live/changes.ts).
  day += 86_400_000;
  vi.setSystemTime(day);
  withPath2D();
  view = {
    camera: { x: 0, y: 0, zoom: 0.4 },
    viewport: { width: 1000, height: 700 },
    hovered: false,
  };
  const recorded = recordingContext();
  Object.assign(recorded.ctx, { canvas: { width: 1000, height: 700 } });
  calls = recorded.calls;
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(recorded.ctx);
  visibility = 'visible';
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  fetched = vi.fn();
  vi.stubGlobal('fetch', fetched);
  document.documentElement.dataset['motion'] = 'full';
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  delete document.documentElement.dataset['motion'];
});

/** Mounted, and quiet for long enough that it paints. */
function breathing(patch: Partial<AmbientProps> = {}) {
  const page = render(<AmbientCanvas {...props(patch)} />);
  wait(IDLE_MS + 1000);
  expect(shown()).toBe(true);
  return page;
}

/** Still now, and with nothing scheduled that could paint it again by itself. */
function expectOff() {
  expect(shown()).toBe(false);
  expect(vi.getTimerCount()).toBe(0);
  wait(60_000);
  expect(shown()).toBe(false);
  expect(vi.getTimerCount()).toBe(0);
}

describe('the idle layer', () => {
  it('is not there unless it is asked for, nor in an export', () => {
    const page = render(<AmbientCanvas {...props({ enabled: false })} />);
    expect(screen.queryByTestId('atlas-ambient')).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
    page.rerender(<AmbientCanvas {...props({ exporting: true })} />);
    expect(screen.queryByTestId('atlas-ambient')).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('starts after quiet, and then holds one timer or one frame at a time', () => {
    render(<AmbientCanvas {...props()} />);
    wait(IDLE_MS - 1);
    expect(paints()).toBe(0);
    wait(1000);
    expect(shown()).toBe(true);
    const before = paints();
    for (let i = 0; i < 200; i++) {
      wait(50);
      expect(vi.getTimerCount()).toBe(1);
    }
    expect(paints() - before).toBeGreaterThan(50);
    expect(paints() - before).toBeLessThanOrEqual(10_000 / FRAME_MS);
    expect(fetched).not.toHaveBeenCalled();
  });

  it('takes no pointer, no focus and no name', () => {
    breathing();
    const canvas = screen.getByTestId('atlas-ambient');
    expect(canvas).toHaveClass('pointer-events-none');
    expect(canvas).toHaveAttribute('aria-hidden', 'true');
    expect(canvas).not.toHaveAttribute('tabindex');
  });

  const event = (type: string, init: object = {}) => {
    const made = new Event(type, { bubbles: true, cancelable: true });
    return Object.assign(made, { pointerId: 1, buttons: 0, code: '' }, init);
  };
  it.each([
    ['a pointer move', () => document.body.dispatchEvent(event('pointermove'))],
    ['a wheel or pinch', () => document.body.dispatchEvent(event('wheel'))],
    ['a key', () => document.body.dispatchEvent(event('keyup'))],
    ['a scroll', () => document.body.dispatchEvent(event('scroll'))],
    ['a focus', () => document.body.dispatchEvent(event('focusin'))],
    ['a new window size', () => window.dispatchEvent(new Event('resize'))],
    ['a live call', () => publishLiveEvent({} as LiveEvent)],
    ['a replayed call', () => publishLiveEvent({} as LiveEvent, { replayed: true })],
    ['a camera request', () => requestFit()],
  ])('is off the canvas as soon as there is %s, and back after quiet', (_, happen) => {
    breathing();
    happen();
    expect(shown()).toBe(false);
    wait(IDLE_MS - 100);
    expect(shown()).toBe(false);
    wait(1000);
    expect(shown()).toBe(true);
  });

  it('is off the canvas when the views read a changed memory again', () => {
    breathing();
    publishMemoryChange('write');
    wait(LOOK_READING_MS);
    expect(shown()).toBe(false);
  });

  it('is off the canvas as soon as the window has the focus again, and back after quiet', () => {
    breathing();
    window.dispatchEvent(new Event('blur'));
    // Another window is in front, and this one still in view beside it: it breathes again.
    wait(6000);
    expect(shown()).toBe(true);
    // Back by the keyboard: no pointer moves, and nothing in the page takes the focus.
    window.dispatchEvent(new Event('focus'));
    expect(shown()).toBe(false);
    wait(IDLE_MS - 100);
    expect(shown()).toBe(false);
    wait(1000);
    expect(shown()).toBe(true);
  });

  it('leaves every event to the page', () => {
    breathing();
    const heard = vi.fn();
    const types = ['pointerdown', 'pointermove', 'pointerup', 'wheel', 'keydown', 'keyup'];
    for (const type of types) document.body.addEventListener(type, heard, { once: true });
    for (const type of types) {
      const sent = event(type);
      expect(document.body.dispatchEvent(sent)).toBe(true);
      expect(sent.defaultPrevented).toBe(false);
    }
    expect(heard).toHaveBeenCalledTimes(types.length);
  });

  it('stays off while a key is held down, also one that does not repeat', () => {
    breathing();
    const key = (type: string, code: string) => document.body.dispatchEvent(event(type, { code }));
    key('keydown', 'ShiftLeft');
    expectOff();
    key('keydown', 'KeyA');
    key('keyup', 'ShiftLeft');
    expectOff();
    key('keyup', 'KeyA');
    const again = () => {
      wait(IDLE_MS + 1000);
      expect(shown()).toBe(true);
    };
    again();
    // Command leaves another modifier down.
    key('keydown', 'ShiftLeft');
    key('keydown', 'MetaLeft');
    key('keyup', 'MetaLeft');
    expectOff();
    key('keyup', 'ShiftLeft');
    again();
    // A Mac never tells of the release of C here.
    for (const [type, code] of [
      ['keydown', 'MetaLeft'],
      ['keydown', 'KeyC'],
      ['keyup', 'MetaLeft'],
    ] as const)
      key(type, code);
    again();
    // Nor of Caps Lock's until it is switched off.
    key('keydown', 'CapsLock');
    again();
    // Another window took the focus, and with it the release.
    key('keydown', 'AltLeft');
    window.dispatchEvent(new Event('blur'));
    again();
  });

  it('stays off while a pointer is held down, however still', () => {
    breathing();
    document.body.dispatchEvent(event('pointerdown', { buttons: 1 }));
    expectOff();
    document.body.dispatchEvent(event('pointerup'));
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
  });

  it('stays off through a press that takes the focus from something', () => {
    breathing();
    document.body.dispatchEvent(event('pointerdown', { buttons: 1 }));
    const button = document.body.appendChild(document.createElement('button'));
    // As blur() sends it, without jsdom's own timers for a change of focus.
    button.dispatchEvent(new FocusEvent('blur'));
    expectOff();
    // The window itself losing the focus ends it: the release may never be heard.
    window.dispatchEvent(new Event('blur'));
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
    button.remove();
  });

  it.each(['pointermove', 'pointerout'])(
    'stays off after a drag from something highlighted, until a %s',
    (next) => {
      view = { ...view, hovered: true };
      render(<AmbientCanvas {...props()} />);
      document.body.dispatchEvent(event('pointermove'));
      document.body.dispatchEvent(event('pointerdown', { buttons: 1 }));
      // The engine's cursor is a grabbing hand now, and an open one after the release.
      view = { ...view, hovered: false };
      document.body.dispatchEvent(event('pointermove', { buttons: 1 }));
      document.body.dispatchEvent(event('pointerup'));
      expectOff();
      document.body.dispatchEvent(event(next));
      wait(IDLE_MS + 1000);
      expect(shown()).toBe(true);
    },
  );

  it('is not freed from it by another pointer', () => {
    view = { ...view, hovered: true };
    render(<AmbientCanvas {...props()} />);
    document.body.dispatchEvent(event('pointerdown', { buttons: 1 }));
    view = { ...view, hovered: false };
    document.body.dispatchEvent(event('pointerup'));
    // A finger, elsewhere.
    for (const type of ['pointerdown', 'pointerup', 'pointerout'])
      document.body.dispatchEvent(event(type, { pointerId: 2 }));
    expectOff();
    document.body.dispatchEvent(event('pointermove'));
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
  });

  it('sees a press that began before it was there', () => {
    document.body.dispatchEvent(event('pointerdown', { buttons: 1 }));
    render(<AmbientCanvas {...props()} />);
    document.body.dispatchEvent(event('pointermove', { buttons: 1 }));
    expectOff();
    document.body.dispatchEvent(event('pointerup'));
    document.body.dispatchEvent(event('pointermove'));
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
  });

  it('notices a new size of its box, painted or with nothing to wait for', () => {
    let resized = () => {};
    const observed: Element[] = [];
    const disconnect = vi.fn();
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(callback: () => void) {
          resized = callback;
        }
        observe(box: Element) {
          observed.push(box);
        }
        disconnect = disconnect;
      },
    );
    const page = breathing();
    expect(observed).toEqual([screen.getByTestId('atlas-ambient').parentElement]);
    resized();
    expect(shown()).toBe(false);
    // So small that no note is on it: nothing is scheduled any more.
    view = { ...view, viewport: { width: 1, height: 1 }, camera: { x: 1e6, y: 1e6, zoom: 1 } };
    wait(IDLE_MS + 1000);
    expectOff();
    view = { ...view, viewport: { width: 1000, height: 700 }, camera: { x: 0, y: 0, zoom: 0.4 } };
    resized();
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
    page.unmount();
    expect(disconnect).toHaveBeenCalledTimes(1);
  });

  it('is off the canvas when the page says the camera moves, and waits anew', () => {
    const handle = createRef<AmbientHandle>();
    const page = breathing({ ref: handle });
    handle.current?.activity();
    expect(shown()).toBe(false);
    wait(IDLE_MS - 100);
    // Just before it would begin again.
    handle.current?.activity();
    wait(IDLE_MS - 100);
    expect(shown()).toBe(false);
    wait(1000);
    expect(shown()).toBe(true);
    page.rerender(<AmbientCanvas {...props({ ref: handle, enabled: false })} />);
    expect(handle.current).toBeNull();
  });

  it('is not stuck off by a release it never heard', () => {
    breathing();
    document.body.dispatchEvent(event('pointerdown', { buttons: 1 }));
    document.body.dispatchEvent(event('pointermove', { buttons: 1 }));
    expect(vi.getTimerCount()).toBe(0);
    document.body.dispatchEvent(event('pointermove'));
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
  });

  it('costs one timer through a burst of activity', () => {
    breathing();
    const set = vi.spyOn(window, 'setTimeout');
    for (let i = 0; i < 1000; i++) publishLiveEvent({} as LiveEvent);
    expect(set).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(1);
  });

  it.each<[string, Partial<AmbientProps>]>([
    ['a trace is replayed, however long its steps say nothing', { replaying: true }],
    ['a note is selected', { selected: first }],
    ['a neighbourhood is in focus', { neighbourhood: new Set([first]) }],
    ['a day in the past is shown or replayed', { asOf: '2025-03-01' }],
    ["a source's citations are shown", { extraEdges: scene.edges.slice(0, 1) }],
  ])('is off while %s', (_, patch) => {
    const page = breathing();
    page.rerender(<AmbientCanvas {...props(patch)} />);
    expectOff();
    page.rerender(<AmbientCanvas {...props()} />);
    wait(IDLE_MS - 1);
    expect(shown()).toBe(false);
    wait(1000);
    expect(shown()).toBe(true);
  });

  it.each<[string, Partial<AmbientProps>]>([
    ['notes arrive', { scene: other }],
    ['a filter changes', { filters: { ...NO_FILTERS, drifted: true } }],
    ['the tree moves its focus', { treeFocus: { kind: 'note', key: first } }],
    ['a vault takes the focus', { focusedVault: 'org' }],
    ['a folder opens', { openGroup: 'decisions' }],
    ['the repositories get other names', { repoName: (id) => id }],
    ["a repository's contents arrive", { previewItems: [] }],
    ['matches with a repository arrive', { projectMatches: null }],
  ])('pauses when %s', (_, patch) => {
    const page = breathing();
    page.rerender(<AmbientCanvas {...props(patch)} />);
    expect(shown()).toBe(false);
    expect(vi.getTimerCount()).toBe(1);
  });

  it('does not pause for a render that changes nothing', () => {
    const page = breathing();
    page.rerender(<AmbientCanvas {...props({ view: () => view })} />);
    expect(shown()).toBe(true);
  });

  it('is off in a hidden tab, and starts anew when it is seen again', () => {
    breathing();
    visibility = 'hidden';
    document.dispatchEvent(new Event('visibilitychange'));
    expectOff();
    // What arrives meanwhile schedules nothing either.
    publishLiveEvent({} as LiveEvent);
    expectOff();
    visibility = 'visible';
    document.dispatchEvent(new Event('visibilitychange'));
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
  });

  it('is off with reduced motion, from the switch', async () => {
    breathing();
    document.documentElement.dataset['motion'] = 'reduce';
    // The change is heard in a microtask, before the next frame.
    await Promise.resolve();
    expectOff();
    document.documentElement.dataset['motion'] = 'full';
    await Promise.resolve();
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
  });

  it('is off with reduced motion from the system, where the page has resolved none', () => {
    delete document.documentElement.dataset['motion'];
    vi.spyOn(window, 'matchMedia').mockImplementation(
      (query) =>
        Object.assign(new EventTarget(), { matches: true, media: query }) as MediaQueryList,
    );
    render(<AmbientCanvas {...props()} />);
    expectOff();
  });

  it('is off the page while it prints', () => {
    breathing();
    window.dispatchEvent(new Event('beforeprint'));
    expectOff();
    window.dispatchEvent(new Event('afterprint'));
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
  });

  it('waits for the pointer to leave what it is over', () => {
    view = { ...view, hovered: true };
    render(<AmbientCanvas {...props()} />);
    wait(IDLE_MS);
    expectOff();
    view = { ...view, hovered: false };
    document.body.dispatchEvent(event('pointermove'));
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
  });

  it('never paints over a map that moved without a word', () => {
    breathing();
    view = { ...view, camera: { ...view.camera, x: 10 } };
    wait(FRAME_MS + 20);
    expect(shown()).toBe(false);
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
    const moved = calls.findLast((c) => c.name === 'setTransform' && c.args[0] !== 1);
    expect(moved?.args[4]).toBe(500 - 10 * 0.4);
  });

  it('leaves nothing behind when it is switched off or unmounted', () => {
    const added = vi.spyOn(window, 'addEventListener');
    const removed = vi.spyOn(window, 'removeEventListener');
    const page = breathing();
    page.rerender(<AmbientCanvas {...props({ enabled: false })} />);
    expectOff();
    // The layer's own are the passive ones.
    const own = (calls: unknown[][]) =>
      calls.filter(([, , o]) => (o as AddEventListenerOptions | undefined)?.passive === true);
    expect(own(added.mock.calls).length).toBeGreaterThan(10);
    expect(own(removed.mock.calls)).toEqual(own(added.mock.calls));
    document.body.dispatchEvent(event('pointermove'));
    publishLiveEvent({} as LiveEvent);
    expectOff();
    page.rerender(<AmbientCanvas {...props()} />);
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
    page.unmount();
    expectOff();
  });

  it('cannot be woken by a notice already on its way when it goes', () => {
    // The readings are given to a copy of the list of listeners (live/changes.ts).
    const layers: AmbientLayer[] = [];
    const stop = subscribeMemoryReadings(() => {
      for (const layer of layers) layer.dispose();
    });
    const inputs = { ...resting, replaying: false, view: () => view };
    layers.push(new AmbientLayer(document.createElement('canvas'), inputs));
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
    publishMemoryChange('look');
    wait(LOOK_READING_MS);
    stop();
    expectOff();
  });

  it('runs once under Strict Mode', () => {
    render(
      <StrictMode>
        <AmbientCanvas {...props()} />
      </StrictMode>,
    );
    wait(IDLE_MS + 1000);
    expect(shown()).toBe(true);
    expect(vi.getTimerCount()).toBe(1);
  });

  it('gives up quietly where a canvas has no context', () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
    render(<AmbientCanvas {...props()} />);
    wait(IDLE_MS + 1000);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('the view of an engine', () => {
  const camera = { x: 120, y: -40, zoom: 0.8 };
  const engine = {
    zoom: camera.zoom,
    project: ({ x, y }: { x: number; y: number }) => ({
      x: (x - camera.x) * camera.zoom + 500,
      y: (y - camera.y) * camera.zoom + 350,
    }),
  };
  it('is its camera, and hovered only while the pointer is on the map', () => {
    const canvas = document.createElement('canvas');
    expect(engineView(null, canvas)).toBeNull();
    expect(engineView(engine, canvas)).toBeNull();
    canvas.style.width = '1000px';
    canvas.style.height = '700px';
    const seen = engineView(engine, canvas);
    expect(seen?.camera.x).toBeCloseTo(120, 9);
    expect(seen?.camera.y).toBeCloseTo(-40, 9);
    expect(seen).toMatchObject({
      camera: { zoom: 0.8 },
      viewport: { width: 1000, height: 700 },
      hovered: false,
    });
    canvas.style.cursor = 'pointer';
    // The engine leaves the cursor as it was when the pointer leaves.
    vi.spyOn(canvas, 'matches').mockReturnValue(false);
    expect(engineView(engine, canvas)?.hovered).toBe(false);
    vi.spyOn(canvas, 'matches').mockReturnValue(true);
    expect(engineView(engine, canvas)?.hovered).toBe(true);
  });
});
