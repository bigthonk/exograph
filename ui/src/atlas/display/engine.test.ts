import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  CALLS_PER_TICK,
  BEAT_MS,
  DisplayEngine,
  PULSE_MS,
  PULSES_PER_SECOND,
  STILL_MS,
  type Surfaces,
} from './engine';
import { illustration } from './illustration';
import { MAX_NODES } from './paint';
import { drivenSource, fakePage, fakeSize, FRAME, paperCanvases } from './testing';
import type { DisplaySink, DisplaySound } from './types';

const INVENTED = illustration().nodes.length;
const HOUR = 3_600_000;

let page: ReturnType<typeof fakePage>;
let papers: ReturnType<typeof paperCanvases>;
let engine: DisplayEngine;
let surfaces: Surfaces;
let detach: () => void;

const still = () => papers.paper(surfaces.still);
const moving = () => papers.paper(surfaces.moving);

function openPrivate(driven = drivenSource()) {
  engine.setSource(driven.source);
  engine.showPrivate();
  driven.last.sink.frame(FRAME);
  driven.last.sink.status('live');
  vi.advanceTimersByTime(100);
  expect(still().arcs).toHaveLength(FRAME.nodes.length);
  return driven;
}

beforeEach(() => {
  vi.useFakeTimers();
  document.documentElement.dataset['motion'] = 'full';
  fakeSize();
  page = fakePage();
  papers = paperCanvases();
  engine = new DisplayEngine();
  surfaces = {
    box: document.createElement('div'),
    still: document.createElement('canvas'),
    moving: document.createElement('canvas'),
  };
  detach = engine.attach(surfaces);
});

afterEach(() => {
  detach();
  vi.useRealTimers();
  delete document.documentElement.dataset['motion'];
});

describe('starting', () => {
  it('shows the illustration and leaves the private source closed', () => {
    const driven = drivenSource();
    engine.setSource(driven.source);
    vi.advanceTimersByTime(HOUR);
    expect(driven.source.open).not.toHaveBeenCalled();
    expect(engine.getState()).toMatchObject({ view: 'illustration', notes: null, sound: false });
    expect(still().arcs).toHaveLength(INVENTED);
  });

  it('shows nothing invented while the private graph is on its way', () => {
    const driven = drivenSource();
    engine.setSource(driven.source);
    engine.showPrivate();
    expect(engine.getState()).toMatchObject({ view: 'private', stream: 'connecting' });
    expect(still().arcs).toHaveLength(0);
    vi.advanceTimersByTime(BEAT_MS * 3);
    expect(moving().arcs).toHaveLength(0);
  });

  it('does not open the private graph in a window without the focus', () => {
    const driven = drivenSource();
    engine.setSource(driven.source);
    page.blur();
    engine.showPrivate();
    expect(driven.source.open).not.toHaveBeenCalled();
    expect(engine.getState()).toMatchObject({ view: 'illustration', ended: 'away' });
  });
});

describe('hiding the private graph', () => {
  it.each<[string, (d: ReturnType<typeof drivenSource>) => void, string | null]>([
    ['the window loses the focus', () => page.blur(), 'away'],
    ['the tab is hidden', () => page.hide(), 'away'],
    ['the page is put away', () => window.dispatchEvent(new Event('pagehide')), 'away'],
    ['the cover is put on', () => engine.cover(), 'covered'],
    ['the stream is denied', (d) => d.last.sink.status('denied'), 'session'],
    ['the viewer signs out', () => engine.setSource(null), 'session'],
    [
      'another viewer signs in',
      () => engine.setSource(drivenSource('person:blair').source),
      'session',
    ],
    ['it is asked for', () => engine.hidePrivate(), null],
  ])('takes it off both canvases in the same call when %s', (_, leave, ended) => {
    const driven = openPrivate();
    driven.last.sink.activity({ kind: 'read', nodes: ['secret-1'] });
    vi.advanceTimersByTime(100);
    expect(moving().arcs).toHaveLength(1);
    // A frame that waits for the next tick must not come back either.
    driven.last.sink.frame({ ...FRAME, nodes: FRAME.nodes.slice(0, 3) });

    leave(driven);
    // No timer has run since: a hidden tab would not run one.
    expect(still().arcs).toHaveLength(INVENTED);
    expect(moving().arcs).toHaveLength(0);
    expect(driven.last.signal.aborted).toBe(true);
    expect(engine.getState()).toMatchObject({ view: 'illustration', notes: null, ended });

    // What the source still sends goes nowhere, now and once the person is back.
    driven.last.sink.frame(FRAME);
    driven.last.sink.activity({ kind: 'read', nodes: ['secret-1'] });
    driven.last.sink.status('live');
    page.show();
    page.focus();
    vi.advanceTimersByTime(1000);
    expect(still().arcs).toHaveLength(INVENTED);
    expect(engine.getState()).toMatchObject({ view: 'illustration', stream: null, notes: null });
    expect(driven.source.open).toHaveBeenCalledTimes(1);
  });

  it('comes back when it is asked for again, through a new connection', () => {
    const driven = openPrivate();
    const before = driven.last;
    page.blur();
    page.focus();
    engine.showPrivate();
    expect(driven.opened).toHaveLength(2);
    expect(driven.last.signal.aborted).toBe(false);
    driven.last.sink.frame(FRAME);
    // The connection that was closed has no say in the new view.
    before.sink.frame({ nodes: [], links: [] });
    vi.advanceTimersByTime(100);
    expect(still().arcs).toHaveLength(FRAME.nodes.length);
    before.sink.activity({ kind: 'read', nodes: ['secret-1'] });
    before.sink.status('denied');
    vi.advanceTimersByTime(100);
    expect(moving().arcs).toHaveLength(0);
    expect(engine.getState()).toMatchObject({ view: 'private', stream: 'connecting' });
    expect(engine.getState().ended).toBeNull();
  });

  it('keeps the view when the same viewer hands over a new source', () => {
    const driven = openPrivate();
    engine.setSource(drivenSource().source);
    expect(driven.last.signal.aborted).toBe(false);
    expect(engine.getState().view).toBe('private');
  });

  it.each<[string, () => void]>([
    ['blur', () => page.blur()],
    ['the cover', () => engine.cover()],
    ['a new viewer', () => engine.setSource(null)],
  ])('is complete on %s even when the sound fails to stop', (_, leave) => {
    const driven = openPrivate();
    const seen: unknown[] = [];
    engine.setSound({
      start: vi.fn(),
      play: vi.fn(),
      stop: () => {
        seen.push([still().arcs.length, driven.last.signal.aborted]);
        throw new Error('the sound is stuck');
      },
    });
    engine.toggleSound();
    expect(leave).not.toThrow();
    // The graph and its source were gone before anything outside was asked.
    expect(seen).toEqual([[INVENTED, true]]);
    expect(engine.getState()).toMatchObject({ view: 'illustration', sound: false });
  });

  it.each<[string, (frame: () => void) => void | Promise<void>]>([
    [
      'throws',
      (frame) => {
        frame();
        throw new Error('secret reason');
      },
    ],
    [
      'fails later',
      async (frame) => {
        frame();
        await Promise.resolve();
        throw new Error('secret reason');
      },
    ],
  ])('closes the view when the source %s', async (_, open) => {
    engine.setSource({
      viewer: 'person:alex',
      open: (sink) =>
        open(() => {
          sink.frame(FRAME);
        }),
    });
    engine.showPrivate();
    await vi.advanceTimersByTimeAsync(100);
    expect(engine.getState()).toMatchObject({ view: 'illustration', ended: 'failed' });
    expect(still().arcs).toHaveLength(INVENTED);
  });
});

describe('a lost stream', () => {
  it('keeps the last picture with its time, and goes on when the source is back', () => {
    const driven = openPrivate();
    const at = engine.getState().notes?.at;
    driven.last.sink.status('lost');
    vi.advanceTimersByTime(HOUR);
    expect(engine.getState()).toMatchObject({ view: 'private', stream: 'lost', notes: { at } });
    expect(still().arcs).toHaveLength(FRAME.nodes.length);

    driven.last.sink.frame({ ...FRAME, nodes: FRAME.nodes.slice(0, 3) });
    driven.last.sink.status('live');
    vi.advanceTimersByTime(100);
    expect(engine.getState()).toMatchObject({ stream: 'live', notes: { drawn: 3, total: 3 } });
    expect(still().arcs).toHaveLength(3);
  });
});

describe('the time of a frame', () => {
  it('is when it came, not when a paused display drew it', () => {
    const { last } = openPrivate();
    engine.togglePause();
    vi.advanceTimersByTime(60_000);
    const came = Date.now();
    last.sink.frame({ ...FRAME, nodes: FRAME.nodes.slice(0, 3) });
    last.sink.status('lost');
    vi.advanceTimersByTime(HOUR);
    engine.togglePause();
    vi.advanceTimersByTime(100);
    expect(engine.getState().notes).toEqual({ drawn: 3, total: 3, at: came });
  });
});

describe('activity', () => {
  it('runs along a link the frame has, and draws none between other notes', () => {
    const { last } = openPrivate();
    last.sink.activity({ kind: 'traverse', from: 'secret-0', nodes: ['secret-1'] });
    vi.advanceTimersByTime(100);
    expect(moving().curves).toHaveLength(1);
    vi.advanceTimersByTime(PULSE_MS + 100);
    last.sink.activity({ kind: 'traverse', from: 'secret-0', nodes: ['secret-4'] });
    vi.advanceTimersByTime(100);
    expect(moving().curves).toHaveLength(0);
    expect(moving().arcs).toHaveLength(1);
  });

  it('shows and sounds nothing for a note the frame lacks', () => {
    const { last } = openPrivate();
    const sound: DisplaySound = { start: vi.fn(), play: vi.fn(), stop: vi.fn() };
    engine.setSound(sound);
    engine.toggleSound();
    const { paints } = moving();
    last.sink.activity({ kind: 'read', nodes: ['somebody-elses'] });
    vi.advanceTimersByTime(PULSE_MS);
    expect(moving().paints).toBe(paints);
    expect(vi.getTimerCount()).toBe(0);
    expect(sound.play).not.toHaveBeenCalled();
  });

  it('runs along the same arc whichever way the link is told', () => {
    const { last } = openPrivate();
    // At the end of its run the pulse has the whole arc, so the bends are the link's own.
    const run = (from: string, to: string) => {
      last.sink.activity({ kind: 'traverse', from, nodes: [to] });
      // It sets out from the note it is said to come from.
      vi.advanceTimersByTime(100);
      const at = (id: string) => still().arcs[Number(id.slice(-1))]?.x ?? Number.NaN;
      const near = moving().curves[0]?.x ?? Number.NaN;
      expect(Math.abs(near - at(from))).toBeLessThan(Math.abs(near - at(to)));
      vi.advanceTimersByTime(PULSE_MS * 0.7);
      const [bend] = moving().curves;
      vi.advanceTimersByTime(PULSE_MS);
      return bend;
    };
    const drawn = still().curves[0];
    expect(drawn).toBeDefined();
    expect(run('secret-0', 'secret-1')).toEqual(drawn);
    expect(run('secret-1', 'secret-0')).toEqual(drawn);
  });

  it('forgets what a frame lacked, and does not bring it back with a later one', () => {
    const { last } = openPrivate();
    const less = { nodes: FRAME.nodes.slice(1), links: FRAME.links.slice(1) };
    last.sink.frame(less);
    last.sink.activity({ kind: 'traverse', from: 'secret-0', nodes: ['secret-1'] });
    last.sink.activity({ kind: 'read', nodes: ['secret-4'] });
    vi.advanceTimersByTime(100);
    expect(moving().curves).toHaveLength(0);
    last.sink.frame({ ...FRAME, nodes: FRAME.nodes.slice(0, 4) });
    vi.advanceTimersByTime(100);
    last.sink.frame(FRAME);
    vi.advanceTimersByTime(100);
    // The origin was unknown when the call came, and the fourth note left in between.
    expect(moving().curves).toHaveLength(0);
    expect(moving().arcs).toHaveLength(1);
  });

  it('looks no further than it has to into a huge call', () => {
    const { last } = openPrivate();
    let read = 0;
    const nodes = new Proxy(new Array<string>(100_000).fill('secret-1'), {
      get: (list, name, self) => {
        if (typeof name === 'string' && /^\d+$/.test(name)) read += 1;
        return Reflect.get(list, name, self) as unknown;
      },
    });
    for (let i = 0; i < 1000; i++) last.sink.activity({ kind: 'hit', nodes });
    vi.advanceTimersByTime(900);
    expect(read).toBe(200 * PULSES_PER_SECOND);
    expect(moving().arcs).toHaveLength(8 * PULSES_PER_SECOND);
  });

  it('works out only the newest of many frames, calls between them or not', () => {
    const { last } = openPrivate();
    let read = 0;
    for (let i = 0; i < 1000; i++) {
      last.sink.frame({
        get nodes() {
          read += 1;
          return FRAME.nodes;
        },
        links: [],
      });
      last.sink.activity({ kind: 'hit', nodes: ['somebody-elses'] });
    }
    vi.advanceTimersByTime(100);
    // Its nodes are gone through once and counted once.
    expect(read).toBe(2);
  });

  it.each<[string, typeof FRAME]>([
    ['link', { ...FRAME, links: [] }],
    ['origin', { ...FRAME, nodes: FRAME.nodes.slice(1) }],
  ])('is not given a %s by a frame right behind it', (_, less) => {
    const { last } = openPrivate();
    last.sink.frame(less);
    vi.advanceTimersByTime(100);
    last.sink.activity({ kind: 'traverse', from: 'secret-0', nodes: ['secret-1'] });
    last.sink.frame(FRAME);
    vi.advanceTimersByTime(100);
    expect(moving().arcs).toHaveLength(1);
    expect(moving().curves).toHaveLength(0);
  });

  it('shows no note that only a frame behind the call has, and any that one before it has', () => {
    const { last } = openPrivate();
    const sound: DisplaySound = { start: vi.fn(), play: vi.fn(), stop: vi.fn() };
    engine.setSound(sound);
    engine.toggleSound();
    const more = { ...FRAME, nodes: [...FRAME.nodes, { id: 'new', x: 500, y: 0, r: 10 }] };
    const call = () => {
      last.sink.activity({ kind: 'write', nodes: ['new'] });
    };
    call();
    last.sink.frame(more);
    vi.advanceTimersByTime(100);
    expect(moving().arcs).toHaveLength(0);
    last.sink.frame(FRAME);
    vi.advanceTimersByTime(100);
    // On a frame that another took the place of before it was drawn.
    last.sink.frame(more);
    call();
    last.sink.frame({ ...more });
    vi.advanceTimersByTime(100);
    expect(moving().arcs).toHaveLength(0);
    expect(sound.play).not.toHaveBeenCalled();

    last.sink.frame({ ...more });
    call();
    vi.advanceTimersByTime(100);
    expect(moving().arcs).toHaveLength(1);
    expect(sound.play).toHaveBeenCalledTimes(1);
  });

  it('does not take to a link that came, or came back, after the call', () => {
    const { last } = openPrivate();
    const bare = { ...FRAME, links: [] };
    const call = () => {
      last.sink.activity({ kind: 'traverse', from: 'secret-0', nodes: ['secret-1'] });
      vi.advanceTimersByTime(100);
    };
    const show = (frame: typeof FRAME) => {
      last.sink.frame(frame);
      vi.advanceTimersByTime(100);
    };
    show(bare);
    call();
    show(FRAME);
    expect(moving().arcs).toHaveLength(1);
    expect(moving().curves).toHaveLength(0);

    vi.advanceTimersByTime(PULSE_MS);
    call();
    expect(moving().curves).toHaveLength(1);
    show(bare);
    show(FRAME);
    expect(moving().curves).toHaveLength(0);
  });

  it('drops a pulse whose note has left the frame', () => {
    const { last } = openPrivate();
    last.sink.activity({ kind: 'read', nodes: ['secret-4'] });
    vi.advanceTimersByTime(100);
    expect(moving().arcs).toHaveLength(1);
    last.sink.frame({ ...FRAME, nodes: FRAME.nodes.slice(0, 4) });
    vi.advanceTimersByTime(100);
    expect(moving().arcs).toHaveLength(0);
  });
});

describe('pause', () => {
  it('holds the picture still and shows the newest one after', () => {
    const { last } = openPrivate();
    engine.togglePause();
    for (const n of [1, 2, 3]) last.sink.frame({ ...FRAME, nodes: FRAME.nodes.slice(0, n) });
    last.sink.activity({ kind: 'read', nodes: ['secret-0'] });
    expect(vi.getTimerCount()).toBe(0);
    vi.advanceTimersByTime(HOUR);
    expect(still().arcs).toHaveLength(FRAME.nodes.length);
    engine.togglePause();
    vi.advanceTimersByTime(100);
    expect(still().arcs).toHaveLength(3);
    expect(moving().arcs).toHaveLength(0);
  });
});

describe('sound', () => {
  const quiet = () => ({
    start: vi.fn<DisplaySound['start']>(),
    play: vi.fn<DisplaySound['play']>(),
    stop: vi.fn<DisplaySound['stop']>(),
  });

  it('is off until asked for, has none for the illustration, and ends with the view', () => {
    const sound = quiet();
    engine.setSound(sound);
    engine.toggleSound();
    vi.advanceTimersByTime(BEAT_MS * 2);
    const { last } = openPrivate();
    last.sink.activity({ kind: 'write', nodes: ['secret-0'] });
    vi.advanceTimersByTime(100);
    expect(sound.start).not.toHaveBeenCalled();
    expect(sound.play).not.toHaveBeenCalled();

    engine.toggleSound();
    last.sink.activity({ kind: 'write', nodes: ['secret-0'] });
    vi.advanceTimersByTime(100);
    expect(sound.play.mock.calls).toEqual([['write']]);
    page.blur();
    expect(sound.stop).toHaveBeenCalledTimes(1);
    page.focus();
    engine.showPrivate();
    expect(engine.getState().sound).toBe(false);
  });

  it('is not turned off by an earlier press that fails late', async () => {
    let fail = () => {};
    const first = new Promise<void>((_, reject) => {
      fail = () => {
        reject(new Error('no audio'));
      };
    });
    const sound = quiet();
    sound.start.mockReturnValueOnce(first);
    engine.setSound(sound);
    openPrivate();
    engine.toggleSound();
    engine.toggleSound();
    engine.toggleSound();
    fail();
    await vi.advanceTimersByTimeAsync(0);
    expect(engine.getState().sound).toBe(true);
    expect(sound.stop).toHaveBeenCalledTimes(1);
  });

  describe.each<[string, (sound: ReturnType<typeof quiet>, end: () => void) => void]>([
    ['a sound', (sound, end) => sound.play.mockImplementation(end)],
    [
      'stopping a sound that failed',
      (sound, end) => {
        sound.play.mockImplementation(() => {
          throw new Error('no audio');
        });
        sound.stop.mockImplementationOnce(end);
      },
    ],
  ])('when %s ends the session', (_, set) => {
    const three = { ...FRAME, nodes: FRAME.nodes.slice(0, 3) };
    const call = { kind: 'read' as const, nodes: ['secret-0'] };

    it.each<[string, (sink: DisplaySink) => void]>([
      [
        'before a frame',
        (sink) => {
          sink.activity(call);
          sink.frame(three);
        },
      ],
      [
        'after a frame',
        (sink) => {
          sink.frame(three);
          sink.activity(call);
          sink.activity(call);
        },
      ],
    ])('a call %s brings nothing of the graph back', (_, send) => {
      const { last } = openPrivate();
      const sound = quiet();
      set(sound, () => {
        last.sink.status('denied');
      });
      engine.setSound(sound);
      engine.toggleSound();
      send(last.sink);
      vi.advanceTimersByTime(100);
      expect(sound.play).toHaveBeenCalledTimes(1);
      expect(last.signal.aborted).toBe(true);
      expect(still().arcs).toHaveLength(INVENTED);
      expect(moving().arcs).toHaveLength(0);
      expect(engine.getState()).toMatchObject({
        view: 'illustration',
        ended: 'session',
        notes: null,
      });
    });
  });

  it('keeps a view that the sound closed and the person opened again to its own frames', () => {
    const { last } = openPrivate();
    const sound = quiet();
    sound.play.mockImplementationOnce(() => {
      engine.hidePrivate();
      engine.showPrivate();
    });
    engine.setSound(sound);
    engine.toggleSound();
    last.sink.activity({ kind: 'read', nodes: ['secret-0'] });
    last.sink.frame(FRAME);
    vi.advanceTimersByTime(100);
    expect(engine.getState()).toMatchObject({ view: 'private', notes: null });
    expect(still().arcs).toHaveLength(0);
  });

  it('is cut off by a pause, and stays off after it', () => {
    const sound = quiet();
    engine.setSound(sound);
    const { last } = openPrivate();
    engine.toggleSound();
    engine.togglePause();
    expect(sound.stop).toHaveBeenCalledTimes(1);
    engine.togglePause();
    last.sink.activity({ kind: 'read', nodes: ['secret-0'] });
    vi.advanceTimersByTime(100);
    expect(sound.play).not.toHaveBeenCalled();
    expect(engine.getState().sound).toBe(false);
  });

  it.each<[string, DisplaySound['start']]>([
    ['refuses', () => Promise.reject(new Error('no audio'))],
    [
      'throws',
      () => {
        throw new Error('no audio');
      },
    ],
  ])('says off again when the browser %s', async (_, start) => {
    engine.setSound({ ...quiet(), start });
    openPrivate();
    engine.toggleSound();
    await vi.advanceTimersByTimeAsync(0);
    expect(engine.getState().sound).toBe(false);
  });
});

describe('reduced motion', () => {
  beforeEach(async () => {
    document.documentElement.dataset['motion'] = 'reduce';
    // The observer hears of it in a microtask.
    await Promise.resolve();
  });

  it('leaves the illustration wholly still', () => {
    expect(vi.getTimerCount()).toBe(0);
    const { paints } = moving();
    vi.advanceTimersByTime(HOUR);
    expect(moving().paints).toBe(paints);
  });

  it('outlines a call for two seconds without a frame between', () => {
    const { last } = openPrivate();
    last.sink.activity({ kind: 'read', nodes: ['secret-1'] });
    vi.advanceTimersByTime(100);
    const { paints } = moving();
    expect(moving().arcs).toHaveLength(1);
    vi.advanceTimersByTime(STILL_MS - 200);
    expect(moving().arcs).toHaveLength(1);
    expect(moving().paints).toBe(paints);
    vi.advanceTimersByTime(300);
    expect(moving().arcs).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('a long session', () => {
  it('runs eight hours on one timer or frame at a time, and stops when hidden', () => {
    const start = moving().paints;
    let most = 0;
    for (let t = 0; t < 8 * HOUR; t += 60_000) {
      vi.advanceTimersByTime(60_000);
      most = Math.max(most, vi.getTimerCount());
    }
    expect(most).toBeLessThanOrEqual(2);
    // A pulse of 1.8 s at 20 pictures a second, once every six seconds.
    const beats = (8 * HOUR) / BEAT_MS;
    const painted = moving().paints - start;
    expect(painted).toBeGreaterThan(beats * 10);
    expect(painted).toBeLessThan(beats * 60);

    page.hide();
    expect(vi.getTimerCount()).toBe(0);
    const hidden = moving().paints;
    vi.advanceTimersByTime(8 * HOUR);
    expect(moving().paints).toBe(hidden);
    page.show();
    vi.advanceTimersByTime(BEAT_MS + 200);
    expect(moving().paints).toBeGreaterThan(hidden);
  });

  it('paints nothing for a new theme while hidden, and has it once back', async () => {
    page.hide();
    const before = [still().paints, moving().paints];
    document.documentElement.dataset['theme'] = 'dark';
    await Promise.resolve();
    expect([still().paints, moving().paints]).toEqual(before);
    page.show();
    expect(still().paints).toBeGreaterThan(before[0] ?? 0);
    delete document.documentElement.dataset['theme'];
  });

  it('drops what a burst has over the limit', () => {
    const { last } = openPrivate();
    const sound: DisplaySound = { start: vi.fn(), play: vi.fn(), stop: vi.fn() };
    engine.setSound(sound);
    engine.toggleSound();
    for (let s = 0; s < 60; s++) {
      for (let i = 0; i < 1000; i++) {
        last.sink.activity({ kind: 'hit', nodes: FRAME.nodes.map((n) => n.id) });
      }
      vi.advanceTimersByTime(1100);
      expect(moving().arcs.length).toBeLessThanOrEqual(PULSES_PER_SECOND * 2 * 5);
    }
    expect(sound.play).toHaveBeenCalledTimes(PULSES_PER_SECOND * 60);
    vi.advanceTimersByTime(PULSE_MS + 100);
    expect(moving().arcs).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('counts the calls of a whole second, not of one picture', () => {
    const { last } = openPrivate();
    for (let i = 0; i < 9; i++) {
      last.sink.activity({ kind: 'read', nodes: ['secret-0'] });
      vi.advanceTimersByTime(100);
    }
    expect(moving().arcs).toHaveLength(PULSES_PER_SECOND);
  });

  it('does not go through a flood of calls on notes it has not got', () => {
    const { last } = openPrivate();
    let read = 0;
    const call = {
      kind: 'read' as const,
      get nodes() {
        read += 1;
        return ['somebody-elses'];
      },
    };
    for (let i = 0; i < 1000; i++) last.sink.activity(call);
    vi.advanceTimersByTime(1000);
    expect(read).toBe(CALLS_PER_TICK);
  });

  it('shows a call that comes behind some on notes it has not got', () => {
    const { last } = openPrivate();
    for (let i = 0; i < 20; i++) last.sink.activity({ kind: 'read', nodes: ['somebody-elses'] });
    last.sink.activity({ kind: 'read', nodes: ['secret-0'] });
    vi.advanceTimersByTime(100);
    expect(moving().arcs).toHaveLength(1);
  });

  it('draws at most the limit of a very large graph and counts the rest', () => {
    const driven = openPrivate();
    const nodes = Array.from({ length: MAX_NODES + 500 }, (_, i) => ({
      id: String(i),
      x: i % 60,
      y: i / 60,
      r: 1,
    }));
    driven.last.sink.frame({ nodes, links: [] });
    vi.advanceTimersByTime(100);
    expect(still().arcs).toHaveLength(MAX_NODES);
    expect(engine.getState().notes).toMatchObject({ drawn: MAX_NODES, total: MAX_NODES + 500 });
  });

  it('gives everything back when closed, and starts afresh each time it is opened', () => {
    detach();
    const added = vi.spyOn(window, 'addEventListener');
    const removed = vi.spyOn(window, 'removeEventListener');
    for (let i = 0; i < 50; i++) {
      detach = engine.attach(surfaces);
      const driven = openPrivate();
      engine.togglePause();
      detach();
      expect(driven.last.signal.aborted).toBe(true);
      expect(vi.getTimerCount()).toBe(0);
      expect(surfaces.still.width).toBe(0);
      expect(engine.getState()).toMatchObject({ view: 'illustration', paused: false, ended: null });
    }
    expect(added.mock.calls.length).toBeGreaterThan(0);
    expect(removed.mock.calls.length).toBe(added.mock.calls.length);
    detach = engine.attach(surfaces);
    vi.advanceTimersByTime(BEAT_MS + 200);
    expect(still().arcs).toHaveLength(INVENTED);
    expect(moving().curves).toHaveLength(1);
  });
});
