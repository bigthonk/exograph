import { renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { publishLiveEvent } from '../../live/bus';
import { publishLiveState, resetLiveState } from '../../live/state';
import { SESSION } from '../../test/fixtures';
import { ambientScene, restingInputs } from '../ambient/fixture';
import { DisplayEngine } from '../display/engine';
import { fakePage, fakeSize, paperCanvases } from '../display/testing';
import { useFeed } from './feed';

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
