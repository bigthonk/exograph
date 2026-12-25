import { renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { publishLiveEvent } from '../../live/bus';
import { publishLiveState, resetLiveState } from '../../live/state';
import { SESSION } from '../../test/fixtures';
import { ambientScene, restingInputs } from '../ambient/fixture';
import { DisplayEngine } from '../display/engine';
import { fakePage, fakeSize, paperCanvases } from '../display/testing';
import { LATE_MS } from '../liveOverlay/story';
import { useFeed } from './feed';

const scene = ambientScene(['org'], 60);
const inputs = restingInputs(scene);
const session = { ...SESSION, vaults: { read: ['org'], write: [] } };
const hit = {
  tool: 'search',
  ok: true,
  seq: 1,
  session: 'orchard',
  ms: 1,
  touched: [{ kind: 'note', vault: 'org', note: [...scene.notes.values()][0]?.note.path ?? '' }],
};

it.each(['hidden', 'replaying', 'connecting'])('times live calls while %s', (reason) => {
  const page = fakePage();
  const play = vi.fn();
  const { unmount } = renderHook(() => useFeed(inputs, session, play));
  const now = Date.now();
  const call = (age: number) => publishLiveEvent({ ...hit, t: new Date(now - age).toISOString() });
  try {
    publishLiveState({
      status: reason === 'connecting' ? 'connecting' : 'live',
      replaying: reason === 'replaying',
    });
    if (reason === 'hidden') page.hide();
    call(120_000);
    page.show();
    publishLiveState({ status: 'live', replaying: false });
    call(180_000);
    expect(play).not.toHaveBeenCalled();
    call(119_000);
    expect(play).toHaveBeenCalledOnce();
  } finally {
    unmount();
    resetLiveState();
  }
});

it('learns the clock silently after a loss with no previous live call', () => {
  publishLiveState({ status: 'live' });
  const { result, unmount } = renderHook(() => useFeed(inputs, session, null));
  const controller = new AbortController();
  const activity = vi.fn();
  const wall = vi.spyOn(Date, 'now');
  const start = Date.now();
  const call = (elapsed: number) => ({
    ...hit,
    t: new Date(start + elapsed - 120_000).toISOString(),
  });
  try {
    void result.current.open({ frame: vi.fn(), activity, status: vi.fn() }, controller.signal);
    publishLiveEvent(call(0), { replayed: true });
    publishLiveState({ status: 'lost' });
    wall.mockReturnValue(start + 600_000);
    publishLiveState({ status: 'live' });
    for (const elapsed of [60_000, 60_001, 300_000, 540_000]) publishLiveEvent(call(elapsed));
    expect(activity).not.toHaveBeenCalled();
    // Even a second burst can still be catching up.
    wall.mockReturnValue(start + 620_000);
    publishLiveEvent(call(620_000));
    expect(activity).not.toHaveBeenCalled();
    wall.mockReturnValue(start + 620_000 + LATE_MS);
    publishLiveEvent(call(620_000 + LATE_MS));
    expect(activity).toHaveBeenCalledOnce();
  } finally {
    controller.abort();
    unmount();
    resetLiveState();
    wall.mockRestore();
  }
});

it('learns the clock after a loss even when calls land at opposite ends of the poll interval', () => {
  publishLiveState({ status: 'lost' });
  const play = vi.fn();
  const { unmount } = renderHook(() => useFeed(inputs, session, play));
  const start = Date.now();
  const wall = vi.spyOn(Date, 'now');
  try {
    publishLiveState({ status: 'live', polling: true });
    for (let elapsed = 0; elapsed <= LATE_MS; elapsed += 1000) {
      const lag = elapsed % 2000 === 0 ? 900 : 150;
      wall.mockReturnValue(start + elapsed);
      publishLiveEvent({ ...hit, t: new Date(start + elapsed - lag).toISOString() });
    }
    expect(play).toHaveBeenCalledOnce();
    publishLiveState({ polling: false });
    publishLiveEvent({ ...hit, t: new Date(Date.now() - 20).toISOString() });
    expect(play).toHaveBeenCalledTimes(2);
  } finally {
    wall.mockRestore();
    unmount();
    resetLiveState();
  }
});

it('keeps learning across a stall between two bursts of missed calls', () => {
  publishLiveState({ status: 'live' });
  const play = vi.fn();
  const { unmount } = renderHook(() => useFeed(inputs, session, play));
  const start = Date.now();
  const wall = vi.spyOn(Date, 'now').mockReturnValue(start);
  const call = (lag: number) =>
    publishLiveEvent({ ...hit, t: new Date(Date.now() - lag).toISOString() });
  try {
    publishLiveState({ status: 'lost' });
    publishLiveState({ status: 'live' });
    call(306_000);
    call(303_000);
    call(300_000);
    // Nine seconds pass, but the next call was only three seconds later.
    wall.mockReturnValue(start + 9000);
    call(306_000);
    call(303_000);
    expect(play).not.toHaveBeenCalled();
    // Even if the next two samples look live, another jump invalidates them.
    wall.mockReturnValue(start + 18_000);
    call(303_000);
    expect(play).toHaveBeenCalledOnce();
    // Each arrival beats the preceding one by less than LATE_MS.
    call(300_000);
    call(297_000);
    call(294_000);
    expect(play).toHaveBeenCalledOnce();
    call(200_000);
    call(120_000);
    expect(play).toHaveBeenCalledOnce();
    wall.mockReturnValue(start + 27_000);
    call(120_000);
    expect(play).toHaveBeenCalledTimes(2);
  } finally {
    wall.mockRestore();
    unmount();
    resetLiveState();
  }
});

it('runs eight hours of filtered calls with reduced motion and forgets the private source on denial', () => {
  const scene = ambientScene(['org', 'team/hidden'], 1200);
  const notes = [...scene.notes.values()].filter((placed) => placed.note.vault === 'org');
  const first = notes[0]?.note;
  if (!first) throw new Error('Missing fictional note');
  const session = { ...SESSION, vaults: { read: ['org'], write: [] } };
  const search = {
    tool: 'search',
    ok: true,
    t: '2026-12-01T00:00:00Z',
    seq: 1,
    session: 'orchard',
    ms: 1,
    touched: [{ kind: 'note', vault: 'org', note: first.path }],
  };
  const { result, unmount } = renderHook(() => useFeed(restingInputs(scene), session, null));
  vi.useFakeTimers();
  document.documentElement.dataset['motion'] = 'reduce';
  fakeSize();
  fakePage();
  const { paper } = paperCanvases();
  const engine = new DisplayEngine();
  const moving = document.createElement('canvas');
  const detach = engine.attach({
    moving,
    box: document.createElement('div'),
    still: document.createElement('canvas'),
  });
  const play = vi.fn();
  try {
    publishLiveState({ status: 'live' });
    engine.setSource(result.current);
    engine.setSound({ start: vi.fn(), play, stop: vi.fn() });
    engine.showPrivate();
    vi.advanceTimersByTime(100);
    expect(engine.getState().notes?.drawn).toBe(notes.length);
    engine.toggleSound();
    publishLiveState({ replaying: true });
    publishLiveEvent(search);
    publishLiveState({ replaying: false });
    expect(play).not.toHaveBeenCalled();
    for (let minute = 0; minute < 480; minute++) {
      publishLiveEvent(search, { replayed: true });
      publishLiveEvent({ ...search, seq: minute + 1, t: new Date().toISOString() });
      vi.advanceTimersByTime(100);
      const paints = paper(moving).paints;
      vi.advanceTimersByTime(1000);
      expect(paper(moving).paints).toBe(paints);
      vi.advanceTimersByTime(58900);
      expect(vi.getTimerCount()).toBe(0);
    }
    expect(play).toHaveBeenCalledTimes(480);
    publishLiveState({ status: 'denied' });
    expect(engine.getState()).toMatchObject({ view: 'illustration', notes: null, sound: false });
    publishLiveState({ status: 'live' });
    publishLiveEvent(search);
    vi.advanceTimersByTime(1000);
    expect(play).toHaveBeenCalledTimes(480);
    expect(engine.getState().view).toBe('illustration');
  } finally {
    detach();
    unmount();
    resetLiveState();
    delete document.documentElement.dataset['motion'];
    vi.useRealTimers();
  }
});
